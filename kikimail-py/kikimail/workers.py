"""后台任务：同步、取正文、发信、服务器端打标记。

界面线程只连信号，不直接碰网络。
"""

from __future__ import annotations

import inspect
import os
import re
import threading
import time
import traceback
import zipfile
import tarfile

from concurrent.futures import ThreadPoolExecutor

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtSignal

from . import otp, secret, translate
from .db import is_label_view
from .mailparse import html_to_text, parse_header_block, parse_mail, snippet_of
from .netmail import ImapSession, MailError, SmtpSession, build_message, test_account
from .rules import run_rules

ROLE_SYNC = {"inbox", "sent", "drafts", "junk", "trash", "archive"}

# 全局并发闸门：账户之间、文件夹之间都靠它算出「同时最多几条 IMAP 连接在干活」。
# 6 个账户 × 每账户 4 路 = 24 条连接同时怼同一个邮箱服务商，会被限流甚至踢连接，
# 所以每账户最多 4 路、全局最多 6 路。
_CONN_SLOTS = threading.BoundedSemaphore(6)


def flags_of(raw) -> dict:
    """把服务器返回的 FLAGS 拆开：已读、星标、已回复，外加自定义关键词（标签/分组）。

    raw 可能是 "\\Seen \\Flagged" 这样的字符串，也可能是 imaplib 给的 (
    "\\Seen", "$label1") 元组，两种都吃。
    """
    if isinstance(raw, (list, tuple)):
        tokens = [str(x) for x in raw]
    else:
        tokens = (str(raw or "").replace("(", " ").replace(")", " ")).split()
    seen = flagged = answered = draft = 0
    labels: list[str] = []
    for token in tokens:
        t = token.strip().strip(",").strip('"')
        if not t:
            continue
        low = t.lower()
        if low == "\\seen":
            seen = 1
        elif low == "\\flagged":
            flagged = 1
        elif low == "\\answered":
            answered = 1
        elif low == "\\draft":
            draft = 1
        elif low == "\\important":
            # Gmail 的「重要」标记：记成标签，好让「重要邮件」这个标签视图有东西可查
            labels.append("Important")
        elif t.startswith("\\"):
            continue          # \Recent \Deleted 这类系统标记，不用存
        elif t.startswith("$"):
            continue          # $label1 / $NotJunk 这种服务商内部关键字，名字没意义，不当标签显示
        else:
            labels.append(t)  # 服务器上的自定义关键词（标签、分组）
    return {"seen": seen, "flagged": flagged, "answered": answered,
            "draft": draft, "labels": ",".join(labels)}


class TaskSignals(QObject):
    progress = pyqtSignal(str)
    done = pyqtSignal(dict)
    failed = pyqtSignal(str)


class Task(QRunnable):
    def __init__(self, fn, *args, **kwargs):
        super().__init__()
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        self.signals = TaskSignals()
        self.setAutoDelete(True)

    def run(self):
        try:
            # 只有真的声明了 progress 的函数才塞这个关键字：像 dav_quota(store)
            # 这种不收 progress 的一直在后台静默 TypeError（配额那行永远出不来）
            kwargs = dict(self.kwargs)
            try:
                if "progress" in inspect.signature(self.fn).parameters:
                    kwargs["progress"] = self.signals.progress.emit
            except (TypeError, ValueError):
                pass
            result = self.fn(*self.args, **kwargs)
        except MailError as exc:
            self.signals.failed.emit(str(exc))
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            self.signals.failed.emit(f"{type(exc).__name__}: {exc}")
        else:
            self.signals.done.emit(result or {})


def submit(fn, *args, **kwargs) -> Task:
    task = Task(fn, *args, **kwargs)
    QThreadPool.globalInstance().start(task)
    return task


# ------------------------------------------------------------------ 同步
def push_deleted(store, account_id: int, sess=None, limit: int = 0, progress=None) -> dict:
    """把「本地已经删了、服务器上还留着」的邮件在服务器上也删掉。

    本地删除只落本地的话，服务器那份一直在，服务器收件箱永远比本地多一大截；
    这里按墓碑（deleted_uids，按 账号+原文件夹+uid 记）对账，服务器那边也照同样语义处理：
    普通文件夹里的搬进服务器「已删除」回收站（还能捞回来），本来就在「已删除」里的彻底删掉。
    推成功的打 pushed=1，下次不再重复推。
    """
    acc = dict(store.account(account_id) or {})
    if not acc:
        raise MailError("账户不存在")
    acc["password"] = secret.decrypt(acc.get("secret") or "")
    groups = store.deleted_uid_groups(account_id, only_unpushed=True)
    total = sum(len(v) for v in groups.values())
    if not total:
        return {"moved": 0, "failed": 0, "total": 0}
    trash = store.folder_by_role(account_id, "trash")
    own = sess is None
    if own:
        sess = ImapSession(acc).open()
    moved = failed = 0
    try:
        for name, uids in groups.items():
            try:
                sess.select(name, readonly=False)
            except MailError:
                failed += len(uids)
                continue
            go_trash = trash is not None and name != trash["name"]
            for i in range(0, len(uids), 200):
                part = uids[i:i + 200]
                if progress:
                    progress(f"正在把 {acc['email']} 的「{name}」{i + len(part)}/{len(uids)} 的删除同步到服务器…")
                ok = False
                if go_trash:
                    # 服务器支持 UID MOVE 就一把搬完，最快也最稳
                    ok = sess.move_many(part, trash["name"])
                if not ok:
                    # 回退：逐个 COPY 到回收站，再统一删原件（服务器不支持 MOVE 或不带回收站时只剩删）
                    todo = []
                    for uid in part:
                        if go_trash and not sess.copy_to(uid, trash["name"]):
                            # 服务器上已经没这封了：不用再搬，直接算它已经没了
                            continue
                        todo.append(uid)
                    if todo:
                        try:
                            sess.delete_many(todo)
                        except MailError:
                            continue
                    ok = True
                if ok:
                    store.mark_deleted_pushed(account_id, name, part)
                    moved += len(part)
                else:
                    failed += len(part)
    finally:
        if own:
            sess.close()
    return {"moved": moved, "failed": failed, "total": total, "email": acc["email"]}


