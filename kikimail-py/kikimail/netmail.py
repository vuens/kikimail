"""IMAP / SMTP 访问层。

只做协议，不认识数据库。同步编排在 workers.py 里。
"""

from __future__ import annotations

import datetime
import imaplib
import re
import smtplib
import socket
import ssl
import time
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parsedate_to_datetime

from . import oauth, proxyconn
from .version import APP_VERSION

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
          "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
# imaplib 已把字面量单独返回成 tuple 时，拼回来的是「...{415}」紧接正文，后面没有换行；
# 有的服务器则给「{415}\r\n」再接正文，所以换行是可选的（1.4.5 修 Seznam 收不到信）。
_LITERAL = re.compile(rb"\{(\d+)\}\r?\n?")
_UID = re.compile(rb"\bUID (\d+)")
_FLAGS = re.compile(rb"\bFLAGS \(([^)]*)\)")
_SIZE = re.compile(rb"RFC822\.SIZE (\d+)")
_INTERNAL = re.compile(rb'INTERNALDATE "([^"]+)"')
_FOLDER_LINE = re.compile(rb'\((?P<flags>[^)]*)\)\s+(?P<sep>"[^"]*"|NIL)\s+(?P<name>.+)$')


class MailError(RuntimeError):
    pass


# ------------------------------------------------------------------ 编码工具
def imap_utf7_decode(value: str) -> str:
    """IMAP 修改版 UTF-7 解码（&XfJT0ZAB- 之类）。"""
    if not value or "&" not in value:
        return value
    out, i = [], 0
    while i < len(value):
        ch = value[i]
        if ch != "&":
            out.append(ch)
            i += 1
            continue
        j = value.find("-", i)
        if j < 0:
            out.append(value[i:])
            break
        chunk = value[i + 1:j]
        if not chunk:
            out.append("&")
        else:
            b64 = chunk.replace(",", "/")
            b64 += "=" * (-len(b64) % 4)
            try:
                import base64
                out.append(base64.b64decode(b64).decode("utf-16-be", errors="replace"))
            except Exception:
                out.append(value[i:j + 1])
        i = j + 1
    return "".join(out)


def imap_utf7_encode(value: str) -> str:
    if all(ord(c) < 128 for c in value):
        return value
    import base64
    out, buf = [], []

    def flush():
        if not buf:
            return
        raw = "".join(buf).encode("utf-16-be")
        b64 = base64.b64encode(raw).decode().rstrip("=").replace("/", ",")
        out.append("&" + b64 + "-")
        buf.clear()

    for ch in value:
        if ord(ch) < 128:
            flush()
            out.append("&" if ch == "&" else ch)
            if ch == "&":
                out.append("-")
        else:
            buf.append(ch)
    flush()
    return "".join(out)


def _q(name: str) -> str:
    # IMAP 里的邮箱名必须先转 modified UTF-7 再加引号：中文文件夹名直接发会按 ascii 编码报错
    wire = imap_utf7_encode(name or "")
    return '"' + wire.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _friendly(exc: Exception) -> str:
    text = str(exc)
    if isinstance(exc, imaplib.IMAP4.error):
        low = text.lower()
        if "application-specific password" in low or "invalid credentials" in low or "login fail" in low or "auth" in low:
            return "登录被拒绝：账号或密码不对；QQ/163/126 需要「授权码」，Gmail/Outlook 需要「应用专用密码」。"
        if "unsafe login" in low:
            return "服务器要求发送客户端标识（QQ 邮箱常见），已尝试自动处理，仍失败请用授权码。"
    return text


def detect_role(name: str) -> str:
    n = (name or "").strip()
    low = n.lower()
    if low in ("inbox", "收件箱"):
        return "inbox"
    if any(k in low for k in ("starred", "已加星标", "加星标")):
        return "starred"
    if any(k in low for k in ("snoozed", "已延后", "延后")):
        return "snoozed"
    if any(k in low for k in ("important", "重要邮件", "重要")):
        return "important"
    if any(k in low for k in ("sent", "已发送", "已发邮件", "已发")) and "草稿" not in low:
        return "sent"
    if any(k in low for k in ("draft", "草稿")):
        return "drafts"
    if any(k in low for k in ("trash", "deleted", "已删除", "废纸篓", "回收站")):
        return "trash"
    if any(k in low for k in ("junk", "spam", "垃圾", "广告")):
        return "junk"
    if any(k in low for k in ("archive", "归档", "all mail", "所有邮件")):
        return "archive"
    return "custom"


ROLE_LABEL = {
    "inbox": "收件箱", "starred": "已加星标", "snoozed": "已延后",
    "important": "重要邮件", "sent": "已发送", "drafts": "草稿箱",
    "trash": "已删除", "junk": "垃圾邮件", "archive": "归档", "custom": "",
}

# Gmail 的侧栏顺序和叫法跟服务器上的英文/中文名不完全一样，按 Gmail 网页版对齐
GMAIL_LABELS = {
    "inbox": "收件箱", "starred": "已加星标", "snoozed": "已延后", "important": "重要邮件",
    "sent": "已发邮件", "drafts": "草稿", "archive": "所有邮件",
    "junk": "垃圾邮件", "trash": "已删除邮件",
}

# Gmail 的「购物」这类分类标签不进侧栏（用户明确不要）
HIDDEN_LEAVES = ("购物", "shopping")


def is_hidden_folder(name: str) -> bool:
    leaf = (name or "").strip().split("/")[-1].strip().lower()
    return leaf in HIDDEN_LEAVES



# Gmail 把系统文件夹都挂在 [Gmail] 这个命名空间容器下；它只是 IMAP 的壳，不是给人看的层级
NAMESPACE_SHIMS = ("[gmail]", "[google mail]")


def is_namespace_shim(name: str) -> bool:
    return (name or "").strip().lower() in NAMESPACE_SHIMS


def folder_display(name: str) -> str:
    """给服务器文件夹起一个看得懂的名字。

    子文件夹必须带上父级：Outlook 的 Deleted、Deleted/Mailspring、
    Deleted/Mailspring/Snoozed 角色都是 trash，只按角色命名会让侧栏出现
    三条一模一样的「已删除」，根本分不清是哪一级。

    例外：Gmail 的 [Gmail]/已发邮件 这类，容器只是 IMAP 命名空间，
    子项要当成一级菜单（已发邮件、草稿、垃圾邮件…），不要多套一层。
    """
    name = (name or "").strip()
    if not name:
        return ""
    if "/" not in name:
        role = detect_role(name)
        label = ROLE_LABEL.get(role) or ""
        return label or name.split(".")[-1]
    top, rest = name.split("/", 1)
    if is_namespace_shim(top):
        head, tail = rest, ""
        if "/" in rest:
            head, tail = rest.split("/", 1)
        label = GMAIL_LABELS.get(detect_role(head))
        if label:
            return f"{label} / {tail}" if tail else label
        return rest
    trole = detect_role(top)
    tlabel = ROLE_LABEL.get(trole) or ""
    if not tlabel:
        tlabel = top.split("/")[-1].split(".")[-1]
    return f"{tlabel} / {rest}"