def _ingest_folder(store, acc, account_id: int, info: dict, uids: list[int],
                   known: dict[str, dict], rules: list, muted_folders: set,
                   sess, progress=None) -> dict:
    """在一条专用 IMAP 连接上把某个夹子的新邮件拉下来落库。

    每个夹子一个线程、一条连接，互不排队——这就是「多线程同步收取」的核心；
    落库走 Store 的线程内连接（WAL，多写并存），不会互相堵。
    """
    out = {"new": 0, "new_notify": 0, "moved": 0, "forwarded": 0, "replied": 0,
           "codes": [], "moves": []}
    otp_budget = 3  # 一次同步最多为几封新邮件去抓正文找验证码
    headers = sess.fetch_headers(uids, progress=progress)
    for h in headers:
        marks = flags_of(h.get("flags"))
        if "\\Deleted" in (str(h.get("flags") or "")):
            # 服务器上已经打上删除标记的（移进已删除后 expunge 还没生效之类），
            # 不能再拉回本地，否则用户会觉得「删掉的信过一会又冒出来」
            continue
        meta = parse_header_block(h["raw_header"])
        rec = {
            "account_id": account_id,
            "folder_id": info["id"],
            "uid": h["uid"],
            "message_id": meta["message_id"],
            "subject": meta["subject"] or "（无主题）",
            "from_name": meta["from_name"],
            "from_addr": meta["from_addr"],
            "to_addrs": meta["to_addrs"],
            "cc_addrs": meta["cc_addrs"],
            "date_ts": meta["date_ts"] or h["internal_date"] or int(time.time()),
            "size": h["size"],
            # 服务器上的标记原样带过来：已读、星标、已回复，自定义关键词当标签留着
            "seen": marks["seen"],
            "flagged": marks["flagged"],
            "answered": marks["answered"],
            "labels": marks["labels"],
            "has_attachment": h["has_attachment"],
            "snippet": "",
        }
        mid, is_new = store.upsert_message(rec)
        if is_new:
            out["new"] += 1
            if info["id"] not in muted_folders:
                only_inbox = store.get_setting("notify_only_inbox", "1") == "1"
                if (not only_inbox) or info["role"] == "inbox":
                    out["new_notify"] += 1
            if info["role"] == "inbox":
                code = otp.extract_code(meta["subject"])
                if not code and otp_budget > 0 and int(h["size"] or 0) < 3 << 20:
                    otp_budget -= 1
                    try:
                        parsed = parse_mail(sess.fetch_raw(int(h["uid"])))
                        code = otp.extract_code(
                            parsed["body_text"] or html_to_text(parsed["body_html"] or "")
                        )
                    except Exception:  # 抓正文失败不影响收信
                        code = ""
                if code and info["id"] not in muted_folders:
                    out["codes"].append({
                        "id": mid,
                        "code": code,
                        "subject": rec["subject"],
                        "from_addr": rec["from_addr"],
                        "from_name": rec["from_name"],
                        "account_email": acc["email"],
                    })
            if info["role"] == "inbox":
                # 黑白名单 / 自动转发 / 自动回复（都只在「新进收件箱」时判一次）
                try:
                    auto = inbox_auto_actions(store, acc, rec, int(mid), info, known)
                except Exception:   # 自动动作失败不能影响收信
                    auto = {}
                if auto.get("junk"):
                    out["moved"] += 1
                out["forwarded"] += int(auto.get("forwarded") or 0)
                out["replied"] += int(auto.get("replied") or 0)
        if not (is_new and info["role"] == "inbox" and rules):
            continue
        msg = dict(rec)
        msg["id"] = mid
        msg["account_email"] = acc["email"]

        def apply_move(value, _known=known):
            for item in _known.values():
                if value in (item["display"], item["name"]):
                    return item["id"]
            return None

        run_rules(store, rules, msg, apply_move=apply_move)
        target = msg.get("_target_folder")
        if target:
            if target == "__junk__":
                hit = next((v["id"] for v in known.values() if v["role"] == "junk"), None)
            elif target == "__trash__":
                hit = next((v["id"] for v in known.values() if v["role"] == "trash"), None)
            else:
                hit = target
            if hit:
                store.move_message(mid, hit)
                target_name = next((v["name"] for v in known.values() if v["id"] == hit), "")
                if target_name and int(h["uid"] or 0) > 0:
                    out["moves"].append((info["name"], int(h["uid"]), target_name))
                out["moved"] += 1
    return out