# ------------------------------------------------------------------ IMAP
class ImapSession:
    def __init__(self, account: dict):
        self.acc = account
        self.conn: imaplib.IMAP4_SSL | None = None
        self._id_sent = False
        self._utf8_ok: bool | None = None   # ENABLE UTF8=ACCEPT 成没成，只探一次
        self.delimiter = "/"          # 文件夹层级分隔符，list_folders 时按服务器实际值更新

    # --- 连接
    def open(self) -> "ImapSession":
        host = (self.acc.get("imap_host") or "").strip()
        port = int(self.acc.get("imap_port") or 993)
        if not host:
            raise MailError("没有配置 IMAP 服务器地址")
        ctx = ssl.create_default_context()
        try:
            # IMAP 是裸 socket，不认 urllib 代理；用 CONNECT/SOCKS5 隧道穿过去（Gmail、Outlook 靠它才连得上）
            with proxyconn.tunnel(proxyconn.active_proxy()):
                self.conn = imaplib.IMAP4_SSL(host, port, ssl_context=ctx, timeout=45)
        except (socket.gaierror, OSError, ssl.SSLError) as exc:
            raise MailError(f"连不上 {host}:{port}（{exc}）") from exc
        user = (self.acc.get("username") or self.acc.get("email") or "").strip()
        provider = (self.acc.get("oauth") or "").strip()
        if provider:
            try:
                token = oauth.access_token(self.acc)
            except oauth.OAuthError as exc:
                raise MailError(str(exc)) from exc
            blob = oauth.xoauth2_string(user, token).encode()
            try:
                self.conn.authenticate("XOAUTH2", lambda _challenge: blob)
            except imaplib.IMAP4.error as exc:
                raise MailError(_friendly(exc)) from exc
            self._send_id()
            return self
        pwd = (self.acc.get("password") or "").strip()
        if not pwd:
            raise MailError("账户没有可用密码，请重新填写")
        try:
            self.conn.login(user, pwd)
        except imaplib.IMAP4.error as exc:
            raise MailError(_friendly(exc)) from exc
        self._send_id()
        return self

    def _send_id(self):
        """QQ / 网易要求客户端先报 ID，否则报 Unsafe Login。"""
        if self._id_sent or self.conn is None:
            return
        payload = f'("name" "KikiMail" "version" "{APP_VERSION}" "vendor" "kikimail" "support-email" "kikimail@localhost")'
        try:
            self.conn.xatom("ID", payload)
        except Exception:
            pass
        self._id_sent = True
        # 认证后立刻问一下 UTF8=ACCEPT（Gmail 的中文标签名要靠它）；失败就静默
        try:
            self.enable_utf8()
        except Exception:                         # noqa: BLE001
            pass

    def close(self):
        if self.conn is None:
            return
        try:
            try:
                self.conn.close()
            except Exception:
                pass
            self.conn.logout()
        except Exception:
            pass
        finally:
            self.conn = None

    def __enter__(self):
        return self.open()

    def __exit__(self, *exc):
        self.close()

    # --- 文件夹
    def list_folders(self) -> list[dict]:
        assert self.conn is not None
        try:
            typ, data = self.conn.list()
        except imaplib.IMAP4.error as exc:
            raise MailError(_friendly(exc)) from exc
        out = []
        for line in data or []:
            if not isinstance(line, (bytes, bytearray)):
                continue
            m = _FOLDER_LINE.search(line)
            if not m:
                continue
            raw_name = m.group("name").decode("utf-8", errors="replace").strip()
            if raw_name.startswith('"') and raw_name.endswith('"'):
                raw_name = raw_name[1:-1]
            name = imap_utf7_decode(raw_name)
            if name.upper() == "INBOX" or name.lower() == "inbox":
                name = "INBOX"
            # 顺手记住服务器的层级分隔符（Microsoft / 多数 Dovecot 是 /，有些自建是 .）
            sep_raw = (m.group("sep") or b"NIL").decode("utf-8", "replace").strip().strip('"')
            if sep_raw and sep_raw.upper() != "NIL" and len(sep_raw) == 1:
                self.delimiter = sep_raw
            role = detect_role(name)
            if is_namespace_shim(name):
                continue          # [Gmail] 这种容器不进侧栏，子项已经在里面了
            if is_hidden_folder(name):
                continue          # Gmail 的「购物」这类分类标签不要
            display = folder_display(name)
            out.append({"name": name, "display": display, "role": role})
        return out

    def select(self, name: str, readonly: bool = True):
        assert self.conn is not None
        typ, data = self.conn.select(_q(name), readonly=readonly)
        if typ != "OK":
            raise MailError(f"无法打开文件夹 {name}：{data}")
        return data

    def search_since(self, days: int) -> list[int]:
        """按日期收信；days<=0 表示「全部邮件」，不按日期过滤，服务器上有多少收多少。"""
        assert self.conn is not None
        if int(days or 0) <= 0:
            typ, data = self.conn.uid("SEARCH", None, "ALL")
        else:
            since = datetime.date.today() - datetime.timedelta(days=max(int(days), 1))
            stamp = f"{since.day:02d}-{MONTHS[since.month - 1]}-{since.year}"
            typ, data = self.conn.uid("SEARCH", None, f"(SINCE {stamp})")
        if typ != "OK":
            return []
        raw = data[0] or b""
        return [int(x) for x in raw.split() if x.isdigit()]

    def search_all(self, limit: int = 200) -> list[int]:
        assert self.conn is not None
        typ, data = self.conn.uid("SEARCH", None, "ALL")
        if typ != "OK":
            return []
        uids = [int(x) for x in (data[0] or b"").split() if x.isdigit()]
        return uids[-limit:]

    # --- 抓取
    @staticmethod
    def _assemble(data) -> bytes:
        out = bytearray()
        for item in data or []:
            if isinstance(item, tuple):
                if item[0]:
                    out += item[0]
                if len(item) > 1 and item[1]:
                    out += item[1]
            elif isinstance(item, (bytes, bytearray)):
                out += item
        return bytes(out)

    @staticmethod
    def _split_items(blob: bytes) -> list[tuple[bytes, bytes]]:
        items, pos, meta_start = [], 0, 0
        while True:
            m = _LITERAL.search(blob, pos)
            if not m:
                break
            n = int(m.group(1))
            start = m.end()
            items.append((blob[meta_start:m.start()], blob[start:start + n]))
            pos = start + n
            meta_start = pos
        return items

    def fetch_headers(self, uids: list[int], chunk: int = 60, progress=None) -> list[dict]:
        assert self.conn is not None
        out: list[dict] = []
        for i in range(0, len(uids), chunk):
            part = uids[i:i + chunk]
            typ, data = self.conn.uid(
                "FETCH", ",".join(str(u) for u in part),
                "(UID FLAGS INTERNALDATE RFC822.SIZE BODYSTRUCTURE "
                "BODY.PEEK[HEADER.FIELDS (FROM TO CC SUBJECT DATE MESSAGE-ID CONTENT-TYPE)])",
            )
            if typ != "OK":
                continue
            blob = self._assemble(data)
            for meta, literal in self._split_items(blob):
                uid_m = _UID.findall(meta)
                if not uid_m:
                    continue
                uid = int(uid_m[-1])
                flags = (_FLAGS.findall(meta) or [b""])[-1].decode("latin-1")
                size_m = _SIZE.findall(meta)
                size = int(size_m[-1]) if size_m else 0
                dt_m = _INTERNAL.findall(meta)
                date_ts = 0
                if dt_m:
                    try:
                        date_ts = int(parsedate_to_datetime(dt_m[-1].decode()).timestamp())
                    except Exception:
                        date_ts = 0
                low = meta.lower()
                has_att = b"attachment" in low or b'"filename"' in low or b'"name"' in low
                out.append({
                    "uid": uid,
                    "raw_header": literal,
                    "flags": flags,
                    "size": size,
                    "internal_date": date_ts,
                    "has_attachment": 1 if has_att else 0,
                })
            if progress:
                progress(len(out), len(uids))
        return out

    def fetch_flags(self, uids: list[int], chunk: int = 500) -> dict[int, tuple[bool, bool]]:
        """只把一批 uid 的「已读 / 星标」拉回来（不取信头也不取正文）。

        收信时本地已有的那几封也要跟上服务器的已读状态：网页上读走了要变已读，
        网页上标回未读也要变回未读——不然两边数字永远对不上。
        """
        assert self.conn is not None
        out: dict[int, tuple[bool, bool]] = {}
        for i in range(0, len(uids), chunk):
            part = uids[i:i + chunk]
            typ, data = self.conn.uid(
                "FETCH", ",".join(str(u) for u in part), "(UID FLAGS)"
            )
            if typ != "OK":
                continue
            # 不取正文时服务器回的是「3 (UID 123 FLAGS (\Seen))」这种纯文本行，
            # 一条 data 元素就是一条记录，逐条扫就行
            for raw in data or []:
                if not isinstance(raw, (bytes, bytearray)):
                    continue
                blob = bytes(raw)
                uid_m = _UID.findall(blob)
                if not uid_m:
                    continue
                flags = (_FLAGS.findall(blob) or [b""])[-1].decode("latin-1")
                out[int(uid_m[-1])] = ("\\Seen" in flags, "\\Flagged" in flags)
        return out

    def fetch_raw(self, uid: int) -> bytes:
        assert self.conn is not None
        typ, data = self.conn.uid("FETCH", str(uid), "(BODY.PEEK[])")
        if typ != "OK":
            raise MailError(f"取信失败 UID={uid}")
        blob = self._assemble(data)
        items = self._split_items(blob)
        if items:
            return items[0][1]
        return blob

    # --- 状态
    def mark_seen(self, uid: int, seen: bool = True):
        assert self.conn is not None
        op = "+FLAGS" if seen else "-FLAGS"
        self.conn.uid("STORE", str(uid), op, "(\\Seen)")

    def mark_seen_many(self, uids: list[int], seen: bool = True):
        """一次 STORE 一批 UID，用于「全标已读」这种批量操作。"""
        assert self.conn is not None
        if not uids:
            return
        op = "+FLAGS" if seen else "-FLAGS"
        for i in range(0, len(uids), 200):
            part = uids[i:i + 200]
            self.conn.uid("STORE", ",".join(str(u) for u in part), op, "(\\Seen)")

    def delete_many(self, uids: list[int]):
        """打上 \\Deleted 再 EXPUNGE，并确认邮件真的从服务器上没了。

        以前 EXPUNGE 抛异常被吞掉，邮件其实还留在服务器上，
        下次收信又被拉回来，看着就是「删了过一会又出来」。"""
        assert self.conn is not None
        uids = [int(u) for u in uids if int(u) > 0]
        if not uids:
            return
        for i in range(0, len(uids), 200):
            part = uids[i:i + 200]
            typ, data = self.conn.uid("STORE", ",".join(str(u) for u in part), "+FLAGS", "(\\Deleted)")
            if typ != "OK":
                raise MailError(f"服务器没接受删除标记：{data}")
        try:
            typ, data = self.conn.expunge()
        except Exception as exc:  # noqa: BLE001
            raise MailError(f"服务器没有执行删除（EXPUNGE 失败）：{exc}") from exc
        if typ != "OK":
            raise MailError(f"服务器没有执行删除：{data}")
        alive = self.uids_alive(uids)
        if alive:
            raise MailError(f"服务器上还有 {len(alive)} 封没删掉，下次收信会补删")

    def uids_alive(self, uids: list[int]) -> set[int]:
        """当前文件夹里还存在的 UID（用来确认删除真的生效）。"""
        assert self.conn is not None
        alive: set[int] = set()
        for i in range(0, len(uids), 50):
            part = [str(int(u)) for u in uids[i:i + 50]]
            try:
                typ, data = self.conn.uid("SEARCH", None, "UID", ",".join(part))
            except Exception:  # noqa: BLE001
                return set()
            if typ != "OK" or not data:
                continue
            raw = data[0] or b""
            alive |= {int(x) for x in raw.split() if x.isdigit()}
        return alive

    def create(self, name: str):
        assert self.conn is not None
        typ, data = self.conn.create(_q(name))
        if typ != "OK":
            raise MailError(f"新建文件夹失败：{data}")
        return True

    def remove_folder(self, name: str):
        """服务器上删掉文件夹（IMAP DELETE）。系统文件夹（INBOX 等）由上层先挡掉。"""
        assert self.conn is not None
        typ, data = self.conn.delete(_q(name))
        if typ != "OK":
            raise MailError(f"服务器删除文件夹失败：{data}")
        return True

    def mark_flagged(self, uid: int, flagged: bool = True):
        assert self.conn is not None
        op = "+FLAGS" if flagged else "-FLAGS"
        self.conn.uid("STORE", str(uid), op, "(\\Flagged)")

    # --- 标签（尽量同步到服务器）
    def supports_gmail_labels(self) -> bool:
        """这台服务器是不是 Gmail（有 X-GM-EXT-1 就能用原生标签）。"""
        assert self.conn is not None
        for cap in (self.conn.capabilities or ()):
            name = cap.decode("utf-8", "replace") if isinstance(cap, (bytes, bytearray)) else str(cap)
            if name.upper() == "X-GM-EXT-1":
                return True
        return False

    @staticmethod
    def _label_list(names) -> bytes:
        """拼成 ("订阅" "账单") 这种 astring 列表；中文按 UTF-8 原样发。"""
        parts = []
        for name in names:
            text = str(name or "").strip()
            if not text:
                continue
            escaped = text.replace("\\", "\\\\").replace('"', '\\"')
            parts.append('"%s"' % escaped)
        return ("(" + " ".join(parts) + ")").encode("utf-8")

    def _raw_command(self, command: bytes) -> tuple[str, list]:
        """按 IMAP 协议原样发一条命令（imaplib 只吃 ASCII 参数，中文标签发不出去）。

        走的是 imaplib 自己的 tag 机制，所以响应、untagged 数据、异常都照旧。
        """
        assert self.conn is not None
        tag = self.conn._new_tag()                     # noqa: SLF001  imaplib 私有但稳定
        self.conn.send(tag + b" " + command + b"\r\n")
        return self.conn._get_tagged_response(tag, b"STORE")   # noqa: SLF001

    def _literal_command(self, prefix: bytes, payload: bytes) -> tuple[str, list]:
        """把含中文的那段参数用 IMAP literal 发出去（引号里只允许 7-bit，8-bit 必须走 literal）。"""
        assert self.conn is not None
        tag = self.conn._new_tag()                     # noqa: SLF001
        self.conn.send(tag + b" " + prefix + b" {" + str(len(payload)).encode() + b"}\r\n")
        line = self.conn.readline()
        if not line.startswith(b"+"):
            return "NO", [line.strip()]
        self.conn.send(payload + b"\r\n")
        return self.conn._get_tagged_response(tag, b"STORE")   # noqa: SLF001

    def _store_one(self, chunk: bytes, head: bytes, names: list[str]) -> tuple[str, list]:
        """发一条 STORE。名字是纯 ASCII 就普通发；含中文得先 ENABLE UTF8=ACCEPT，
        再把 UTF-8 字节直接塞进引号里（Gmail 不吃中文 atom，也不吃 literal 里带括号的写法）。"""
        payload = self._label_list(names)
        plain = payload.decode("utf-8", "replace")
        if plain.isascii():
            return self._raw_command(b"UID STORE " + chunk + b" " + head + b" " + payload)
        if not self.enable_utf8():
            return "BAD", ["服务器不支持 UTF-8 标签名"]
        return self._raw_command(b"UID STORE " + chunk + b" " + head + b" " + payload)

    def enable_utf8(self) -> bool:
        """开 UTF8=ACCEPT（Gmail 只有开了这个才收中文标签名）。

        不先看 CAPABILITY 再决定：Gmail 在 SELECT 之后才知道要不要开，
        直接发 ENABLE 最省事，服务器不认就记下来，后面不再试。
        """
        assert self.conn is not None
        if self._utf8_ok is not None:
            return self._utf8_ok
        try:
            typ, _data = self.conn._simple_command("ENABLE", "UTF8=ACCEPT")   # noqa: SLF001
            self._utf8_ok = typ == "OK"
        except Exception:                        # noqa: BLE001
            self._utf8_ok = False
        return bool(self._utf8_ok)

    def store_labels(self, uids: list[int], add=(), remove=()) -> tuple[int, str]:
        """把标签写到服务器，返回 (成功封数, 错误说明)。

        Gmail 走原生 X-GM-LABELS（网页端、手机端都能看到这个标签）；
        其它服务器退回自定义关键字（FLAGS）——多数只认 ASCII 关键字，
        中文标签会被拒，拒了就把这个账户标成「不支持」，别再反复试。
        """
        assert self.conn is not None
        uids = [int(u) for u in uids if int(u) > 0]
        add = [str(x).strip() for x in add if str(x).strip()]
        remove = [str(x).strip() for x in remove if str(x).strip()]
        if not uids or (not add and not remove):
            return 0, ""
        gmail = self.supports_gmail_labels()
        done = 0
        error = ""
        for i in range(0, len(uids), 100):
            part = uids[i:i + 100]
            chunk = ",".join(str(u) for u in part).encode()
            try:
                if add:
                    head = b"+X-GM-LABELS" if gmail else b"+FLAGS.SILENT"
                    typ, data = self._store_one(chunk, head, add)
                    if typ != "OK":
                        error = str(data)
                        break
                if remove:
                    head = b"-X-GM-LABELS" if gmail else b"-FLAGS.SILENT"
                    typ, data = self._store_one(chunk, head, remove)
                    if typ != "OK":
                        error = str(data)
                        break
                done += len(part)
            except Exception as exc:          # noqa: BLE001
                error = str(exc) or exc.__class__.__name__
                break
        return done, error

    def rename_folder(self, old: str, new: str):
        """服务器上改文件夹名（IMAP RENAME）；子文件夹跟着走由服务器自己处理。"""
        assert self.conn is not None
        typ, data = self.conn.rename(_q(old), _q(new))
        if typ != "OK":
            raise MailError(f"服务器改文件夹名失败：{data}")
        return True

    def copy_to(self, uid: int, folder: str):
        assert self.conn is not None
        typ, _ = self.conn.uid("COPY", str(uid), _q(folder))
        return typ == "OK"

    def move_many(self, uids: list[int], folder: str) -> bool:
        """UID MOVE 批量搬（一步顶 COPY+DELETE）。服务器不认 MOVE 就返回 False，让调用方回退。"""
        assert self.conn is not None
        uids = [int(u) for u in uids if int(u) > 0]
        if not uids:
            return True
        for i in range(0, len(uids), 200):
            part = uids[i:i + 200]
            typ, _ = self.conn.uid("MOVE", ",".join(str(u) for u in part), _q(folder))
            if typ != "OK":
                return False
        return True

    def delete(self, uid: int):
        self.delete_many([int(uid)])

    def append(self, folder: str, raw: bytes, seen: bool = True):
        assert self.conn is not None
        flags = "(\\Seen)" if seen else "()"
        typ, data = self.conn.append(_q(folder), flags, imaplib.Time2Internaldate(time.time()), raw)
        return typ == "OK"


# ------------------------------------------------------------------ SMTP
class SmtpSession:
    def __init__(self, account: dict):
        self.acc = account

    def send(self, msg: EmailMessage):
        host = (self.acc.get("smtp_host") or "").strip()
        port = int(self.acc.get("smtp_port") or 465)
        if not host:
            raise MailError("没有配置 SMTP 服务器地址")
        user = (self.acc.get("username") or self.acc.get("email") or "").strip()
        pwd = (self.acc.get("password") or "").strip()
        provider = (self.acc.get("oauth") or "").strip()
        ctx = ssl.create_default_context()
        conn = None
        try:
            with proxyconn.tunnel(proxyconn.active_proxy()):
                if int(self.acc.get("smtp_ssl", 1) or 0) == 1 and not int(self.acc.get("starttls") or 0):
                    conn = smtplib.SMTP_SSL(host, port, context=ctx, timeout=45)
                else:
                    conn = smtplib.SMTP(host, port, timeout=45)
                    conn.ehlo()
                    conn.starttls(context=ctx)
                    conn.ehlo()
            if provider:
                try:
                    token = oauth.access_token(self.acc)
                except oauth.OAuthError as exc:
                    raise MailError(str(exc)) from exc
                auth_str = oauth.xoauth2_string(user, token)
                conn.auth("XOAUTH2", lambda challenge=None: auth_str)
            else:
                conn.login(user, pwd)
            conn.send_message(msg)
        except smtplib.SMTPAuthenticationError as exc:
            raise MailError("SMTP 认证失败：请确认密码/授权码；Outlook 需要「授权登录」或应用密码，Gmail 需要应用专用密码。") from exc
        except (smtplib.SMTPException, OSError) as exc:
            raise MailError(f"发送失败：{exc}") from exc
        finally:
            try:
                if conn is not None:
                    conn.quit()
            except Exception:
                pass