def sync_account(store, account_id: int, days: int | None = None, progress=None) -> dict:
    def say(text):
        if progress:
            progress(text)

    acc = dict(store.account(account_id))
    if not acc:
        raise MailError("账户不存在")
    acc["password"] = secret.decrypt(acc.get("secret") or "")
    # 0 / 负数 = 收全部邮件；老账户没设过这个值时按全部算，免得只收到一小截
    span = int(days) if days is not None else int(acc.get("sync_days") or 0)

    say(f"正在连接 {acc['email']} …")
    sess = ImapSession(acc).open()
    result = {"account_id": account_id, "new": 0, "new_notify": 0, "moved": 0,
              "bodies": 0, "folders": 0, "email": acc["email"], "codes": [], "flushed": 0,
              "purged": 0}
    otp_budget = 3  # 一次同步最多为几封新邮件去抓正文找验证码
    muted_folders = store.muted_folders()
    try:
        # 先把上次没同步成功的本地操作补到服务器上（删信、已读、星标、移动）
        try:
            result["flushed"] = flush_pending(store, account_id, sess)
        except MailError:
            pass
        folders = sess.list_folders()
        known: dict[str, dict] = {}
        for f in folders:
            fid = store.ensure_folder(account_id, f["name"], f["display"], f["role"])
            known[f["name"]] = {"id": fid, "name": f["name"], "display": f["display"], "role": f["role"]}

        rules = store.rules()
        pending_moves: list[tuple[str, int, str]] = []

        # 第一遍（一条连接，只跑 SEARCH）：捞出每个夹子里「本地还没有的 uid」。
        # 这一步全是查序号、不拉正文，几秒就完；真正吃时间的是后面的拉信头、抓正文。
        jobs: list[tuple[dict, list[int]]] = []
        for name, info in known.items():
            if info["role"] not in ROLE_SYNC:
                continue
            if is_label_view(name, info["role"]):
                # Gmail 的标签视图（[Gmail]/所有邮件、重要、已加星标…）不收：
                # 同一封邮件会同时出现在收件箱和这些标签里，按文件夹收就会互相搬走，
                # 收件箱被搬空、每轮启动都像「重新收一遍」。这些改成按账户实时查。
                continue
            result["folders"] += 1
            say(f"正在收取 {acc['email']} 的「{info['display']}」…")
            try:
                sess.select(name, readonly=True)
                uids = sess.search_since(span)
            except MailError:
                continue
            have = store.existing_uids(info["id"])
            if span <= 0:
                # 收全部＝照服务器重新对一遍：先把「本地删过但没推到服务器」的墓碑清掉，
                # 否则服务器上还在、本地却缺的那几封永远补不回来（Gmail 网页上数得上、
                # 这里数不上，未读自然也差几个）。增量收取照旧尊重墓碑。
                store.clear_deleted_uids(account_id, name, only_unpushed=True)
            dead = store.deleted_uids(account_id, name)
            fresh = [u for u in uids if u not in have and u not in dead]
            if fresh:
                jobs.append((info, fresh))
            # 本地已有的那几封也要跟上服务器的「已读 / 星标」：网页上读走了就变已读，
            # 网页上标回未读也变回未读。只取最近 300 封的标记，几千封的老信不必每轮都问，
            # 否则一轮同步光拉 FLAGS 就要好几分钟。
            old = [u for u in uids if u in have and u > 0][-300:]
            if old:
                try:
                    flags = sess.fetch_flags(old)
                    if flags:
                        fixed = store.sync_flags(info["id"], flags)
                        if fixed:
                            result["flags_synced"] = int(result.get("flags_synced") or 0) + fixed
                except MailError:
                    pass
            # 服务器上已经没有、本地还留着的（在手机或网页上删了、或者挪到别的夹子）：
            # 收全部时顺手清掉，否则本地列表永远多出几封「点开是空的」幽灵邮件。
            # 只在收全部（span<=0）时做；服务器返回的 uid 数量比本地缩水超过 30% 就当成
            # SEARCH 出了岔子，宁可不删也不误删一整箱。
            if span <= 0 and have:
                alive = set(uids)
                ghost = [u for u in have if u > 0 and u not in alive and u not in dead]
                if ghost and len(alive) >= len(have) * 0.7:
                    removed = store.purge_uids(info["id"], ghost)
                    if removed:
                        result["purged"] = int(result.get("purged") or 0) + int(removed)

        # 第二遍（多线程）：每个夹子自己开一条连接，几路同时拉信头、同时落库。
        # 单一连接串行拉的话，收件箱几千封能把「收全部」拖成好几分钟；
        # 服务器对单账号并发连接有上限（163/QQ 一般 5～10），这里保守取 4 路。
        if jobs:
            counter = {"done": 0}
            lock = threading.Lock()

            def one_folder(info: dict, uids: list[int]) -> tuple[dict, list]:
                def bump(a, b, _info=info):
                    with lock:
                        counter["done"] += 1
                        n = counter["done"]
                    say(f"正在收取 {acc['email']}「{_info['display']}」{n} 封（{a}/{b} 这一批）")
                with _CONN_SLOTS:
                    fsess = ImapSession(acc).open()
                    try:
                        fsess.select(info["name"], readonly=True)
                        got = _ingest_folder(store, acc, account_id, info, uids, known,
                                             rules, muted_folders, fsess, bump)
                        return got, info["name"]
                    except Exception as exc:      # 一个夹子失败不能拖垮整轮收信
                        return {"error": f"{info['display']}：{exc}"}, info["name"]
                    finally:
                        fsess.close()

            workers_n = max(1, min(4, len(jobs)))
            with ThreadPoolExecutor(max_workers=workers_n) as pool:
                futures = [pool.submit(one_folder, info, uids) for info, uids in jobs]
                for fut in futures:
                    got, _name = fut.result()
                    if got.get("error"):
                        result.setdefault("errors", []).append(got["error"])
                        continue
                    result["new"] += int(got.get("new") or 0)
                    result["new_notify"] += int(got.get("new_notify") or 0)
                    result["moved"] += int(got.get("moved") or 0)
                    result["forwarded"] = result.get("forwarded", 0) + int(got.get("forwarded") or 0)
                    result["replied"] = result.get("replied", 0) + int(got.get("replied") or 0)
                    result["codes"].extend(got.get("codes") or [])
                    pending_moves.extend(got.get("moves") or [])

        # 规则搬过家的邮件，服务器上也要跟着搬，否则下次收信又从收件箱冒出来
        if pending_moves:
            by_src: dict[str, list[tuple[int, str]]] = {}
            for src, uid, dst in pending_moves:
                by_src.setdefault(src, []).append((uid, dst))
            for src, items in by_src.items():
                try:
                    sess.select(src, readonly=False)
                except MailError:
                    continue
                for uid, dst in items:
                    try:
                        sess.copy_to(uid, dst)
                        sess.delete(uid)
                    except MailError:
                        continue

        # 本地删了、服务器上还留着的，顺手也在服务器上删掉（否则服务器收件箱永远比本地多一大截，
        # 每轮同步都要把同一批重新比一遍）。默认开，设置里可关。
        if store.get_setting("sync_deletes", "1") == "1":
            try:
                result["pushed"] = push_deleted(store, account_id, sess=sess,
                                                progress=say).get("moved", 0)
            except MailError:
                result["pushed"] = 0

        # 正文顺手一起下：点开标题就能直接看，不用再等一轮。
        # 这段也并起来：按文件夹分组，几个线程各开一条连接同时取，点开就有正文。
        todo = store.messages_without_body(account_id)
        if todo:
            name_of = {v["id"]: v["name"] for v in known.values()}
            by_folder: dict[str, list] = {}
            for item in todo:
                fname = name_of.get(item["folder_id"])
                if fname:
                    by_folder.setdefault(fname, []).append(item)
            total = sum(len(v) for v in by_folder.values())
            body_counter = {"done": 0}
            body_lock = threading.Lock()

            def one_body_batch(fname: str, items: list):
                got = 0
                bsess = None
                with _CONN_SLOTS:
                    try:
                        bsess = ImapSession(acc).open()
                        bsess.select(fname, readonly=True)
                        for item in items:
                            try:
                                parsed = parse_mail(bsess.fetch_raw(int(item["uid"])), keep_attachments=False)
                            except Exception:
                                continue
                            store.save_body(
                                item["id"], parsed["body_text"], parsed["body_html"], parsed["snippet"],
                                attach_names="|".join(a["filename"] for a in parsed.get("attachments") or []),
                            )
                            got += 1
                            with body_lock:
                                body_counter["done"] += 1
                                n = body_counter["done"]
                            if n == 1 or n % 5 == 0 or n == total:
                                say(f"正在下载正文 {n}/{total}")
                    except Exception:
                        return got
                    finally:
                        if bsess is not None:
                            bsess.close()
                return got

            if total:
                # 单封大的夹子切成几段，免得一个线程扛住全部
                batches: list[tuple[str, list]] = []
                chunk = max(20, (total + 3 * 4 - 1) // (3 * 4))
                for fname, items in by_folder.items():
                    for i in range(0, len(items), chunk):
                        batches.append((fname, items[i:i + chunk]))
                with ThreadPoolExecutor(max_workers=max(1, min(4, len(batches)))) as pool:
                    for got in pool.map(lambda b: one_body_batch(b[0], b[1]), batches):
                        result["bodies"] += int(got or 0)

        store.refresh_counts()
        store.set_setting("last_sync", time.strftime("%Y-%m-%d %H:%M:%S"))
        say(f"{acc['email']} 收取完成，新增 {result['new']} 封")
        return result
    finally:
        sess.close()


# ------------------------------------------------------------------ 正文
def fetch_body(store, msg_id: int, force: bool = False, progress=None) -> dict:
    row = store.message(msg_id)
    if row is None:
        raise MailError("邮件已不存在")
    if not force and (row["body_html"] or row["body_text"]):
        return {"id": msg_id, "cached": True}
    if progress:
        progress("正在下载邮件内容…")
    acc = dict(store.account(row["account_id"]) or {})
    if not acc:
        raise MailError("账户已删除")
    acc["password"] = secret.decrypt(acc.get("secret") or "")
    folder = store.folder(row["folder_id"])
    with ImapSession(acc) as sess:
        sess.select(folder["name"], readonly=True)
        raw = sess.fetch_raw(int(row["uid"]))
    parsed = parse_mail(raw, keep_attachments=False)
    names = "|".join(a["filename"] for a in parsed.get("attachments") or [])
    store.save_body(msg_id, parsed["body_text"], parsed["body_html"], parsed["snippet"],
                    attach_names=names)
    return {
        "id": msg_id,
        "cached": False,
        "has_attachment": parsed["has_attachment"],
        "attachments": parsed["attachments"],
        "snippet": parsed["snippet"],
    }


def download_attachment(store, msg_id: int, index: int, target_path: str, progress=None) -> dict:
    row = store.message(msg_id)
    if row is None:
        raise MailError("邮件已不存在")
    acc = dict(store.account(row["account_id"]) or {})
    acc["password"] = secret.decrypt(acc.get("secret") or "")
    folder = store.folder(row["folder_id"])
    if progress:
        progress("正在下载附件…")
    with ImapSession(acc) as sess:
        sess.select(folder["name"], readonly=True)
        raw = sess.fetch_raw(int(row["uid"]))
    parsed = parse_mail(raw, keep_attachments=True)
    files = parsed.get("attachments") or []
    if index >= len(files):
        raise MailError("附件已不在邮件里")
    data = files[index].get("_payload") or b""
    with open(target_path, "wb") as fh:
        fh.write(data)
    return {"path": target_path, "size": len(data), "filename": files[index]["filename"]}


# ------------------------------------------------------------------ 附件批量 / 解压
_BAD_NAME = re.compile(r'[\\/:*?"<>|\r\n\t]+')


def safe_name(name: str, fallback: str = "attach") -> str:
    """附件名洗成能落盘的文件名（去掉 Windows 不认的字符）。"""
    cleaned = _BAD_NAME.sub("_", (name or "").strip()).strip(" .")
    return (cleaned or fallback)[:120]


def unique_path(path: str) -> str:
    """同名文件不覆盖，自动加 (2)(3)。"""
    if not os.path.exists(path):
        return path
    stem, ext = os.path.splitext(path)
    n = 2
    while os.path.exists(f"{stem}({n}){ext}"):
        n += 1
    return f"{stem}({n}){ext}"


def download_all_attachments(store, msg_id: int, target_dir: str, progress=None) -> dict:
    """一封邮件的全部附件一次拉下来，按原文件名存进 target_dir（待办附件用）。"""
    row = store.message(msg_id)
    if row is None:
        raise MailError("邮件已不存在")
    acc = dict(store.account(row["account_id"]) or {})
    acc["password"] = secret.decrypt(acc.get("secret") or "")
    folder = store.folder(row["folder_id"])
    if progress:
        progress("正在下载附件…")
    with ImapSession(acc) as sess:
        sess.select(folder["name"], readonly=True)
        raw = sess.fetch_raw(int(row["uid"]))
    files = (parse_mail(raw, keep_attachments=True).get("attachments") or [])
    if not files:
        raise MailError("这封邮件里没有附件")
    os.makedirs(target_dir, exist_ok=True)
    saved: list[str] = []
    for i, one in enumerate(files):
        path = unique_path(os.path.join(target_dir, safe_name(one.get("filename") or "", f"attach{i + 1}")))
        with open(path, "wb") as fh:
            fh.write(one.get("_payload") or b"")
        saved.append(path)
    return {"files": saved, "dir": target_dir}


# ------------------------------------------------------------------ 云附件（自己的 WebDAV）
def dav_client(store):
    """按设置里的 WebDAV 参数建客户端；没配就抛错，消息直接给人看。"""
    from .webdav import WebDavClient

    url = (store.get_setting("webdav_url", "") or "").strip()
    if not url:
        raise MailError("还没配 WebDAV：系统设置 → WebDAV 同步，填服务器地址和账号后再用云附件")
    skip = store.get_setting("webdav_no_password", "0") == "1"
    return WebDavClient(url,
                        "" if skip else store.get_setting("webdav_user", ""),
                        "" if skip else store.get_setting("webdav_pass", ""))


def dav_quota(store) -> dict:
    """查远端空间占用，给「云附件空间」顶上的用量条用。"""
    from .webdav import WebDavError

    client = dav_client(store)
    try:
        return client.quota(store.get_setting("webdav_folder", "KikiMail"))
    except WebDavError as exc:
        raise MailError(str(exc)) from exc


def append_cloud_note(store, msg_id: int, url: str, name: str = "") -> str:
    """把云附件链接补进邮件备注；同一行已经写过就不重复写。"""
    old = store.note_of(int(msg_id)) or ""
    line = f"云附件·{name}：{url}" if name else f"云附件：{url}"
    if line in old:
        return old
    text = f"{old}\n{line}".strip() if old else line
    return store.set_note(int(msg_id), text)


def cloud_dir(store) -> str:
    """云附件放在 <远端文件夹>/<云附件子目录> 下。"""
    base = (store.get_setting("webdav_folder", "KikiMail") or "KikiMail").strip().strip("/")
    sub = (store.get_setting("webdav_cloud_folder", "cloud") or "cloud").strip().strip("/")
    return f"{base}/{sub}" if base else sub


def cloud_path(store, msg_id: int, name: str) -> str:
    return f"{cloud_dir(store)}/{int(msg_id)}_{safe_name(name, 'attach')}"


def _cloud_ready(store):
    """返回 (客户端, 云目录)；出错转成 MailError。"""
    from .webdav import WebDavError

    client = dav_client(store)
    folder = cloud_dir(store)
    try:
        client.mkcol(folder)
    except WebDavError as exc:
        raise MailError(f"云端目录建不出来：{exc}") from exc
    return client, folder


def upload_attachment_to_cloud(store, msg_id: int, index: int, progress=None) -> dict:
    """把一个附件传到自己的 WebDAV，返回链接。"""
    from .webdav import WebDavError

    row = store.message(msg_id)
    if row is None:
        raise MailError("邮件已不存在")
    acc = dict(store.account(row["account_id"]) or {})
    acc["password"] = secret.decrypt(acc.get("secret") or "")
    folder = store.folder(row["folder_id"])
    if progress:
        progress("正在取附件…")
    with ImapSession(acc) as sess:
        sess.select(folder["name"], readonly=True)
        raw = sess.fetch_raw(int(row["uid"]))
    files = parse_mail(raw, keep_attachments=True).get("attachments") or []
    if index >= len(files):
        raise MailError("附件已不在邮件里")
    name = files[index].get("filename") or f"attach{index + 1}"
    data = files[index].get("_payload") or b""
    if not data:
        raise MailError("这个附件是空的，传上去也没用")
    client, _folder = _cloud_ready(store)
    if progress:
        progress(f"正在上传 {name}…")
    remote = cloud_path(store, msg_id, name)
    try:
        client.put_bytes(remote, data)
    except WebDavError as exc:
        raise MailError(f"上传失败：{exc}") from exc
    url = client.share_url(remote, store.get_setting("webdav_public_base", ""))
    rec = store.add_cloud_file(int(msg_id), name, len(data), remote, url,
                               int(row["account_id"] or 0))
    if store.get_setting("cloud_note_auto", "1") == "1":
        append_cloud_note(store, int(msg_id), url, name)
    return {"record": rec, "name": name, "size": len(data), "remote": remote, "url": url}


def upload_all_attachments_to_cloud(store, msg_id: int, progress=None) -> dict:
    """一封邮件的附件全传上去，逐个报进度。"""
    row = store.message(msg_id)
    if row is None:
        raise MailError("邮件已不存在")
    acc = dict(store.account(row["account_id"]) or {})
    acc["password"] = secret.decrypt(acc.get("secret") or "")
    folder = store.folder(row["folder_id"])
    if progress:
        progress("正在取附件…")
    with ImapSession(acc) as sess:
        sess.select(folder["name"], readonly=True)
        raw = sess.fetch_raw(int(row["uid"]))
    files = parse_mail(raw, keep_attachments=True).get("attachments") or []
    if not files:
        raise MailError("这封邮件里没有附件")
    client, _folder = _cloud_ready(store)
    saved: list[dict] = []
    for i, one in enumerate(files):
        name = one.get("filename") or f"attach{i + 1}"
        data = one.get("_payload") or b""
        if not data:
            continue
        if progress:
            progress(f"正在上传 {name}（{i + 1}/{len(files)}）…")
        remote = cloud_path(store, msg_id, name)
        try:
            client.put_bytes(remote, data)
        except WebDavError as exc:
            raise MailError(f"传 {name} 失败：{exc}") from exc
        url = client.share_url(remote, store.get_setting("webdav_public_base", ""))
        rec = store.add_cloud_file(int(msg_id), name, len(data), remote, url,
                                   int(row["account_id"] or 0))
        if store.get_setting("cloud_note_auto", "1") == "1":
            append_cloud_note(store, int(msg_id), url, name)
        saved.append({"record": rec, "name": name, "size": len(data),
                      "remote": remote, "url": url})
    if not saved:
        raise MailError("附件都是空的，没东西可传")
    return {"files": saved, "count": len(saved)}


def delete_cloud_attachment(store, cid: int, progress=None) -> dict:
    """从云端删掉一个附件；连不上服务器也把本地记录清掉，允许用户自己再删。"""
    from .webdav import WebDavError

    rec = store.cloud_file(cid)
    if not rec:
        raise MailError("这条记录已经不在了")
    remote = rec.get("remote") or ""
    error = ""
    if remote:
        try:
            client = dav_client(store)
            if progress:
                progress("正在删除云端文件…")
            client.delete(remote)
        except (WebDavError, MailError) as exc:
            error = str(exc)
    store.delete_cloud_file(int(cid))
    return {"deleted": True, "remote": remote, "error": error}


def fetch_cloud_file(store, cid: int, target_path: str, progress=None) -> dict:
    """从 WebDAV 取回云附件原件：服务器上的附件过期、被清理也能拿回来。"""
    from .webdav import WebDavError

    rec = store.cloud_file(int(cid))
    if not rec:
        raise MailError("这条云端记录已经不在了")
    remote = rec.get("remote") or ""
    if not remote:
        raise MailError("这条记录没有云端路径，可能上传时没记下来")
    if progress:
        progress("正在从云端取回…")
    client = dav_client(store)
    try:
        data = client.get(remote)
    except WebDavError as exc:
        raise MailError(str(exc)) from exc
    with open(target_path, "wb") as fh:
        fh.write(data)
    return {"path": target_path, "size": len(data), "name": rec.get("name") or ""}


def _inside(target_dir: str, name: str) -> str | None:
    """解压路径必须落在目标目录里，挡住 ../ 这类越界条目。"""
    root = os.path.abspath(target_dir)
    out = os.path.abspath(os.path.join(root, name))
    return out if (out == root or out.startswith(root + os.sep)) else None


def unzip_archive(archive: str, target_dir: str) -> dict:
    """在线解压：zip / tar(.gz/.bz2/.xz) 走标准库，其余格式给明确提示。"""
    lower = (archive or "").lower()
    if not os.path.isfile(archive):
        raise MailError("压缩包还没下载下来")
    os.makedirs(target_dir, exist_ok=True)
    count = 0
    if lower.endswith(".zip"):
        with zipfile.ZipFile(archive) as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                dest = _inside(target_dir, info.filename)
                if dest is None:
                    continue
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with zf.open(info) as src, open(dest, "wb") as out:
                    out.write(src.read())
                count += 1
    elif lower.endswith((".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz")):
        with tarfile.open(archive) as tf:
            for member in tf.getmembers():
                if not member.isfile():
                    continue
                dest = _inside(target_dir, member.name)
                if dest is None:
                    continue
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with tf.extractfile(member) as src, open(dest, "wb") as out:
                    out.write(src.read())
                count += 1
    else:
        raise MailError("这个格式没法在线解压（支持 zip / tar / tar.gz），"
                        "rar / 7z 请用 7-Zip 或 WinRAR 打开")
    return {"files": count, "target": target_dir}


# ------------------------------------------------------------------ 发信
def send_mail(store, account_id: int, draft: dict, progress=None) -> dict:
    acc = dict(store.account(account_id) or {})
    if not acc:
        raise MailError("账户不存在")
    acc["password"] = secret.decrypt(acc.get("secret") or "")
    sender = acc.get("email") or ""
    name = acc.get("display_name") or ""
    to_list = [a for a in (draft.get("to") or []) if a]
    cc_list = [a for a in (draft.get("cc") or []) if a]
    if not to_list:
        raise MailError("收件人为空")
    msg = build_message(
        sender, name, to_list, cc_list,
        draft.get("subject") or "（无主题）",
        draft.get("body_text") or "",
        draft.get("body_html") or None,
        draft.get("attachments") or None,
        reply_to=draft.get("in_reply_to") or "",
        references=draft.get("references") or "",
    )
    if progress:
        progress("正在通过 SMTP 发送…")
    SmtpSession(acc).send(msg)
    raw = msg.as_bytes()

    # 存一份到已发送（本地 + 服务器）
    sent_folder = store.folder_by_role(account_id, "sent")
    if sent_folder is not None:
        try:
            with ImapSession(acc) as sess:
                if progress:
                    progress("正在保存到「已发送」…")
                sess.append(sent_folder["name"], raw)
        except MailError:
            pass
        rec = {
            "account_id": account_id,
            "folder_id": sent_folder["id"],
            "uid": 0,
            "message_id": msg.get("Message-ID", ""),
            "subject": draft.get("subject") or "（无主题）",
            "from_name": name,
            "from_addr": sender,
            "to_addrs": ", ".join(to_list),
            "cc_addrs": ", ".join(cc_list),
            "date_ts": int(time.time()),
            "size": len(raw),
            "seen": 1,
            "flagged": 0,
            "has_attachment": 1 if draft.get("attachments") else 0,
            "snippet": snippet_of(draft.get("body_text") or ""),
            "body_text": draft.get("body_text") or "",
            "body_html": draft.get("body_html") or "",
        }
        store.upsert_message(rec)
    store.refresh_counts()
    return {"to": ", ".join(to_list), "subject": draft.get("subject")}


# ------------------------------------------------------------------ 服务器端操作
def server_action(store, msg_id: int, action: str, value: str | None = None, progress=None) -> dict:
    row = store.message(msg_id)
    if row is None or int(row["uid"] or 0) <= 0:
        return {"skipped": True}
    acc = dict(store.account(row["account_id"]) or {})
    if not acc:
        return {"skipped": True}
    acc["password"] = secret.decrypt(acc.get("secret") or "")
    folder = store.folder(row["folder_id"])
    if folder is None:
        return {"skipped": True}
    uid = int(row["uid"])
    name = folder["name"]
    try:
        # 连服务器都连不上也算一次「没做成」：记下来，下次收信补做，别让本地和服务器悄悄分叉
        with ImapSession(acc) as sess:
            sess.select(name, readonly=False)
            if action == "seen":
                sess.mark_seen(uid, True)
            elif action == "unseen":
                sess.mark_seen(uid, False)
            elif action == "flag":
                sess.mark_flagged(uid, True)
            elif action == "unflag":
                sess.mark_flagged(uid, False)
            elif action == "move" and value:
                if not sess.copy_to(uid, value):
                    raise MailError(f"复制到「{value}」失败")
                sess.delete(uid)
            elif action == "delete":
                sess.delete(uid)
    except MailError:
        # 网络/服务器不给面子：先记下来，下次收信时补做
        store.queue_op(action, row["account_id"], name, uid=uid, value=value or "")
        return {"action": action, "queued": True}
    if action == "seen":
        # 服务器已经认了这次已读，本地这一封从此跟着服务器走（网页标回未读就跟着变）
        store.mark_seen_local_done([msg_id])
    return {"action": action}


def translate_mail(store, msg_id: int, target: str = "", progress=None) -> dict:
    """把一封邮件正文译成 target（空则自动：中文→英文，其它→中文），结果落库缓存。

    有 HTML 正文就在原文上就地翻（只换文字、不动版式），返回的 html 直接顶替正文显示；
    纯文本邮件才退回逐段翻文本。缓存两份：`<lang>` 是纯文本，`<lang>:html` 是原位版。
    """
    row = store.message(int(msg_id))
    if row is None:
        raise MailError("这封邮件已经不在本地了")
    row = dict(row)
    text = translate.body_text_of(row)
    if not text:
        raise MailError("这封邮件还没有正文，先打开它下载正文再翻译")
    lang = translate.pick_target(text, target)
    name = translate.LANGS.get(lang, lang)
    html = row.get("body_html") or ""
    cached_html = store.get_translation(int(msg_id), f"{lang}:html") if html.strip() else ""
    cached_text = store.get_translation(int(msg_id), lang)
    if (html.strip() and cached_html) or (not html.strip() and cached_text):
        return {"text": cached_text or text, "html": cached_html, "lang": lang, "cached": True}
    if progress:
        progress(f"正在翻译成{name}…")
    if html.strip():
        out_html = translate.translate_html(
            html, lang, progress=lambda a, b: progress(f"正在翻译成{name}… {a}/{b}")
            if progress else None)
        out_text = translate.html_to_text_of(out_html)
        store.save_translation(int(msg_id), f"{lang}:html", out_html)
        store.save_translation(int(msg_id), lang, out_text)
        return {"text": out_text, "html": out_html, "lang": lang, "cached": False}
    out = translate.translate_text(text, lang)
    store.save_translation(int(msg_id), lang, out)
    return {"text": out, "html": "", "lang": lang, "cached": False}


def _open_for_folder(store, folder_id: int, readonly: bool = False):
    folder = store.folder(folder_id)
    if folder is None:
        raise MailError("文件夹不存在")
    acc = dict(store.account(folder["account_id"]) or {})
    if not acc:
        raise MailError("账户不存在")
    acc["password"] = secret.decrypt(acc.get("secret") or "")
    sess = ImapSession(acc).open()
    sess.select(folder["name"], readonly=readonly)
    return sess, folder


def purge_message(store, account_id: int, folder_name: str, uid: int, progress=None) -> dict:
    """本地删掉的那封，到服务器上真删掉（不然下次收信又回来）。"""
    acc = dict(store.account(account_id) or {})
    if not acc or int(uid) <= 0:
        return {"skipped": True}
    acc["password"] = secret.decrypt(acc.get("secret") or "")
    try:
        with ImapSession(acc) as sess:
            sess.select(folder_name, readonly=False)
            sess.delete_many([int(uid)])
    except MailError:
        store.queue_op("delete", account_id, folder_name, uid=int(uid))
        return {"deleted": 0, "queued": True}
    return {"deleted": 1}


def bulk_seen(store, folder_id: int, uids: list[int], progress=None) -> dict:
    uids = [int(u) for u in uids if int(u) > 0]
    if not uids:
        return {"seen": 0}
    sess, folder = _open_for_folder(store, folder_id)
    try:
        try:
            sess.mark_seen_many(uids, True)
        except MailError:
            store.queue_op("seen_many", folder["account_id"], folder["name"],
                           uids=",".join(str(u) for u in uids))
            return {"seen": 0, "queued": True}
    finally:
        sess.close()
    return {"seen": len(uids)}


def bulk_trash(store, folder_id: int, uids: list[int], progress=None) -> dict:
    """普通文件夹里的批量删除：服务器上挪进「已删除」，跟单封删除同一套语义。"""
    uids = [int(u) for u in uids if int(u) > 0]
    folder = store.folder(folder_id)
    if not uids or folder is None:
        return {"moved": 0}
    trash = store.folder_by_role(int(folder["account_id"]), "trash")
    if trash is None:
        return bulk_purge(store, folder_id, uids, progress)
    sess, _folder = _open_for_folder(store, folder_id)
    try:
        try:
            for uid in uids:
                if not sess.copy_to(uid, trash["name"]):
                    raise MailError(f"复制到「{trash['name']}」失败")
            sess.delete_many(uids)
        except MailError:
            store.queue_op("trash_many", int(folder["account_id"]), folder["name"],
                           uids=",".join(str(u) for u in uids), value=trash["name"])
            return {"moved": 0, "queued": True}
    finally:
        sess.close()
    return {"moved": len(uids)}


def bulk_purge(store, folder_id: int, uids: list[int], progress=None) -> dict:
    uids = [int(u) for u in uids if int(u) > 0]
    if not uids:
        return {"deleted": 0}
    sess, folder = _open_for_folder(store, folder_id)
    try:
        try:
            sess.delete_many(uids)
        except MailError:
            store.queue_op("delete_many", folder["account_id"], folder["name"],
                           uids=",".join(str(u) for u in uids))
            return {"deleted": 0, "queued": True}
    finally:
        sess.close()
    return {"deleted": len(uids)}


def move_message(store, msg_id: int, target_folder_id: int) -> dict:
    """把一封邮件挪到同账户的另一个文件夹。

    本地先改（界面立刻对），服务器上 COPY 到目标文件夹再删原件；
    服务器那次没成功就排队，下次收信补做，别让本地和服务器的位置长期分叉。
    """
    msg = store.message(int(msg_id))
    if msg is None:
        return {"ok": False, "reason": "邮件不在了"}
    src = store.folder(int(msg["folder_id"]))
    target = store.folder(int(target_folder_id))
    if src is None or target is None:
        return {"ok": False, "reason": "文件夹不存在"}
    if int(src["account_id"]) != int(target["account_id"]):
        return {"ok": False, "reason": "只能挪到同一个邮箱的文件夹里"}
    if int(src["id"]) == int(target["id"]):
        return {"ok": True, "server": False}
    uid = int(msg["uid"] or 0)
    store.move_message(int(msg_id), int(target["id"]))
    if uid <= 0:
        return {"ok": True, "server": False}
    try:
        sess, _folder = _open_for_folder(store, int(src["id"]))
    except MailError as exc:
        return {"ok": True, "server": False, "reason": str(exc)}
    try:
        try:
            if not sess.copy_to(uid, target["name"]):
                raise MailError("服务器复制失败")
            sess.delete_many([uid])
        except MailError:
            store.queue_op("move", int(target["account_id"]), src["name"],
                           uid=uid, value=target["name"])
            return {"ok": True, "server": False, "queued": True}
    finally:
        sess.close()
    return {"ok": True, "server": True}


def bulk_move(store, msg_ids, target_folder_id: int, progress=None) -> dict:
    """把一批邮件挪进同一个文件夹：本地立刻改，服务器按源文件夹分组批量搬。

    服务器那步失败就排队（下次收信补做），不为了几封卡住界面。
    """
    target = store.folder(int(target_folder_id))
    if target is None:
        raise MailError("目标文件夹不存在")
    tgt_acc = int(target["account_id"])
    by_src: dict[int, list[int]] = {}
    moved = 0
    for mid in [int(x) for x in (msg_ids or []) if int(x or 0) > 0]:
        msg = store.message(int(mid))
        if msg is None:
            continue
        if int(msg["account_id"]) != tgt_acc:
            continue
        if int(msg["folder_id"]) == int(target_folder_id):
            continue
        by_src.setdefault(int(msg["folder_id"]), []).append(int(msg["uid"] or 0))
        store.move_message(int(mid), int(target_folder_id))
        moved += 1
    server = 0
    for fid, uids in by_src.items():
        uids = [u for u in uids if u > 0]
        if not uids:
            continue
        src = store.folder(fid)
        if src is None:
            continue
        try:
            sess, _ = _open_for_folder(store, fid)
        except MailError:
            continue
        try:
            if sess.move_many(uids, target["name"]):
                server += len(uids)
            else:
                for uid in uids:
                    store.queue_op("move", tgt_acc, src["name"], uid=uid, value=target["name"])
        finally:
            sess.close()
    if progress:
        progress(f"已移动 {moved} 封（服务器 {server} 封）")
    return {"moved": moved, "server": server}


def _sender_matches(addr: str, patterns: list[str]) -> bool:
    """发件人是否命中名单：支持完整地址、@域名、裸域名。"""
    addr = (addr or "").strip().lower()
    if not addr:
        return False
    for p in patterns:
        p = (p or "").strip().lower()
        if not p:
            continue
        if p.startswith("@"):
            if addr.endswith(p):
                return True
        elif addr == p or addr.endswith("@" + p):
            return True
    return False


def _acc_setting(store, acc: dict, key: str, default: str = "") -> str:
    """账户级设置优先，没有就回退全局同名项。"""
    aid = int(acc.get("id") or 0)
    if aid:
        value = store.get_setting(f"{key}.{aid}", None)
        if value not in (None, ""):
            return value
    return store.get_setting(key, default)


def _split_setting(store, key: str) -> list[str]:
    return [x.strip() for x in (store.get_setting(key, "") or "").split(",") if x.strip()]


def inbox_auto_actions(store, acc: dict, rec: dict, msg_id: int, info: dict, known: dict) -> dict:
    """新进收件箱的一封：黑白名单 → 自动转发 → 自动回复。

    三条都是「开关关着就什么都不做」，错了最多是没动静，不会误删信：
    黑名单只是把这封挪进垃圾箱（本地立刻，服务器下次收信对齐），不直接删。
    """
    out = {"junk": 0, "forwarded": 0, "replied": 0}
    addr = (rec.get("from_addr") or "").strip().lower()
    me = (acc.get("email") or "").strip().lower()
    if not addr or addr == me:
        return out

    black = _split_setting(store, "black_senders")
    white = _split_setting(store, "white_senders")
    junked = False
    if black and _sender_matches(addr, black) and not _sender_matches(addr, white):
        junk = next((v for v in known.values() if v["role"] == "junk"), None)
        if junk is not None:
            store.move_message(int(msg_id), int(junk["id"]))
            if int(rec.get("uid") or 0) > 0:
                store.queue_op("move", int(info.get("account_id") or rec["account_id"]),
                               info["name"], uid=int(rec["uid"]), value=junk["name"])
            out["junk"] = 1
            junked = True

    # 自动转发：开关 + 目标地址都填了才做；黑名单里被扔进垃圾箱的不转发
    if not junked and _acc_setting(store, acc, "auto_forward_on", "0") == "1":
        targets = [a.strip() for a in (_acc_setting(store, acc, "auto_forward_to") or "").split(",") if a.strip()]
        if targets:
            body_row = store.message(int(msg_id))
            body_text = (dict(body_row).get("body_text") or "") if body_row else ""
            draft = {
                "to": targets,
                "subject": "转发：" + (rec.get("subject") or ""),
                "body_text": (f"---------- 自动转发 ----------\n"
                              f"发件人：{rec.get('from_name') or ''} <{rec.get('from_addr') or ''}>\n"
                              f"时间：{time.strftime('%Y-%m-%d %H:%M', time.localtime(int(rec.get('date_ts') or time.time())))}\n"
                              f"收件箱：{acc.get('email') or ''}\n\n" + body_text),
            }
            try:
                send_mail(store, int(acc["id"]), draft)
                out["forwarded"] = 1
            except (MailError, OSError, Exception):
                pass

    # 自动回复：24 小时内同一个发件人只回一次，避免对骂式循环
    if not junked and _acc_setting(store, acc, "autoreply_on", "0") == "1":
        body = _acc_setting(store, acc, "autoreply_body") or ""
        if body.strip():
            log = [x for x in (_acc_setting(store, acc, "autoreply_log") or "").split("|") if x]
            now = int(time.time())
            fresh = [x for x in log if now - int(x.split(":")[-1] or 0) < 86400]
            if not any(x.rsplit(":", 1)[0] == addr for x in fresh):
                draft = {
                    "to": [rec.get("from_addr") or ""],
                    "subject": _acc_setting(store, acc, "autoreply_subject") or ("自动回复：" + (rec.get("subject") or "")),
                    "body_text": body,
                }
                try:
                    send_mail(store, int(acc["id"]), draft)
                    out["replied"] = 1
                    fresh.append(f"{addr}:{now}")
                    store.set_setting(f"autoreply_log.{int(acc['id'])}", "|".join(fresh[-50:]))
                except (MailError, OSError, Exception):
                    pass
    return out


def export_eml(store, msg_id: int, path: str) -> dict:
    """导出一封邮件成 .eml：服务器上能取到原始报文就原样存，取不到就用本地字段拼一个。"""
    msg = store.message(int(msg_id))
    if msg is None:
        raise MailError("邮件不在了")
    msg = dict(msg)
    folder = store.folder(int(msg["folder_id"])) if msg.get("folder_id") else None
    uid = int(msg.get("uid") or 0)
    raw = b""
    if folder is not None and uid > 0:
        try:
            sess, _f = _open_for_folder(store, int(folder["id"]))
        except MailError:
            sess = None
        if sess is not None:
            try:
                raw = sess.fetch_raw(uid) or b""
            except MailError:
                raw = b""
            finally:
                sess.close()
    if raw:
        with open(path, "wb") as fh:
            fh.write(raw)
        return {"path": path, "size": len(raw), "raw": True}
    from email.message import EmailMessage
    from email.utils import formatdate

    em = EmailMessage()
    em["Subject"] = msg.get("subject") or ""
    name = (msg.get("from_name") or "").strip()
    addr = (msg.get("from_addr") or "").strip()
    em["From"] = f"{name} <{addr}>" if name and addr else (addr or name)
    em["To"] = msg.get("to_addrs") or ""
    if msg.get("cc_addrs"):
        em["Cc"] = msg.get("cc_addrs")
    if msg.get("message_id"):
        em["Message-ID"] = msg.get("message_id")
    em["Date"] = formatdate(int(msg.get("date_ts") or 0))
    em.set_content(msg.get("body_text") or "")
    if msg.get("body_html"):
        em.add_alternative(msg.get("body_html") or "", subtype="html")
    data = bytes(em)
    with open(path, "wb") as fh:
        fh.write(data)
    return {"path": path, "size": len(data), "raw": False}


def delete_folder(store, folder_id: int, progress=None) -> dict:
    """删一个自定义文件夹：先删服务器上的（IMAP DELETE），成功后才清本地。

    系统主文件夹（INBOX / 已删除 / 已发送 / 草稿 / 垃圾 这类有 role 的）一律不删，
    删了会把这个账户收信发信的正常路径弄坏。但服务器上的**子文件夹**
    （如 Deleted/Mailspring、Deleted/Mailspring/Snoozed，名字里带 /）只是别的客户端
    留下的空壳，允许删；服务器不让删就退成「只在本机隐藏」，让它从侧栏消失。
    """
    folder = store.folder(int(folder_id))
    if folder is None:
        raise MailError("文件夹不存在")
    role = (folder["role"] or "").strip()
    name = folder["name"] or ""
    is_sub = "/" in name
    if role and role != "custom" and not is_sub:
        raise MailError("这是系统文件夹，不能删")
    acc = dict(store.account(int(folder["account_id"])) or {})
    if not acc:
        raise MailError("账户不存在")
    acc["password"] = secret.decrypt(acc.get("secret") or "")

    error = ""
    removed_remote = False
    try:
        with ImapSession(acc) as sess:
            sess.remove_folder(name)
        removed_remote = True
    except Exception as exc:                    # imaplib 的错五花八门，统一当"服务器不让删"
        error = str(exc) or exc.__class__.__name__
        # 服务器上本来就没了（别的客户端删掉了 / 只是个本地残留行）：
        # 这不叫"不让删"，直接把本地也清掉，否则这行永远删不掉
        low = error.lower()
        if "nonexistent" in low or "unknown folder" in low:
            removed_remote = True
            error = ""

    if removed_remote or not is_sub:
        if not removed_remote and error:
            raise MailError(f"服务器不让删：{error}")
        info = store.remove_folder(int(folder_id))
        return {"name": name, "removed": info.get("removed", 0), "hidden": False, "error": error}

    # 服务器拒绝删子文件夹：退成本机隐藏，侧栏里不再出现（邮件不动）
    raw = store.get_setting("hidden_folders", "") or ""
    ids = {int(x) for x in raw.split(",") if x.strip().lstrip("-").isdigit()}
    ids.add(int(folder_id))
    store.set_setting("hidden_folders", ",".join(str(i) for i in sorted(ids)))
    return {"name": name, "removed": 0, "hidden": True, "error": error}


def create_folder(store, account_id: int, name: str, progress=None) -> dict:
    """新建文件夹；名字里带 / 就建成二级（服务器上也按层级建，父级不存在会先建父级）。

    例如「存档/Paypal」→ 服务器上 存档/Paypal，本地 name 用服务器真实分隔符、
    显示成「存档 / Paypal」，侧栏里缩进挂在父级下面。
    """
    raw = (name or "").strip().strip("/")
    parts = [p.strip() for p in re.split(r"[/\\]+", raw) if p.strip()]
    if not parts:
        raise MailError("文件夹名不能为空")
    acc = dict(store.account(account_id) or {})
    if not acc:
        raise MailError("账户不存在")
    acc["password"] = secret.decrypt(acc.get("secret") or "")
    display = " / ".join(parts)

    with ImapSession(acc) as sess:
        try:
            sess.list_folders()          # 只为拿到服务器的层级分隔符
        except MailError:
            pass
        sep = sess.delimiter or "/"
        for i in range(1, len(parts) + 1):
            sub = sep.join(parts[:i])
            try:
                sess.create(sub)
            except MailError:
                if i == len(parts):
                    raise

    path = sep.join(parts)
    known = {f["name"]: int(f["id"]) for f in store.folders(int(account_id))}
    fid = known.get(path, 0)
    for i in range(1, len(parts) + 1):
        sub = sep.join(parts[:i])
        if sub in known:
            continue
        fid_sub = store.ensure_folder(int(account_id), sub, " / ".join(parts[:i]), "custom")
        if i == len(parts):
            fid = fid_sub
    return {"folder_id": fid, "name": path, "display": display}


def push_labels(store, account_id: int, items, add=(), remove=(), progress=None) -> dict:
    """把标签写到服务器。items 是 [(邮箱文件夹名, uid)]。

    Gmail 用原生标签（网页端/手机端都能看到），其它服务器退回自定义关键字。
    成功一次就记住这个账户「能同步」；服务器明确不吃（中文关键字被拒）就记住
    「不吃」，以后不再反复试——不然每次打标签都要白等一轮超时。
    """
    add = [str(x).strip() for x in (add or []) if str(x).strip()]
    remove = [str(x).strip() for x in (remove or []) if str(x).strip()]
    items = [(str(nm or "").strip(), int(uid))
             for nm, uid in (items or []) if int(uid or 0) > 0 and str(nm or "").strip()]
    if not items or (not add and not remove):
        return {"pushed": 0, "denied": False, "error": ""}
    if store.label_sync_state(int(account_id)) == "deny":
        # 这台服务器不吃标签（中文关键字被拒）：标签就安心留本机，别再弹提示烦人
        return {"pushed": 0, "denied": True, "error": ""}

    acc = dict(store.account(int(account_id)) or {})
    if not acc:
        raise MailError("账户不存在")
    acc["password"] = secret.decrypt(acc.get("secret") or "")

    by_folder: dict[str, list[int]] = {}
    for name, uid in items:
        by_folder.setdefault(name, []).append(uid)

    pushed, error, denied = 0, "", False
    with ImapSession(acc) as sess:
        for name, uids in by_folder.items():
            try:
                sess.select(name, readonly=False)
            except Exception as exc:                 # noqa: BLE001
                error = str(exc) or exc.__class__.__name__
                continue
            done, err = sess.store_labels(uids, add=add, remove=remove)
            pushed += done
            if err:
                error = err
                if done == 0:
                    denied = True
                    break
    if denied:
        store.set_label_sync_state(int(account_id), "deny")
    elif pushed:
        store.set_label_sync_state(int(account_id), "ok")
    if progress:
        progress(f"标签已写入服务器 {pushed} 封")
    return {"pushed": pushed, "denied": denied, "error": error}


def label_targets(store, msg_ids) -> dict[int, list[tuple[str, int]]]:
    """把一批本地邮件 id 换算成 {account_id: [(文件夹名, uid)]}，推送标签用。"""
    ids = [int(x) for x in (msg_ids or []) if int(x or 0) > 0]
    if not ids:
        return {}
    out: dict[int, list[tuple[str, int]]] = {}
    for i in range(0, len(ids), 400):
        part = ids[i:i + 400]
        rows = store.conn().execute(
            "SELECT m.account_id AS acc, m.uid AS uid, f.name AS name FROM messages m "
            "JOIN folders f ON f.id=m.folder_id WHERE m.id IN (%s) AND m.uid>0"
            % ",".join("?" * len(part)), part).fetchall()
        for row in rows:
            out.setdefault(int(row["acc"]), []).append((row["name"] or "", int(row["uid"])))
    return out


def push_labels_for_messages(store, msg_ids, add=(), remove=(), progress=None) -> dict:
    """给一批邮件加/去标签，并推到服务器（失败只记状态，不打扰用户）。"""
    result = {"pushed": 0, "denied": [], "error": ""}
    for acc_id, items in label_targets(store, msg_ids).items():
        try:
            info = push_labels(store, acc_id, items, add=add, remove=remove, progress=progress)
        except Exception as exc:                     # noqa: BLE001
            result["error"] = str(exc) or exc.__class__.__name__
            continue
        result["pushed"] += int(info.get("pushed") or 0)
        if info.get("denied"):
            result["denied"].append(acc_id)
        if info.get("error"):
            result["error"] = info["error"]
    return result


def push_label_rename(store, old: str, new: str, progress=None) -> dict:
    """标签改名：把服务器上带旧名的邮件改成新名（本地改名之前先调这个）。"""
    old, new = (old or "").strip(), (new or "").strip()
    if not old or not new or old == new:
        return {"pushed": 0, "denied": [], "error": ""}
    rows = store.conn().execute(
        "SELECT m.id AS id FROM messages m WHERE m.uid>0 AND "
        "(',' || COALESCE(m.labels,'') || ',') LIKE ?", (f"%,{old},%",)).fetchall()
    return push_labels_for_messages(store, [r["id"] for r in rows], add=[new], remove=[old],
                                    progress=progress)


def push_label_drop(store, name: str, progress=None) -> dict:
    """删标签：把服务器上这个标签从所有邮件上摘掉。"""
    name = (name or "").strip()
    if not name:
        return {"pushed": 0, "denied": [], "error": ""}
    rows = store.conn().execute(
        "SELECT m.id AS id FROM messages m WHERE m.uid>0 AND "
        "(',' || COALESCE(m.labels,'') || ',') LIKE ?", (f"%,{name},%",)).fetchall()
    return push_labels_for_messages(store, [r["id"] for r in rows], remove=[name], progress=progress)


def rename_folder(store, folder_id: int, new_name: str, progress=None) -> dict:
    """改文件夹名：先 IMAP RENAME（子文件夹服务器会跟着改），成功后再改本地。"""
    folder = store.folder(int(folder_id))
    if folder is None:
        raise MailError("文件夹不存在")
    role = (folder["role"] or "").strip()
    if role and role != "custom":
        raise MailError("这是系统文件夹，不能改名")
    new_leaf = (new_name or "").strip().strip("/")
    if not new_leaf or "/" in new_leaf or "\\" in new_leaf:
        raise MailError("名字不能为空，也不能带斜杠")
    old = folder["name"] or ""
    parts = [p for p in re.split(r"[/\\]+", old) if p]
    parts[-1] = new_leaf
    acc = dict(store.account(int(folder["account_id"])) or {})
    if not acc:
        raise MailError("账户不存在")
    acc["password"] = secret.decrypt(acc.get("secret") or "")
    with ImapSession(acc) as sess:
        try:
            sess.list_folders()
        except MailError:
            pass
        sep = sess.delimiter or "/"
        target = sep.join(parts)
        if target != old:
            sess.rename_folder(old, target)
    store.rename_folder_local(int(folder_id), target, " / ".join(parts))
    return {"name": target, "display": " / ".join(parts)}


def rules_on_scope(store, folder_id=None, account_id=None, view=None, progress=None) -> dict:
    """把现有邮件按规则重跑一遍（整理本地；服务器上的位置等下次收信/操作再对齐）。"""
    rows = store.query_messages(view=view, folder_id=folder_id, account_id=account_id, limit=5000)
    rules = store.rules()
    if not rules:
        return {"matched": 0, "scanned": 0}
    moved = 0
    matched = 0
    for row in rows:
        msg = dict(row)
        msg["account_email"] = row.get("account_email") or ""
        known = {}
        for f in store.folders(msg["account_id"]):
            known[f["display"]] = f["id"]
            known[f["name"]] = f["id"]

        hits = run_rules(store, rules, msg, apply_move=lambda v, k=known: k.get(v))
        if hits:
            matched += 1
        target = msg.get("_target_folder")
        if not target:
            continue
        if target == "__junk__":
            hit = next((f["id"] for f in store.folders(msg["account_id"]) if f["role"] == "junk"), None)
        elif target == "__trash__":
            hit = next((f["id"] for f in store.folders(msg["account_id"]) if f["role"] == "trash"), None)
        else:
            hit = target
        if hit and int(hit) != int(msg["folder_id"]):
            store.move_message(msg["id"], hit)
            moved += 1
    store.refresh_counts()
    return {"matched": matched, "moved": moved, "scanned": len(rows)}


def _seen_local_done(store, account_id, uids) -> None:
    """补做成功后交还控制权：这些邮件此后已读完全跟着服务器走。"""
    try:
        store.mark_seen_local_done_uids(int(account_id), uids)
    except Exception:
        pass


def _apply_op(store, sess, op) -> None:
    """把一条待补做的操作在服务器上执行掉。"""
    kind = op["kind"]
    uids = [int(x) for x in (op["uids"] or "").split(",") if x.strip().isdigit()]
    if kind == "seen_many":
        sess.mark_seen_many(uids, True)
        _seen_local_done(store, op["account_id"], uids)
    elif kind == "delete_many":
        sess.delete_many(uids)
    elif kind == "trash_many" and op["value"]:
        for uid in uids:
            if not sess.copy_to(uid, op["value"]):
                raise MailError(f"复制到「{op['value']}」失败")
        sess.delete_many(uids)
    elif kind == "seen":
        sess.mark_seen_many([int(op["uid"])], True)
        _seen_local_done(store, op["account_id"], [int(op["uid"])])
    elif kind == "unseen":
        sess.mark_seen_many([int(op["uid"])], False)
    elif kind == "flag":
        sess.mark_flagged(int(op["uid"]), True)
    elif kind == "unflag":
        sess.mark_flagged(int(op["uid"]), False)
    elif kind == "delete":
        sess.delete_many([int(op["uid"])])
    elif kind == "move" and op["value"]:
        if not sess.copy_to(int(op["uid"]), op["value"]):
            raise MailError(f"复制到「{op['value']}」失败")
        sess.delete(int(op["uid"]))
    else:
        return


def flush_pending(store, account_id: int, sess, progress=None) -> int:
    """补做上次没成功的服务器操作（同账户）。"""
    done = 0
    failed = 0
    for op in store.pending_ops(300):
        if int(op["account_id"]) != int(account_id):
            continue
        try:
            sess.select(op["folder_name"], readonly=False)
            _apply_op(store, sess, op)
            store.drop_op(op["id"])
            done += 1
        except MailError:
            # 一条坏操作不该把后面的全挡住；连着失败几次就收手，留到下次收信
            failed += 1
            if failed >= 3:
                break
    return done


def verify_account(store, account_id: int, progress=None) -> dict:
    acc = dict(store.account(account_id) or {})
    if not acc:
        raise MailError("账户不存在")
    acc["password"] = secret.decrypt(acc.get("secret") or "")
    text = test_account(acc)
    return {"text": text}


def verify_account_dict(acc: dict, progress=None) -> dict:
    """新增账户时验证尚未入库的配置。"""
    work = dict(acc)
    work["password"] = work.get("password") or secret.decrypt(work.get("secret") or "")
    text = test_account(work)
    return {"text": text}


def oauth_wait(flow, progress=None) -> dict:
    """在后台线程里等浏览器回跳，拿到授权码后换 token。"""
    if progress:
        progress("等待浏览器授权…")
    return flow.wait()


def rulepack_sync(store, progress=None) -> dict:
    """后台拉规则包并装进本地规则表。"""
    from . import rulepack

    if progress:
        progress("正在更新规则包…")
    return rulepack.sync(store)