# ------------------------------------------------------------------ 组装信
def build_message(from_addr: str, from_name: str, to_addrs: list[str], cc_addrs: list[str],
                  subject: str, body_text: str, body_html: str | None = None,
                  attachments: list[tuple[str, bytes, str]] | None = None,
                  reply_to: str = "", references: str = "") -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = f"{from_name} <{from_addr}>" if from_name else from_addr
    msg["To"] = ", ".join(to_addrs)
    if cc_addrs:
        msg["Cc"] = ", ".join(cc_addrs)
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=(from_addr.split("@")[-1] or "kikimail.local"))
    if reply_to:
        msg["In-Reply-To"] = reply_to
    if references:
        msg["References"] = references
    msg.set_content(body_text or "")
    if body_html:
        msg.add_alternative(body_html, subtype="html")
    for filename, data, mime in attachments or []:
        maintype, _, subtype = (mime or "application/octet-stream").partition("/")
        msg.add_attachment(data, maintype=maintype or "application", subtype=subtype or "octet-stream",
                           filename=filename)
    return msg


def test_account(account: dict) -> str:
    """验证账号可用，返回一句话说明。失败抛 MailError。"""
    with ImapSession(account) as sess:
        folders = sess.list_folders()
        names = [f["display"] for f in folders]
        return f"IMAP 登录成功，共 {len(names)} 个文件夹：{'、'.join(names[:6])}"
