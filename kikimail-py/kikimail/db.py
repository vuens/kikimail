"""SQLite 存储层：账户、文件夹、邮件、规则、设置。

同一个库文件被 UI 线程和同步线程共同访问，每个线程持有自己的连接。
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time

from .config import db_path
from .netmail import detect_role, folder_display, is_hidden_folder

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE,
    display_name TEXT DEFAULT '',
    provider TEXT DEFAULT 'custom',
    imap_host TEXT DEFAULT '',
    imap_port INTEGER DEFAULT 993,
    smtp_host TEXT DEFAULT '',
    smtp_port INTEGER DEFAULT 465,
    smtp_ssl INTEGER DEFAULT 1,
    starttls INTEGER DEFAULT 0,
    username TEXT DEFAULT '',
    secret TEXT DEFAULT '',
    oauth TEXT DEFAULT '',
    oauth_secret TEXT DEFAULT '',
    color TEXT DEFAULT '#2f6fed',
    signature TEXT DEFAULT '',
    sync_days INTEGER DEFAULT 30,
    created_at TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS folders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    display TEXT NOT NULL,
    role TEXT DEFAULT 'custom',
    unread INTEGER DEFAULT 0,
    total INTEGER DEFAULT 0,
    UNIQUE(account_id, name)
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL,
    folder_id INTEGER NOT NULL,
    uid INTEGER DEFAULT 0,
    message_id TEXT DEFAULT '',
    subject TEXT DEFAULT '',
    from_name TEXT DEFAULT '',
    from_addr TEXT DEFAULT '',
    to_addrs TEXT DEFAULT '',
    cc_addrs TEXT DEFAULT '',
    date_ts INTEGER DEFAULT 0,
    size INTEGER DEFAULT 0,
    seen INTEGER DEFAULT 0,
    flagged INTEGER DEFAULT 0,
    answered INTEGER DEFAULT 0,
    has_attachment INTEGER DEFAULT 0,
    attach_names TEXT DEFAULT '',
    snippet TEXT DEFAULT '',
    body_text TEXT,
    body_html TEXT,
    thread_key TEXT DEFAULT '',
    labels TEXT DEFAULT '',
    to_me INTEGER DEFAULT 1,
    snooze_until INTEGER DEFAULT 0,
    todo INTEGER DEFAULT 0,
    todo_due INTEGER DEFAULT 0,
    todo_done INTEGER DEFAULT 0,
    note TEXT DEFAULT '',
    todo_files TEXT DEFAULT '',
    viewed_at INTEGER DEFAULT 0,
    UNIQUE(account_id, folder_id, uid)
);
CREATE INDEX IF NOT EXISTS idx_msg_folder_date ON messages(folder_id, date_ts DESC);
CREATE INDEX IF NOT EXISTS idx_msg_thread ON messages(thread_key);
CREATE INDEX IF NOT EXISTS idx_msg_account ON messages(account_id, folder_id);
CREATE TABLE IF NOT EXISTS rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    enabled INTEGER DEFAULT 1,
    priority INTEGER DEFAULT 100,
    match_all INTEGER DEFAULT 1,
    account_id INTEGER,
    conditions TEXT DEFAULT '[]',
    actions TEXT DEFAULT '[]',
    source TEXT DEFAULT '',
    created_at TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS translations (
    msg_id INTEGER NOT NULL,
    lang TEXT NOT NULL,
    text TEXT DEFAULT '',
    ts INTEGER DEFAULT 0,
    PRIMARY KEY (msg_id, lang)
);
CREATE TABLE IF NOT EXISTS deleted_uids (
    account_id INTEGER NOT NULL,
    folder_name TEXT NOT NULL,
    uid INTEGER NOT NULL,
    ts INTEGER DEFAULT 0,
    PRIMARY KEY (account_id, folder_name, uid)
);
CREATE TABLE IF NOT EXISTS pending_ops (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    account_id INTEGER NOT NULL,
    folder_name TEXT NOT NULL,
    uid INTEGER DEFAULT 0,
    uids TEXT DEFAULT '',
    value TEXT DEFAULT '',
    ts INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS cloud_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id INTEGER DEFAULT 0,
    account_id INTEGER DEFAULT 0,
    name TEXT DEFAULT '',
    size INTEGER DEFAULT 0,
    remote TEXT DEFAULT '',
    url TEXT DEFAULT '',
    created_at INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS contacts (
    email TEXT PRIMARY KEY,
    name TEXT DEFAULT '',
    ts INTEGER DEFAULT 0
);
"""

_HEADER_PREFIX = re.compile(
    r"^\s*(?:(?:re|fw|fwd|aw|sv|回复|答复|转发|转)\s*[:：]\s*)+", re.IGNORECASE
)

_NOW = "CAST(strftime('%s','now') AS INTEGER)"
_QUERY_TOKEN = re.compile(r'(from|to|subject|snippet|label|has|is):("[^"]*"|\S+)', re.IGNORECASE)

# Gmail 的「所有邮件 / 重要邮件 / 已加星标 / 已延后」不是真正的文件夹，是标签视图：
# 同一封邮件同时属于收件箱和这些标签。真按文件夹去收，后收的那个会把邮件从先收的
# 那个手里搬走（同一封 Message-ID 只留一份），收件箱就会每轮都是空的。
LABEL_VIEW_ROLES = ("archive", "important", "starred", "snoozed")


def is_label_view(name: str, role: str) -> bool:
    """是不是「标签视图」文件夹：Gmail 命名空间下的 archive/important/starred/snoozed。"""
    return str(role or "") in LABEL_VIEW_ROLES and str(name or "").startswith("[Gmail]/")


def parse_query(text: str) -> tuple[str, list[str]]:
    """把搜索框里的语法拆成 SQL 条件。

    from:张工  to:me  subject:"环网 割接"  has:attachment  is:unread  is:starred
    is:snoozed  label:财务，其余裸词按 主题/发件人/摘要 模糊匹配。
    """
    text = (text or "").strip()
    if not text:
        return "", []
    where: list[str] = []
    args: list[str] = []
    free: list[str] = []
    pos = 0
    for match in _QUERY_TOKEN.finditer(text):
        chunk = text[pos:match.start()].strip()
        if chunk:
            free.extend(chunk.split())
        pos = match.end()
        name = match.group(1).lower()
        value = match.group(2).strip().strip('"').strip()
        if not value:
            continue
        if name == "from":
            where.append("(m.from_addr LIKE ? OR m.from_name LIKE ?)")
            args += [f"%{value}%", f"%{value}%"]
        elif name == "to":
            where.append("(m.to_addrs LIKE ? OR m.cc_addrs LIKE ?)")
            args += [f"%{value}%", f"%{value}%"]
        elif name == "subject":
            where.append("m.subject LIKE ?")
            args.append(f"%{value}%")
        elif name == "snippet":
            where.append("m.snippet LIKE ?")
            args.append(f"%{value}%")
        elif name == "label":
            where.append("m.labels LIKE ?")
            args.append(f"%{value}%")
        elif name == "has":
            if value.lower() in ("attachment", "attach", "file", "附件"):
                where.append("m.has_attachment=1")
        elif name == "at":
            # at:me / @我：收件人里出现了这个账户自己的地址
            if value.lower() in ("me", "我", "self"):
                where.append(
                    "m.to_addrs LIKE '%' || (SELECT email FROM accounts WHERE id=m.account_id) || '%'")
        elif name == "is":
            flag = value.lower()
            if flag in ("unread", "未读"):
                where.append("m.seen=0")
            elif flag in ("read", "已读"):
                where.append("m.seen=1")
            elif flag in ("starred", "flagged", "星标"):
                where.append("m.flagged=1")
            elif flag in ("snoozed", "snooze", "稍后"):
                where.append("COALESCE(m.snooze_until,0)>" + _NOW)
            elif flag in ("attach", "attachment", "附件"):
                where.append("m.has_attachment=1")
    tail = text[pos:].strip()
    if tail:
        free.extend(tail.split())
    for word in free:
        like = f"%{word}%"
        where.append("(m.subject LIKE ? OR m.from_name LIKE ? OR m.from_addr LIKE ? OR m.snippet LIKE ?)")
        args += [like, like, like, like]
    return " AND ".join(f"({w})" for w in where), args


def thread_key_of(subject: str, message_id: str = "") -> str:
    s = _HEADER_PREFIX.sub("", subject or "").strip().lower()
    s = re.sub(r"\s+", " ", s)
    return s or (message_id or "")


class Store:
    def __init__(self, path=None):
        self.path = str(path or db_path())
        self._local = threading.local()
        with self.conn() as c:
            c.executescript(SCHEMA)
            self._migrate(c)
            c.commit()

    @staticmethod
    def _migrate(c: sqlite3.Connection):
        cols = {r[1] for r in c.execute("PRAGMA table_info(messages)").fetchall()}
        for name, ddl in (
            ("attach_names", "ALTER TABLE messages ADD COLUMN attach_names TEXT DEFAULT ''"),
            ("to_me", "ALTER TABLE messages ADD COLUMN to_me INTEGER DEFAULT 1"),
            ("snooze_until", "ALTER TABLE messages ADD COLUMN snooze_until INTEGER DEFAULT 0"),
            ("todo", "ALTER TABLE messages ADD COLUMN todo INTEGER DEFAULT 0"),
            ("todo_due", "ALTER TABLE messages ADD COLUMN todo_due INTEGER DEFAULT 0"),
            ("todo_done", "ALTER TABLE messages ADD COLUMN todo_done INTEGER DEFAULT 0"),
            ("note", "ALTER TABLE messages ADD COLUMN note TEXT DEFAULT ''"),
            ("todo_files", "ALTER TABLE messages ADD COLUMN todo_files TEXT DEFAULT ''"),
            ("viewed_at", "ALTER TABLE messages ADD COLUMN viewed_at INTEGER DEFAULT 0"),
            # 「本机刚点了已读、还没确认推上服务器」的标记：同步时别拿服务器的未读把它
            # 盖回去；推成功后清掉，之后这一封的已读完全跟着服务器走（网页标回未读就变未读）
            ("seen_local", "ALTER TABLE messages ADD COLUMN seen_local INTEGER DEFAULT 0"),
        ):
            if name not in cols:
                c.execute(ddl)
        acc_cols = {r[1] for r in c.execute("PRAGMA table_info(accounts)").fetchall()}
        for name, ddl in (
            ("oauth", "ALTER TABLE accounts ADD COLUMN oauth TEXT DEFAULT ''"),
            ("oauth_secret", "ALTER TABLE accounts ADD COLUMN oauth_secret TEXT DEFAULT ''"),
            ("sort_index", "ALTER TABLE accounts ADD COLUMN sort_index INTEGER DEFAULT 0"),
            ("pinned", "ALTER TABLE accounts ADD COLUMN pinned INTEGER DEFAULT 0"),
        ):
            if name not in acc_cols:
                c.execute(ddl)
        rule_cols = {r[1] for r in c.execute("PRAGMA table_info(rules)").fetchall()}
        if "source" not in rule_cols:
            c.execute("ALTER TABLE rules ADD COLUMN source TEXT DEFAULT ''")
        # pushed=1 表示这笔「本地已删」已经在服务器上也删掉了，不用每轮同步再推一遍
        du_cols = {r[1] for r in c.execute("PRAGMA table_info(deleted_uids)").fetchall()}
        if "pushed" not in du_cols:
            c.execute("ALTER TABLE deleted_uids ADD COLUMN pushed INTEGER DEFAULT 0")
        # 一次性：老账户的「最近 30 天」统一放宽成「全部邮件」，否则服务器上的历史邮件永远收不下来。
        # 用 user_version 记版本，保证只放宽一次；之后用户自己选 30 天不会被改回去。
        if c.execute("PRAGMA user_version").fetchone()[0] < 1:
            c.execute("UPDATE accounts SET sync_days=0 WHERE sync_days BETWEEN 1 AND 30")
            c.execute("PRAGMA user_version=1")

        # 一次性：老库的账户 sort_index 全是 0（撞号），拖完排序会跟没拖一样。
        # 只在「全一样」时按 id 归一化，用户已经排过的顺序不动。
        if c.execute("PRAGMA user_version").fetchone()[0] < 2:
            vals = [r[0] for r in c.execute("SELECT sort_index FROM accounts").fetchall()]
            if len(vals) > 1 and len(set(vals)) == 1:
                for i, row in enumerate(c.execute("SELECT id FROM accounts ORDER BY id").fetchall()):
                    c.execute("UPDATE accounts SET sort_index=? WHERE id=?", (i, int(row[0])))
            c.execute("PRAGMA user_version=2")

        # 一次性：文件夹显示名重算。Outlook 的 Deleted / Deleted/Mailspring / … 原来
        # 都显示成「已删除」，侧栏三条同名；新规则给子文件夹带上父级名字。
        if c.execute("PRAGMA user_version").fetchone()[0] < 3:
            for row in c.execute("SELECT id, name FROM folders").fetchall():
                disp = folder_display(row["name"])
                if disp:
                    c.execute("UPDATE folders SET display=? WHERE id=?", (disp, int(row["id"])))
            c.execute("PRAGMA user_version=3")

        # 一次性：所有账户的「显示名称」统一成 @ 前面那段。老数据里有的存成整串邮箱、
        # 有的干脆空着，发出去的信件显示的发件人就是一串地址。只动「空的 / 带 @ 的」，
        # 已经写成人名（演示用户、老用户…）的不碰。
        if c.execute("PRAGMA user_version").fetchone()[0] < 4:
            for row in c.execute("SELECT id, email, display_name FROM accounts").fetchall():
                email = (row["email"] or "").strip()
                local = email.split("@")[0] if "@" in email else email
                name = (row["display_name"] or "").strip()
                if local and (not name or "@" in name):
                    c.execute("UPDATE accounts SET display_name=? WHERE id=?", (local, int(row["id"])))
            c.execute("PRAGMA user_version=4")

        # 一次性：v4 曾把「显示名称 = 整串邮箱」的账户改成了 @ 前面那段，那不是用户要的。
        # 这里把它改回来：显示名称跟邮箱地址保持一致；真名（演示用户、老用户…）不动。
        if c.execute("PRAGMA user_version").fetchone()[0] < 5:
            for row in c.execute("SELECT id, email, display_name FROM accounts").fetchall():
                email = (row["email"] or "").strip()
                local = email.split("@")[0] if "@" in email else email
                name = (row["display_name"] or "").strip()
                if email and (not name or name.lower() == local.lower()):
                    c.execute("UPDATE accounts SET display_name=? WHERE id=?", (email, int(row["id"])))
            c.execute("PRAGMA user_version=5")

        # 一次性：Gmail 的文件夹在服务器上都挂在 [Gmail] 这个命名空间容器下，
        # 侧栏却多套了一层「[Gmail] / 已发邮件」。把子项提成一级菜单，容器本身删掉。
        if c.execute("PRAGMA user_version").fetchone()[0] < 6:
            shims = ("[gmail]", "[google mail]")
            rows = c.execute("SELECT id, name, display FROM folders").fetchall()
            for row in rows:
                name = (row["name"] or "").strip()
                if "/" not in name:
                    continue
                top, rest = name.split("/", 1)
                if top.strip().lower() not in shims:
                    continue
                c.execute("UPDATE folders SET display=? WHERE id=?", (rest, int(row["id"])))
            for row in rows:
                name = (row["name"] or "").strip()
                if name.lower() not in shims:
                    continue
                has_mail = c.execute("SELECT 1 FROM messages WHERE folder_id=? LIMIT 1",
                                     (int(row["id"]),)).fetchone()
                if has_mail:
                    # 万一有信落在容器上（有的服务器会），留着当普通文件夹，别把信弄丢
                    c.execute("UPDATE folders SET display=? WHERE id=?", ("其他", int(row["id"])))
                else:
                    c.execute("DELETE FROM folders WHERE id=?", (int(row["id"]),))
            c.execute("PRAGMA user_version=6")

        # 一次性：Gmail 侧栏顺序对齐 Gmail 网页版（收件箱 / 已加星标 / 已延后 / 重要邮件 /
        # 已发邮件 / 草稿 / 所有邮件 / 垃圾邮件 / 已删除邮件 / 标签），顺手把「购物」去掉。
        if c.execute("PRAGMA user_version").fetchone()[0] < 7:
            for row in c.execute("SELECT id, name FROM folders").fetchall():
                name = (row["name"] or "").strip()
                if is_hidden_folder(name):
                    has_mail = c.execute("SELECT 1 FROM messages WHERE folder_id=? LIMIT 1",
                                         (int(row["id"]),)).fetchone()
                    if not has_mail:
                        c.execute("DELETE FROM folders WHERE id=?", (int(row["id"]),))
                        continue
                disp = folder_display(name)
                if disp:
                    c.execute("UPDATE folders SET display=?, role=? WHERE id=?",
                              (disp, detect_role(name), int(row["id"])))
            c.execute("PRAGMA user_version=7")

        # 一次性：正文图片改成默认加载。老库里这个开关早被写成 "0"（旧默认是关），
        # 光改代码默认值对老账户不生效——这里统一翻成开，用户之后想关自己关。
        if c.execute("PRAGMA user_version").fetchone()[0] < 8:
            row = c.execute("SELECT value FROM settings WHERE key='auto_load_images'").fetchone()
            if row is None or (row[0] or "") == "0":
                c.execute(
                    "INSERT INTO settings (key, value) VALUES ('auto_load_images','1') "
                    "ON CONFLICT(key) DO UPDATE SET value='1'"
                )
            c.execute("PRAGMA user_version=8")

    # ------------------------------------------------------------ 连接
    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=20)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            c.execute("PRAGMA foreign_keys=ON")
            self._local.conn = c
        return c

    def close(self):
        c = getattr(self._local, "conn", None)
        if c is not None:
            c.close()
            self._local.conn = None

    # ------------------------------------------------------------ 账户
    def save_account(self, acc: dict) -> int:
        c = self.conn()
        fields = [
            "email", "display_name", "provider", "imap_host", "imap_port",
            "smtp_host", "smtp_port", "smtp_ssl", "starttls", "username",
            "secret", "oauth", "oauth_secret", "color", "signature", "sync_days",
        ]
        data = {k: acc.get(k) for k in fields}
        data = {k: (v if v is not None else "") for k, v in data.items()}
        # 显示名称留空时默认跟邮箱地址一模一样；用户自己写的（哪怕就是整串邮箱）原样保留
        name = str(data.get("display_name") or "").strip()
        email = str(data.get("email") or "").strip()
        if email and not name:
            data["display_name"] = email
        acc_id = acc.get("id")
        if acc_id:
            sets = ", ".join(f"{k}=?" for k in fields)
            c.execute(f"UPDATE accounts SET {sets} WHERE id=?", [data[k] for k in fields] + [acc_id])
        else:
            data["created_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            cols = ", ".join(fields + ["created_at"])
            marks = ", ".join("?" for _ in fields + ["created_at"])
            cur = c.execute(f"INSERT INTO accounts ({cols}) VALUES ({marks})", [data[k] for k in fields] + [data["created_at"]])
            acc_id = cur.lastrowid
            # 新账户一律排到最后：sort_index 默认 0 会跟第一个账户撞号，加载时顺序就乱
            nxt = c.execute("SELECT COALESCE(MAX(sort_index), -1) + 1 FROM accounts WHERE id <> ?",
                            (acc_id,)).fetchone()[0]
            c.execute("UPDATE accounts SET sort_index=? WHERE id=?", (nxt, acc_id))
        c.commit()
        return int(acc_id)

    def accounts(self) -> list[sqlite3.Row]:
        return list(
            self.conn().execute(
                "SELECT * FROM accounts ORDER BY sort_index, id"
            ).fetchall()
        )

    def reorder_accounts(self, ids: list[int]):
        """按给定顺序写回 sort_index，用于侧栏拖动 / 上移下移排序。"""
        c = self.conn()
        for index, acc_id in enumerate(ids):
            c.execute("UPDATE accounts SET sort_index=? WHERE id=?", (index, int(acc_id)))
        c.commit()

    def rename_account(self, acc_id: int, display: str):
        c = self.conn()
        c.execute("UPDATE accounts SET display_name=? WHERE id=?", (display, int(acc_id)))
        c.commit()

    # ------------------------------------------------------------ 常用邮箱
    def set_account_pinned(self, acc_id: int, pinned: bool):
        c = self.conn()
        c.execute("UPDATE accounts SET pinned=? WHERE id=?", (1 if pinned else 0, int(acc_id)))
        c.commit()

    def toggle_account_pinned(self, acc_id: int) -> bool:
        row = self.conn().execute("SELECT pinned FROM accounts WHERE id=?", (int(acc_id),)).fetchone()
        target = not bool(row["pinned"]) if row else True
        self.set_account_pinned(acc_id, target)
        return target

    def pinned_account_ids(self) -> list[int]:
        rows = self.conn().execute(
            "SELECT id FROM accounts WHERE pinned=1 ORDER BY sort_index, id"
        ).fetchall()
        return [int(r["id"]) for r in rows]

    def _inbox_view_cond(self) -> str:
        """「常用收件箱」只看被设为常用的邮箱；一个都没设就退回全部收件箱。

        注意要沿用原 inbox_all 的条件（稍后处理中的邮件不算在收件箱里）。
        """
        base = self._VIEW_SQL["inbox_all"]
        pinned = self.pinned_account_ids()
        if not pinned:
            return base
        return base + " AND m.account_id IN (" + ",".join(str(i) for i in pinned) + ")"

    def _view_cond(self, view: str) -> str:
        if view == "inbox_all":
            return self._inbox_view_cond()
        if view and view.startswith("label:"):
            # 侧栏账户下的「标签」行：只挑带这个标签的邮件（跨文件夹）
            name = view[len("label:"):].replace("'", "''")
            return ("(',' || COALESCE(m.labels,'') || ',') LIKE '%," + name + ",%'")
        return self._VIEW_SQL.get(view, "1=1")

    # ------------------------------------------------------------ 批量操作
    def _scope_where(self, folder_id=None, account_id=None, view=None):
        where, args = [], []
        if folder_id is not None:
            where.append("m.folder_id=?")
            args.append(int(folder_id))
        elif view:
            cond = self._view_cond(view)
            if cond:
                where.append(cond)
        if account_id:
            where.append("m.account_id=?")
            args.append(int(account_id))
        return ("WHERE " + " AND ".join(where)) if where else "", args

    def scope_ids(self, folder_id=None, account_id=None, view=None) -> list[tuple[int, int, int]]:
        """返回范围内的 (消息 id, 文件夹 id, uid)，uid>0 表示服务器上也有一份。"""
        clause, args = self._scope_where(folder_id, account_id, view)
        rows = self.conn().execute(
            "SELECT m.id, m.folder_id, m.uid FROM messages m JOIN folders f ON m.folder_id=f.id "
            + clause,
            args,
        ).fetchall()
        return [(int(r["id"]), int(r["folder_id"]), int(r["uid"] or 0)) for r in rows]

    def mark_all_read(self, folder_id=None, account_id=None, view=None) -> int:
        clause, args = self._scope_where(folder_id, account_id, view)
        extra = " AND m.seen=0" if clause else "WHERE m.seen=0"
        c = self.conn()
        cur = c.execute(
            "UPDATE messages SET seen=1, seen_local=1 WHERE id IN (SELECT m.id FROM messages m "
            "JOIN folders f ON m.folder_id=f.id " + clause + extra + ")",
            args,
        )
        c.commit()
        return int(cur.rowcount or 0)

    def clear_messages(self, folder_id=None, account_id=None, view=None) -> list[tuple[int, int]]:
        """删除范围内的本地邮件，返回 [(文件夹 id, uid)] 供服务器端同步删除。"""
        targets = self.scope_ids(folder_id, account_id, view)
        c = self.conn()
        for msg_id, _fid, _uid in targets:
            c.execute("DELETE FROM messages WHERE id=?", (msg_id,))
        c.commit()
        return [(fid, uid) for _mid, fid, uid in targets if uid > 0]

    # ------------------------------------------------------------ 文件夹提醒
    def muted_folders(self) -> set[int]:
        raw = self.get_setting("muted_folders", "")
        out: set[int] = set()
        for part in (raw or "").split(","):
            part = part.strip()
            if part.isdigit():
                out.add(int(part))
        return out

    def set_folder_muted(self, folder_id: int, muted: bool):
        ids = self.muted_folders()
        if muted:
            ids.add(int(folder_id))
        else:
            ids.discard(int(folder_id))
        self.set_setting("muted_folders", ",".join(str(i) for i in sorted(ids)))


    def account(self, acc_id: int):
        return self.conn().execute("SELECT * FROM accounts WHERE id=?", (acc_id,)).fetchone()

    def normalize_account_colors(self) -> int:
        """让每个账户的圆点色互不相同：重复的按调色板顺序重新分配，返回改动条数。"""
        from .config import pick_account_color

        rows = self.accounts()
        seen: list[str] = []
        changed = 0
        c = self.conn()
        for row in rows:
            color = (row["color"] or "").strip().lower()
            if color and color not in [s.lower() for s in seen]:
                seen.append(color)
                continue
            fresh = pick_account_color(seen)
            seen.append(fresh)
            c.execute("UPDATE accounts SET color=? WHERE id=?", (fresh, row["id"]))
            changed += 1
        if changed:
            c.commit()
        return changed

    def delete_account(self, acc_id: int):
        c = self.conn()
        c.execute("DELETE FROM messages WHERE account_id=?", (acc_id,))
        c.execute("DELETE FROM folders WHERE account_id=?", (acc_id,))
        c.execute("DELETE FROM accounts WHERE id=?", (acc_id,))
        c.commit()

    # ------------------------------------------------------------ 文件夹
    def ensure_folder(self, account_id: int, name: str, display: str, role: str = "custom") -> int:
        c = self.conn()
        row = c.execute(
            "SELECT id, role FROM folders WHERE account_id=? AND name=?", (account_id, name)
        ).fetchone()
        if row:
            if role != "custom" and row["role"] != role:
                c.execute("UPDATE folders SET role=?, display=? WHERE id=?", (role, display, row["id"]))
                c.commit()
            return int(row["id"])
        cur = c.execute(
            "INSERT INTO folders (account_id, name, display, role) VALUES (?,?,?,?)",
            (account_id, name, display, role),
        )
        c.commit()
        return int(cur.lastrowid)

    def remove_folder(self, folder_id: int) -> dict:
        """删掉一个本地文件夹和它里面的邮件记录（服务器那边由 worker 先删）。"""
        c = self.conn()
        folder = c.execute("SELECT * FROM folders WHERE id=?", (int(folder_id),)).fetchone()
        if folder is None:
            return {"removed": 0}
        n = c.execute("SELECT COUNT(*) AS n FROM messages WHERE folder_id=?", (int(folder_id),)).fetchone()
        c.execute("DELETE FROM messages WHERE folder_id=?", (int(folder_id),))
        c.execute("DELETE FROM folders WHERE id=?", (int(folder_id),))
        c.commit()
        muted = self.muted_folders()
        if int(folder_id) in muted:
            muted.discard(int(folder_id))
            self.set_setting("muted_folders", ",".join(str(x) for x in sorted(muted)))
        return {"removed": int(n["n"] if n else 0), "name": folder["name"]}

    def rename_folder_local(self, folder_id: int, new_path: str, new_display: str):
        """服务器改名成功后，把本地这条夹子（连同它的子文件夹前缀）改过来。"""
        c = self.conn()
        folder = c.execute("SELECT * FROM folders WHERE id=?", (int(folder_id),)).fetchone()
        if folder is None:
            return
        old = folder["name"] or ""
        old_disp = folder["display"] or old
        sep = "\\" if ("/" not in old and "\\" in old) else "/"
        c.execute("UPDATE folders SET name=?, display=? WHERE id=?",
                  (new_path, new_display, int(folder_id)))
        prefix = old + sep
        rows = c.execute("SELECT id, name, display FROM folders WHERE account_id=? AND name LIKE ?",
                         (int(folder["account_id"]), prefix + "%")).fetchall()
        for row in rows:
            tail = (row["name"] or "")[len(prefix):]
            disp = (row["display"] or "").replace(old_disp, new_display, 1)
            c.execute("UPDATE folders SET name=?, display=? WHERE id=?",
                      (new_path + sep + tail, disp, int(row["id"])))
        c.commit()

    def folders(self, account_id: int | None = None) -> list[sqlite3.Row]:
        if account_id is None:
            return list(self.conn().execute("SELECT * FROM folders ORDER BY account_id, id").fetchall())
        return list(self.conn().execute(
            "SELECT * FROM folders WHERE account_id=? ORDER BY id", (account_id,)
        ).fetchall())

    def folder(self, folder_id: int):
        return self.conn().execute("SELECT * FROM folders WHERE id=?", (folder_id,)).fetchone()

    def folder_by_role(self, account_id: int, role: str):
        return self.conn().execute(
            "SELECT * FROM folders WHERE account_id=? AND role=? ORDER BY id LIMIT 1",
            (account_id, role),
        ).fetchone()

    def refresh_counts(self):
        c = self.conn()
        c.execute("UPDATE folders SET unread=0, total=0")
        c.execute(
            """UPDATE folders SET
                 unread = (SELECT COUNT(*) FROM messages m WHERE m.folder_id=folders.id AND m.seen=0),
                 total  = (SELECT COUNT(*) FROM messages m WHERE m.folder_id=folders.id)"""
        )
        # 标签视图（[Gmail]/所有邮件 这类）不是真文件夹，数量按账户实时算
        for row in c.execute("SELECT id, account_id, name, role FROM folders").fetchall():
            if not is_label_view(row["name"], row["role"]):
                continue
            cond = self.label_view_cond(row["role"])
            if not cond:
                continue
            base = ("SELECT COUNT(*) FROM messages m JOIN folders f ON m.folder_id=f.id "
                    "WHERE m.account_id=? AND " + cond)
            c.execute(
                f"UPDATE folders SET unread=({base} AND m.seen=0), total=({base}) WHERE id=?",
                (int(row["account_id"]), int(row["account_id"]), int(row["id"])),
            )
        c.commit()

    def label_view_cond(self, role: str) -> str:
        """标签视图对应的过滤条件（配合 m / f 两个别名用）。"""
        role = str(role or "")
        if role == "archive":
            return "f.role NOT IN ('trash', 'junk')"
        if role == "starred":
            return "COALESCE(m.flagged,0)=1 AND f.role<>'trash'"
        if role == "important":
            return "COALESCE(m.labels,'') LIKE '%Important%' AND f.role<>'trash'"
        if role == "snoozed":
            return "COALESCE(m.snooze_until,0)>" + _NOW + " AND f.role<>'trash'"
        return ""

    def folder_stats(self) -> dict[int, tuple[int, int]]:
        rows = self.conn().execute(
            "SELECT folder_id, SUM(seen=0) AS u, COUNT(*) AS t FROM messages GROUP BY folder_id"
        ).fetchall()
        return {r["folder_id"]: (int(r["u"] or 0), int(r["t"] or 0)) for r in rows}

    # ------------------------------------------------------------ 邮件
    def messages_without_body(self, account_id: int, limit: int = 0) -> list[dict]:
        """还没存正文的邮件（新的优先），收信时顺手把它们下全。

        跳过已删除和垃圾箱：那两处的正文没人点开，下下来只是白耗流量。
        """
        sql = (
            "SELECT m.id, m.folder_id, m.uid, m.subject FROM messages m "
            "JOIN folders f ON f.id = m.folder_id "
            "WHERE m.account_id = ? AND m.uid > 0 AND f.role NOT IN ('trash', 'junk') "
            "AND COALESCE(m.body_text, '') = '' AND COALESCE(m.body_html, '') = '' "
            "ORDER BY m.date_ts DESC"
        )
        if limit and int(limit) > 0:
            sql += f" LIMIT {int(limit)}"
        rows = self.conn().execute(sql, (account_id,)).fetchall()
        return [{"id": int(r["id"]), "folder_id": int(r["folder_id"]),
                 "uid": int(r["uid"]), "subject": r["subject"]} for r in rows]

    def existing_uids(self, folder_id: int) -> set[int]:
        rows = self.conn().execute(
            "SELECT uid FROM messages WHERE folder_id=?", (folder_id,)
        ).fetchall()
        return {int(r["uid"]) for r in rows}

    def purge_uids(self, folder_id: int, uids: list[int]) -> int:
        """本地有、服务器上已经没有的邮件（在手机或网页上删了、或者挪去了别的夹子）。

        把本地这几行清掉，返回清掉的条数。注意跟「用户自己删信」不一样：
        这些信在服务器上本来就没了，所以不写墓碑（写了反而会挡住以后同 uid 的新信）。
        """
        uids = [int(u) for u in uids if int(u) > 0]
        if not uids:
            return 0
        c = self.conn()
        n = 0
        for i in range(0, len(uids), 400):
            chunk = uids[i:i + 400]
            marks = ",".join("?" for _ in chunk)
            cur = c.execute(
                f"DELETE FROM messages WHERE folder_id=? AND uid IN ({marks})",
                [int(folder_id)] + chunk,
            )
            n += int(cur.rowcount or 0)
        c.commit()
        if n:
            self.refresh_counts()
        return n

    def add_deleted_uid(self, account_id: int, folder_name: str, uid: int):
        """记一笔墓碑：这封已经在本地删掉了，下次收信别再拉回来。"""
        if int(uid) <= 0:
            return
        c = self.conn()
        c.execute(
            "INSERT OR REPLACE INTO deleted_uids (account_id, folder_name, uid, ts) VALUES (?,?,?,?)",
            (int(account_id), str(folder_name), int(uid), int(time.time())),
        )
        c.commit()

    def add_deleted_uids(self, account_id: int, folder_name: str, uids: list[int]):
        """批量记墓碑：一次事务写完，别一封一 commit（上千封会把界面卡住）。"""
        rows = [(int(account_id), str(folder_name), int(u), int(time.time()))
                for u in uids if int(u) > 0]
        if not rows:
            return
        c = self.conn()
        c.executemany(
            "INSERT OR REPLACE INTO deleted_uids (account_id, folder_name, uid, ts) VALUES (?,?,?,?)",
            rows,
        )
        c.commit()

    def deleted_uids(self, account_id: int, folder_name: str) -> set[int]:
        rows = self.conn().execute(
            "SELECT uid FROM deleted_uids WHERE account_id=? AND folder_name=?",
            (int(account_id), str(folder_name)),
        ).fetchall()
        return {int(r["uid"]) for r in rows}

    def clear_deleted_uids(self, account_id: int, folder_name: str,
                           only_unpushed: bool = True) -> int:
        """清墓碑。"清掉"＝下次收信当这封没删过，服务器上那份会回到列表里。

        只清「还没推到服务器」的那批（pushed=0）：这些本来就没在服务器上删过，
        清掉只会让邮件回来；已经推到服务器的（pushed=1）服务器上本来就没有，
        留着它们只是为了不再重复推，不该靠清墓碑去动。
        """
        sql = "DELETE FROM deleted_uids WHERE account_id=? AND folder_name=?"
        args: list = [int(account_id), str(folder_name)]
        if only_unpushed:
            sql += " AND COALESCE(pushed,0)=0"
        c = self.conn()
        cur = c.execute(sql, args)
        c.commit()
        return int(cur.rowcount or 0)

    def deleted_uid_groups(self, account_id: int, only_unpushed: bool = False) -> dict[str, list[int]]:
        """按原文件夹分组的墓碑：这些邮件本地已经删了，服务器上可能还留着。"""
        sql = "SELECT folder_name, uid FROM deleted_uids WHERE account_id=?"
        if only_unpushed:
            sql += " AND COALESCE(pushed,0)=0"
        sql += " ORDER BY folder_name, uid"
        out: dict[str, list[int]] = {}
        for r in self.conn().execute(sql, (int(account_id),)).fetchall():
            out.setdefault(str(r["folder_name"]), []).append(int(r["uid"]))
        return out

    def mark_deleted_pushed(self, account_id: int, folder_name: str, uids: list[int]):
        """这批量已经在服务器上也删掉了，标记一下，别每轮同步再推一遍。"""
        rows = [(int(account_id), str(folder_name), int(u)) for u in uids if int(u) > 0]
        if not rows:
            return
        c = self.conn()
        c.executemany(
            "UPDATE deleted_uids SET pushed=1 WHERE account_id=? AND folder_name=? AND uid=?",
            rows,
        )
        c.commit()

    # ------------------------------------------------------------ 待补做的服务器操作
    def queue_op(self, kind: str, account_id: int, folder_name: str,
                 uid: int = 0, uids: str = "", value: str = ""):
        """本地已经改完、但服务器那次操作没成功：记下来，下次收信时补做。"""
        c = self.conn()
        c.execute(
            "INSERT INTO pending_ops (kind, account_id, folder_name, uid, uids, value, ts) "
            "VALUES (?,?,?,?,?,?,?)",
            (kind, int(account_id), str(folder_name), int(uid or 0), uids or "", value or "", int(time.time())),
        )
        c.commit()

    def pending_ops(self, limit: int = 300) -> list[sqlite3.Row]:
        return list(self.conn().execute(
            "SELECT * FROM pending_ops ORDER BY id LIMIT ?", (limit,)
        ).fetchall())

    def pending_op_count(self) -> int:
        row = self.conn().execute("SELECT COUNT(*) AS n FROM pending_ops").fetchone()
        return int(row["n"] or 0)

    def drop_op(self, op_id: int):
        c = self.conn()
        c.execute("DELETE FROM pending_ops WHERE id=?", (int(op_id),))
        c.commit()

    # ------------------------------------------------------------ 标签与服务器
    @staticmethod
    def split_labels(text) -> list[str]:
        out: list[str] = []
        for item in str(text or "").split(","):
            name = item.strip()
            if name and name not in out:
                out.append(name)
        return out

    def label_sync_state(self, account_id: int) -> str:
        """这个账户的标签能不能写到服务器：""＝还不知道，"ok"＝能，"deny"＝服务器不吃。"""
        try:
            return str(self.get_setting(f"label_sync:{int(account_id)}", "") or "")
        except Exception:                     # noqa: BLE001
            return ""

    def set_label_sync_state(self, account_id: int, state: str):
        self.set_setting(f"label_sync:{int(account_id)}", state or "")

    def _merge_labels(self, account_id: int, msg_id: int, remote):
        """收信回来时决定这封邮件的标签。

        服务器不吃标签的账户（deny）一律以本地为准，别让服务器那份空 FLAGS
        把本地标签冲掉；知道能同步（ok）就采信服务器，但服务器没带回任何标签时
        仍保留本地——本地刚打的标签可能还没推上去。
        """
        if remote is None:
            return None
        row = self.conn().execute("SELECT COALESCE(labels,'') AS labels FROM messages WHERE id=?",
                                  (int(msg_id),)).fetchone()
        local = self.split_labels(row["labels"] if row else "")
        incoming = self.split_labels(remote)
        state = self.label_sync_state(account_id)
        if state == "deny":
            return ",".join(local)
        if state == "ok":
            return ",".join(incoming or local)
        if not incoming:
            return ",".join(local)
        both = list(local)
        for name in incoming:
            if name not in both:
                both.append(name)
        return ",".join(both)

    def upsert_message(self, m: dict) -> tuple[int, bool]:
        """返回 (message_id, is_new)。同账号同文件夹同 uid 视为同一封；
        服务器端 MOVE 后 uid 会变，所以同账号 + 同 Message-ID 也认作同一封，只更新位置，不新增副本。"""
        c = self.conn()
        uid = int(m.get("uid") or 0)
        if uid == 0:
            uid = -int(time.time() * 1000)
            m["uid"] = uid
        row = c.execute(
            "SELECT id FROM messages WHERE account_id=? AND folder_id=? AND uid=?",
            (m["account_id"], m["folder_id"], uid),
        ).fetchone()
        if row is None and uid > 0 and (m.get("message_id") or "").strip():
            hit = c.execute(
                "SELECT m2.id AS id, m2.folder_id AS folder_id, f.role AS role FROM messages m2 "
                "JOIN folders f ON m2.folder_id=f.id "
                "WHERE m2.account_id=? AND m2.message_id=? AND m2.uid>0 ORDER BY m2.id LIMIT 1",
                (m["account_id"], m["message_id"].strip()),
            ).fetchone()
            if hit is not None:
                if hit["role"] in ("trash", "junk") and int(hit["folder_id"]) != int(m["folder_id"]):
                    # 用户已经在本地把这封挪进「已删除」/「垃圾邮件」，服务器上那份可能还没搬干净。
                    # 这时候只同步已读、星标，绝不把文件夹改回去——否则就是「删了过一会又回来」。
                    frow = c.execute("SELECT name FROM folders WHERE id=?",
                                     (int(m["folder_id"]),)).fetchone()
                    if frow is not None:
                        # 顺手记一笔墓碑：服务器这个文件夹里还留着这封，但本地已经删了，
                        # 下次收信连它的 header 都不用再抓——不然每轮同步都要把整箱重收一遍
                        self.add_deleted_uid(m["account_id"], frow["name"], uid)
                    flags = {k: m.get(k) for k in ("seen", "flagged") if m.get(k) is not None}
                    if flags:
                        sets = ", ".join(f"{k}=?" for k in flags)
                        c.execute(f"UPDATE messages SET {sets} WHERE id=?", list(flags.values()) + [int(hit["id"])])
                        c.commit()
                    return int(hit["id"]), False
                c.execute(
                    "UPDATE messages SET folder_id=?, uid=? WHERE id=?",
                    (m["folder_id"], uid, int(hit["id"])),
                )
                c.commit()
                return int(hit["id"]), False
        cols = [
            "account_id", "folder_id", "uid", "message_id", "subject", "from_name",
            "from_addr", "to_addrs", "cc_addrs", "date_ts", "size", "seen", "flagged",
            "answered", "has_attachment", "attach_names", "snippet", "body_text", "body_html",
            "thread_key", "labels", "to_me",
        ]
        data = {k: m.get(k) for k in cols}
        data["thread_key"] = data["thread_key"] or thread_key_of(data.get("subject") or "", data.get("message_id") or "")
        data["snippet"] = (data.get("snippet") or "")[:300]
        if row:
            pairs = [(k, data[k]) for k in cols
                     if k not in ("account_id", "folder_id", "uid", "labels")
                     and data[k] is not None]
            # 已读 / 星标只升不降：本地刚点过已读、标过星，服务器上那份还没落地，
            # 下一轮把这个 uid 的头再拿一遍时不能把本地状态盖回去（否则就是
            # 「点了已读过一会又变回未读」）。本地这两个动作都会推到服务器，本地是准的。
            sets_parts, vals = [], []
            for k, v in pairs:
                if k == "seen":
                    # 已读跟随服务器：网页上读走了就跟成已读，网页标回未读也跟着变未读。
                    # 唯一按住本地值的是「刚点过已读、还没推成功」的 seen_local=1，
                    # 等推送确认后再交还（见 mark_seen_local_done）。
                    sets_parts.append("seen=CASE WHEN seen_local=1 THEN 1 ELSE ? END")
                elif k == "flagged":
                    sets_parts.append("flagged=CASE WHEN flagged=1 THEN 1 ELSE ? END")
                else:
                    sets_parts.append(f"{k}=?")
                vals.append(v)
            merged = self._merge_labels(m["account_id"], int(row["id"]), data.get("labels"))
            if merged is not None:
                sets_parts.append("labels=?")
                vals.append(merged)
            c.execute(f"UPDATE messages SET {', '.join(sets_parts)} WHERE id=?", vals + [row["id"]])
            c.commit()
            return int(row["id"]), False
        marks = ", ".join("?" for _ in cols)
        cur = c.execute(f"INSERT INTO messages ({', '.join(cols)}) VALUES ({marks})", [data[k] for k in cols])
        c.commit()
        return int(cur.lastrowid), True

    def message(self, msg_id: int):
        return self.conn().execute("SELECT * FROM messages WHERE id=?", (msg_id,)).fetchone()

    def sibling_ids(self, msg_id: int) -> list[int]:
        """同一账户里同一封邮件的所有本地记录（正常情况只有一条，
        老版本同步可能留下多份副本；删信、标已读时要一起处理）。"""
        row = self.message(int(msg_id))
        if row is None:
            return []
        mid = (row["message_id"] or "").strip()
        if not mid:
            return [int(msg_id)]
        rows = self.conn().execute(
            "SELECT id FROM messages WHERE account_id=? AND message_id=?",
            (row["account_id"], mid),
        ).fetchall()
        ids = [int(r["id"]) for r in rows]
        return ids or [int(msg_id)]

    # ------------------------------------------------------------ 译文缓存
    def save_translation(self, msg_id: int, lang: str, text: str):
        c = self.conn()
        c.execute(
            "INSERT OR REPLACE INTO translations (msg_id, lang, text, ts) VALUES (?,?,?,?)",
            (int(msg_id), str(lang), text or "", int(time.time())),
        )
        c.commit()

    def get_translation(self, msg_id: int, lang: str) -> str:
        row = self.conn().execute(
            "SELECT text FROM translations WHERE msg_id=? AND lang=?", (int(msg_id), str(lang))
        ).fetchone()
        return (row["text"] or "") if row else ""

    def drop_translation(self, msg_id: int, lang: str = ""):
        c = self.conn()
        if lang:
            c.execute("DELETE FROM translations WHERE msg_id=? AND lang=?", (int(msg_id), str(lang)))
        else:
            c.execute("DELETE FROM translations WHERE msg_id=?", (int(msg_id),))
        c.commit()

    def set_flags(self, msg_id: int, **flags):
        if not flags:
            return
        sets = ", ".join(f"{k}=?" for k in flags)
        vals = list(flags.values())
        if "seen" in flags:
            # 本机主动标的已读先记 seen_local=1：服务器那边还没确认之前，
            # 同步别拿服务器的旧值把它盖回去；推送成功后再交还（mark_seen_local_done）
            sets += ", seen_local=?"
            vals.append(1 if flags["seen"] else 0)
        c = self.conn()
        c.execute(f"UPDATE messages SET {sets} WHERE id=?", vals + [msg_id])
        c.commit()

    def sync_flags(self, folder_id: int, items: dict) -> int:
        """把服务器上新取到的「已读 / 星标」写进本地。

        items: {uid: (seen, flagged)}。已读以服务器为准（网页读走了就变已读、
        网页标回未读也变未读）；只有本机刚点过已读、还没推上去的（seen_local=1）
        按住本地值，等推送确认后再交还。
        """
        if not items:
            return 0
        c = self.conn()
        n = 0
        for uid, (seen, flagged) in items.items():
            cur = c.execute(
                "UPDATE messages SET seen=CASE WHEN seen_local=1 THEN 1 ELSE ? END,"
                " flagged=? WHERE folder_id=? AND uid=?",
                (1 if seen else 0, 1 if flagged else 0, int(folder_id), int(uid)),
            )
            n += int(cur.rowcount or 0)
        c.commit()
        return n

    def mark_seen_local_done(self, msg_ids):
        """推送确认完成：这些邮件之后完全跟着服务器的已读状态走。"""
        ids = [int(m) for m in msg_ids]
        if not ids:
            return 0
        c = self.conn()
        marks = ", ".join("?" for _ in ids)
        cur = c.execute(f"UPDATE messages SET seen_local=0 WHERE id IN ({marks})", ids)
        c.commit()
        return int(cur.rowcount or 0)

    def mark_seen_local_done_uids(self, account_id: int, uids) -> int:
        """补做队列那一侧只知道 uid：按账号 + uid 交还控制权。"""
        uids = [int(u) for u in uids if u]
        if not uids:
            return 0
        marks = ", ".join("?" for _ in uids)
        c = self.conn()
        cur = c.execute(
            f"UPDATE messages SET seen_local=0 WHERE account_id=? AND uid IN ({marks})",
            [int(account_id)] + uids,
        )
        c.commit()
        return int(cur.rowcount or 0)

    def move_message(self, msg_id: int, folder_id: int):
        c = self.conn()
        c.execute("UPDATE messages SET folder_id=? WHERE id=?", (folder_id, msg_id))
        c.commit()

    def move_messages(self, msg_ids: list[int], folder_id: int):
        """批量挪文件夹：一条事务搞定，避免逐封 commit 把界面拖死。"""
        ids = [int(m) for m in msg_ids]
        if not ids:
            return
        c = self.conn()
        c.executemany("UPDATE messages SET folder_id=? WHERE id=?",
                      [(int(folder_id), m) for m in ids])
        c.commit()

    def delete_message(self, msg_id: int):
        c = self.conn()
        c.execute("DELETE FROM messages WHERE id=?", (msg_id,))
        c.commit()

    def delete_messages(self, msg_ids: list[int]):
        ids = [int(m) for m in msg_ids]
        if not ids:
            return
        c = self.conn()
        c.executemany("DELETE FROM messages WHERE id=?", [(m,) for m in ids])
        c.commit()

    def save_body(self, msg_id: int, text: str, html: str, snippet: str = "", attach_names: str | None = None):
        c = self.conn()
        if snippet and attach_names is not None:
            c.execute("UPDATE messages SET body_text=?, body_html=?, snippet=?, attach_names=? WHERE id=?",
                      (text, html, snippet, attach_names, msg_id))
        elif snippet:
            c.execute("UPDATE messages SET body_text=?, body_html=?, snippet=? WHERE id=?", (text, html, snippet, msg_id))
        elif attach_names is not None:
            c.execute("UPDATE messages SET body_text=?, body_html=?, attach_names=? WHERE id=?",
                      (text, html, attach_names, msg_id))
        else:
            c.execute("UPDATE messages SET body_text=?, body_html=? WHERE id=?", (text, html, msg_id))
        c.commit()

    # ------------------------------------------------------------ 查询
    _VIEW_SQL = {
        "inbox_all": "f.role='inbox' AND COALESCE(m.snooze_until,0)<=" + _NOW,
        "unread": "m.seen=0 AND COALESCE(f.role,'') NOT IN ('trash','junk','sent','drafts') AND COALESCE(m.snooze_until,0)<=" + _NOW,
        "flagged": "m.flagged=1 AND f.role<>'trash'",
        "attach": "f.role='inbox' AND m.has_attachment=1 AND COALESCE(m.snooze_until,0)<=" + _NOW,
        "snoozed": "COALESCE(m.snooze_until,0)>" + _NOW + " AND f.role<>'trash'",
        "todo": "COALESCE(m.todo,0)=1 AND COALESCE(m.todo_done,0)=0 AND f.role<>'trash'",
        "all": "f.role<>'trash'",
        "junk": "f.role='junk'",
        "trash": "f.role='trash'",
    }

    def query_messages(self, view: str | None = None, folder_id: int | None = None,
                       account_id: int | None = None, search: str = "",
                       limit: int = 400) -> list[dict]:
        where, args = [], []
        if folder_id is not None:
            frow = self.folder(folder_id)
            if frow is not None and is_label_view(frow["name"], frow["role"]):
                # 标签视图：改成「这个账户里符合该标签的邮件」，不是某个文件夹里的行
                where.append("m.account_id=?")
                args.append(int(frow["account_id"]))
                cond = self.label_view_cond(frow["role"])
                if cond:
                    where.append(cond)
            else:
                where.append("m.folder_id=?")
                args.append(folder_id)
        elif view:
            cond = self._view_cond(view)
            if cond:
                where.append(cond)
        if account_id:
            where.append("m.account_id=?")
            args.append(account_id)
        extra, extra_args = parse_query(search)
        if extra:
            where.append(extra)
            args += extra_args
        sql = (
            "SELECT m.*, f.role AS folder_role, f.display AS folder_display, "
            "a.email AS account_email, a.color AS account_color "
            "FROM messages m JOIN folders f ON m.folder_id=f.id JOIN accounts a ON m.account_id=a.id "
        )
        if where:
            sql += "WHERE " + " AND ".join(where) + " "
        sql += ("ORDER BY CASE WHEN COALESCE(m.todo,0)=1 AND COALESCE(m.todo_done,0)=0"
                " THEN 0 ELSE 1 END, m.date_ts DESC LIMIT ?")
        args.append(limit)
        return [dict(r) for r in self.conn().execute(sql, args).fetchall()]

    def count_messages(self, view: str) -> int:
        cond = self._view_cond(view)
        row = self.conn().execute(
            "SELECT COUNT(*) AS n FROM messages m JOIN folders f ON m.folder_id=f.id WHERE " + cond
        ).fetchone()
        return int(row["n"] or 0)

    def count_unread(self, view: str) -> int:
        """某个聚合视图里还有多少封未读（侧栏数字只显示未读，没未读就不显示）。"""
        cond = self._view_cond(view)
        row = self.conn().execute(
            "SELECT COUNT(*) AS n FROM messages m JOIN folders f ON m.folder_id=f.id "
            "WHERE " + cond + " AND m.seen=0"
        ).fetchone()
        return int(row["n"] or 0)

    def view_count_by_account(self, view: str, unread_only: bool = True) -> dict[int, int]:
        """某个聚合视图按账户拆开后的数量（侧栏展开每个账户时显示的数字）。"""
        cond = self._view_cond(view)
        extra = " AND m.seen=0" if unread_only else ""
        rows = self.conn().execute(
            "SELECT m.account_id AS aid, COUNT(*) AS n FROM messages m JOIN folders f ON m.folder_id=f.id "
            "WHERE " + cond + extra + " GROUP BY m.account_id"
        ).fetchall()
        return {int(r["aid"]): int(r["n"] or 0) for r in rows}

    def account_unread(self, account_id: int) -> int:
        """某个账户的未读数（侧栏账户行右上角的角标）。

        口径 = 该账户下「除已删除 / 已发送 / 草稿 / 垃圾邮件以外」所有文件夹里的未读之和，
        和 RS 版、托盘、窗口标题、状态栏用的是同一个数。垃圾邮件夹里的未读不算
        （那是服务器判定的垃圾，不是「等你去看的信」）。
        """
        row = self.conn().execute(
            "SELECT COUNT(*) AS n FROM messages m JOIN folders f ON m.folder_id=f.id "
            "WHERE m.account_id=? AND m.seen=0 "
            "AND COALESCE(f.role,'') NOT IN ('trash','junk','sent','drafts')",
            (int(account_id),),
        ).fetchone()
        return int(row["n"] or 0)

    def unread_total(self) -> int:
        """全部账户的未读总数，口径同 account_unread（不含已删除 / 已发送 / 草稿 / 垃圾邮件）。"""
        row = self.conn().execute(
            "SELECT COUNT(*) AS n FROM messages m JOIN folders f ON m.folder_id=f.id "
            "WHERE m.seen=0 AND COALESCE(f.role,'') NOT IN ('trash','junk','sent','drafts')"
        ).fetchone()
        return int(row["n"] or 0)

    # ------------------------------------------------------------ 标签
    def set_labels(self, msg_id: int, labels: str):
        c = self.conn()
        c.execute("UPDATE messages SET labels=? WHERE id=?", (labels or "", int(msg_id)))
        c.commit()

    def label_list(self, account_id: int | None = None) -> list[str]:
        """库里已经用过的标签，去重排序，给「添加标签」菜单用。

        传 account_id 就只列出这个账户下用过的标签（侧栏「标签」那一组要用），
        不传就是全库的。
        """
        found: dict[str, None] = {}
        if account_id is None:
            rows = self.conn().execute("SELECT labels FROM messages WHERE labels<>''").fetchall()
        else:
            rows = self.conn().execute(
                "SELECT labels FROM messages WHERE labels<>'' AND account_id=?",
                (int(account_id),),
            ).fetchall()
        for row in rows:
            for item in str(row["labels"] or "").split(","):
                item = item.strip()
                if item:
                    found[item] = None
        return sorted(found)

    # ------------------------------------------------------------ 联系人
    def add_contact(self, email: str, name: str = "") -> bool:
        """把发件人地址存进本机联系人表（同名地址只存一次）。"""
        email = (email or "").strip()
        if not email:
            return False
        c = self.conn()
        c.execute(
            "INSERT INTO contacts(email, name, ts) VALUES(?,?,?) "
            "ON CONFLICT(email) DO UPDATE SET name=excluded.name, ts=excluded.ts",
            (email, (name or "").strip(), int(time.time())),
        )
        c.commit()
        return True

    def has_contact(self, email: str) -> bool:
        row = self.conn().execute(
            "SELECT 1 FROM contacts WHERE email=?", ((email or "").strip(),)).fetchone()
        return row is not None

    def contact_list(self) -> list[dict]:
        return [dict(r) for r in self.conn().execute(
            "SELECT email, name FROM contacts ORDER BY ts DESC").fetchall()]

    def rename_label(self, old: str, new: str) -> int:
        """把所有邮件上的标签 old 换成 new，返回改了多少封。"""
        old, new = (old or "").strip(), (new or "").strip()
        if not old or not new:
            return 0
        c = self.conn()
        changed = 0
        rows = c.execute("SELECT id, labels FROM messages WHERE labels LIKE ?", (f"%{old}%",)).fetchall()
        for row in rows:
            items = [x.strip() for x in str(row["labels"] or "").split(",") if x.strip()]
            if old not in items:
                continue
            items = [new if x == old else x for x in items]
            # 改名后可能和已有标签重名，去重但保序
            seen: list[str] = []
            for x in items:
                if x not in seen:
                    seen.append(x)
            c.execute("UPDATE messages SET labels=? WHERE id=?", (",".join(seen), row["id"]))
            changed += 1
        c.commit()
        return changed

    def delete_label(self, name: str) -> int:
        """从所有邮件上摘掉这个标签，返回改了多少封。"""
        name = (name or "").strip()
        if not name:
            return 0
        c = self.conn()
        changed = 0
        rows = c.execute("SELECT id, labels FROM messages WHERE labels LIKE ?", (f"%{name}%",)).fetchall()
        for row in rows:
            items = [x.strip() for x in str(row["labels"] or "").split(",") if x.strip()]
            if name not in items:
                continue
            kept = [x for x in items if x != name]
            c.execute("UPDATE messages SET labels=? WHERE id=?", (",".join(kept), row["id"]))
            changed += 1
        c.commit()
        return changed

    # ------------------------------------------------------------ 稍后处理
    def set_snooze(self, msg_id: int, until_ts: int):
        c = self.conn()
        c.execute("UPDATE messages SET snooze_until=? WHERE id=?", (int(until_ts), int(msg_id)))
        c.commit()

    def due_snoozed(self, now_ts: int | None = None) -> list[int]:
        now = int(now_ts if now_ts is not None else time.time())
        rows = self.conn().execute(
            "SELECT id FROM messages WHERE snooze_until>0 AND snooze_until<=?", (now,)
        ).fetchall()
        return [int(r["id"]) for r in rows]

    def clear_snooze(self, ids) -> int:
        ids = [int(i) for i in (ids or [])]
        if not ids:
            return 0
        marks = ",".join("?" * len(ids))
        c = self.conn()
        c.execute(f"UPDATE messages SET snooze_until=0 WHERE id IN ({marks})", ids)
        c.commit()
        return len(ids)

    # ------------------------------------------------------------ 待办
    def set_todo(self, msg_id: int, due_ts: int = 0, done: int = 0):
        """标为待办：todo=1 就自动置顶；due_ts>0 是定时待办，到点提醒。"""
        c = self.conn()
        c.execute("UPDATE messages SET todo=1, todo_due=?, todo_done=? WHERE id=?",
                  (int(due_ts or 0), int(done or 0), int(msg_id)))
        c.commit()

    def clear_todo(self, ids) -> int:
        ids = [int(i) for i in (ids or [])]
        if not ids:
            return 0
        marks = ",".join("?" * len(ids))
        c = self.conn()
        c.execute(f"UPDATE messages SET todo=0, todo_due=0, todo_done=0 WHERE id IN ({marks})", ids)
        c.commit()
        return len(ids)

    def finish_todo(self, ids) -> int:
        """把待办标成已完成：从「待办」里退出去，邮件本身不动。"""
        ids = [int(i) for i in (ids or [])]
        if not ids:
            return 0
        marks = ",".join("?" * len(ids))
        c = self.conn()
        c.execute(f"UPDATE messages SET todo_done=1, todo_due=0 WHERE id IN ({marks})", ids)
        c.commit()
        return len(ids)

    def due_todos(self, now_ts: int | None = None) -> list[dict]:
        """到提醒时间的定时待办（提醒过后 todo_due 清零，不会反复弹）。"""
        now = int(now_ts if now_ts is not None else time.time())
        rows = self.conn().execute(
            "SELECT id, subject, from_addr, from_name FROM messages "
            "WHERE todo=1 AND COALESCE(todo_done,0)=0 AND todo_due>0 AND todo_due<=?"
            " ORDER BY todo_due", (now,)
        ).fetchall()
        return [dict(r) for r in rows]

    def clear_todo_due(self, ids) -> int:
        ids = [int(i) for i in (ids or [])]
        if not ids:
            return 0
        marks = ",".join("?" * len(ids))
        c = self.conn()
        c.execute(f"UPDATE messages SET todo_due=0 WHERE id IN ({marks})", ids)
        c.commit()
        return len(ids)

    def todo_of(self, msg_id: int) -> dict:
        row = self.conn().execute(
            "SELECT COALESCE(todo,0) AS todo, COALESCE(todo_due,0) AS todo_due,"
            " COALESCE(todo_done,0) AS todo_done FROM messages WHERE id=?", (int(msg_id),)
        ).fetchone()
        return dict(row) if row else {}

    # ------------------------------------------------------------ 备注 / 待办附件 / 最近查看
    def set_note(self, msg_id: int, text: str) -> str:
        """邮件备注：只存本地库，不写回服务器，也不改邮件本身。"""
        value = (text or "").strip()
        c = self.conn()
        c.execute("UPDATE messages SET note=? WHERE id=?", (value, int(msg_id)))
        c.commit()
        return value

    def note_of(self, msg_id: int) -> str:
        row = self.conn().execute(
            "SELECT COALESCE(note,'') AS note FROM messages WHERE id=?", (int(msg_id),)
        ).fetchone()
        return str(row["note"] or "") if row else ""

    def set_todo_files(self, msg_id: int, paths) -> list[str]:
        """待办附件：本机文件的绝对路径，用 | 拼成一列存着。"""
        items = [str(p).strip() for p in (paths or []) if str(p).strip()]
        c = self.conn()
        c.execute("UPDATE messages SET todo_files=? WHERE id=?", ("|".join(items), int(msg_id)))
        c.commit()
        return items

    def todo_files_of(self, msg_id: int) -> list[str]:
        row = self.conn().execute(
            "SELECT COALESCE(todo_files,'') AS files FROM messages WHERE id=?", (int(msg_id),)
        ).fetchone()
        text = str(row["files"] or "") if row else ""
        return [x for x in text.split("|") if x.strip()]

    # ------------------------------------------------------------ 云附件（自己的 WebDAV）
    def add_cloud_file(self, message_id: int, name: str, size: int, remote: str,
                       url: str, account_id: int = 0) -> dict:
        """记一条"这个附件已经传到我的 WebDAV 了"。"""
        c = self.conn()
        cur = c.execute(
            "INSERT INTO cloud_files (message_id, account_id, name, size, remote, url, created_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (int(message_id), int(account_id), str(name or ""), int(size or 0),
             str(remote or ""), str(url or ""), int(time.time())),
        )
        c.commit()
        return dict(self.conn().execute(
            "SELECT * FROM cloud_files WHERE id=?", (int(cur.lastrowid),)).fetchone())

    def cloud_files(self, message_id: int | None = None, limit: int = 300) -> list[dict]:
        sql = ("SELECT c.*, COALESCE(m.subject,'') AS subject, COALESCE(m.from_addr,'') AS from_addr,"
               " COALESCE(m.date_ts,0) AS date_ts"
               " FROM cloud_files c LEFT JOIN messages m ON m.id=c.message_id")
        params: tuple = ()
        if message_id:
            sql += " WHERE c.message_id=?"
            params = (int(message_id),)
        sql += " ORDER BY c.created_at DESC LIMIT ?"
        params = params + (int(limit),)
        return [dict(r) for r in self.conn().execute(sql, params).fetchall()]

    def cloud_file(self, cid: int) -> dict:
        row = self.conn().execute("SELECT * FROM cloud_files WHERE id=?", (int(cid),)).fetchone()
        return dict(row) if row else {}

    def delete_cloud_file(self, cid: int) -> bool:
        c = self.conn()
        cur = c.execute("DELETE FROM cloud_files WHERE id=?", (int(cid),))
        c.commit()
        return cur.rowcount > 0

    def cloud_usage(self) -> tuple[int, int]:
        """云端已记的附件：个数、总字节。"""
        row = self.conn().execute(
            "SELECT COUNT(1) AS n, COALESCE(SUM(size),0) AS b FROM cloud_files").fetchone()
        return (int(row["n"] or 0), int(row["b"] or 0)) if row else (0, 0)

    def touch_viewed(self, msg_id: int):
        """记一下这封是什么时候看的，给「最近查看的邮件」用。"""
        c = self.conn()
        c.execute("UPDATE messages SET viewed_at=? WHERE id=?", (int(time.time()), int(msg_id)))
        c.commit()

    def recent_viewed(self, limit: int = 60) -> list[dict]:
        rows = self.conn().execute(
            "SELECT m.id, m.subject, m.from_name, m.from_addr, m.date_ts,"
            " COALESCE(m.viewed_at,0) AS viewed_at, COALESCE(m.note,'') AS note,"
            " m.folder_id, m.has_attachment,"
            " a.email AS account_email, a.color AS account_color"
            " FROM messages m JOIN folders f ON m.folder_id=f.id JOIN accounts a ON m.account_id=a.id"
            " WHERE COALESCE(m.viewed_at,0)>0 AND f.role<>'trash'"
            " ORDER BY m.viewed_at DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
        return [dict(r) for r in rows]

    def clear_viewed(self) -> int:
        c = self.conn()
        n = c.execute("SELECT COUNT(*) AS n FROM messages WHERE COALESCE(viewed_at,0)>0").fetchone()["n"]
        c.execute("UPDATE messages SET viewed_at=0")
        c.commit()
        return int(n or 0)

    def attachment_messages(self, limit: int = 300) -> list[dict]:
        rows = self.conn().execute(
            "SELECT m.id, m.subject, m.from_name, m.from_addr, m.date_ts, m.attach_names,"
            " m.size, m.folder_id, a.email AS account_email, a.color AS account_color"
            " FROM messages m JOIN folders f ON m.folder_id=f.id JOIN accounts a ON m.account_id=a.id"
            " WHERE m.has_attachment=1 AND f.role<>'trash' ORDER BY m.date_ts DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------ 规则
    def rules(self, source: str | None = None) -> list[dict]:
        rows = self.conn().execute("SELECT * FROM rules ORDER BY priority, id").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            if source is not None and (d.get("source") or "") != source:
                continue
            d["conditions"] = json.loads(d.get("conditions") or "[]")
            d["actions"] = json.loads(d.get("actions") or "[]")
            out.append(d)
        return out

    def save_rule(self, rule: dict) -> int:
        c = self.conn()
        cond = json.dumps(rule.get("conditions") or [], ensure_ascii=False)
        acts = json.dumps(rule.get("actions") or [], ensure_ascii=False)
        src = rule.get("source") or ""
        rid = rule.get("id")
        if rid:
            c.execute(
                "UPDATE rules SET name=?, enabled=?, priority=?, match_all=?, account_id=?, conditions=?, actions=?, source=? WHERE id=?",
                (rule.get("name"), int(rule.get("enabled", 1)), int(rule.get("priority", 100)),
                 int(rule.get("match_all", 1)), rule.get("account_id"), cond, acts, src, rid),
            )
        else:
            cur = c.execute(
                "INSERT INTO rules (name, enabled, priority, match_all, account_id, conditions, actions, source, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (rule.get("name"), int(rule.get("enabled", 1)), int(rule.get("priority", 100)),
                 int(rule.get("match_all", 1)), rule.get("account_id"), cond, acts, src,
                 time.strftime("%Y-%m-%d %H:%M:%S")),
            )
            rid = cur.lastrowid
        c.commit()
        return int(rid)

    def delete_rule(self, rule_id: int):
        c = self.conn()
        c.execute("DELETE FROM rules WHERE id=?", (rule_id,))
        c.commit()

    # ------------------------------------------------------------ 设置
    def get_setting(self, key: str, default: str = "") -> str:
        row = self.conn().execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def set_setting(self, key: str, value: str):
        c = self.conn()
        c.execute(
            "INSERT INTO settings (key, value) VALUES (?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )
        c.commit()


def group_senders(rows: list[dict]) -> list[dict]:
    """按发件人聚合（同一人不同主题也算一起），保留最新一封作代表。"""
    seen: dict[str, dict] = {}
    order: list[str] = []
    for r in rows:
        addr = (r.get("from_addr") or "").strip().lower()
        key = addr or (r.get("from_name") or "").strip() or f"id:{r['id']}"
        if key in seen:
            group = seen[key]
            group["count"] += 1
            if not r.get("seen"):
                group["unseen"] += 1
            group["ids"].append(r["id"])
            if not group.get("seen"):
                group["snippet"] = r.get("snippet") or group.get("snippet") or ""
        else:
            item = dict(r)
            item["count"] = 1
            item["unseen"] = 0 if r.get("seen") else 1
            item["ids"] = [r["id"]]
            seen[key] = item
            order.append(key)
    return [seen[k] for k in order]


def group_conversations(rows: list[dict]) -> list[dict]:
    """按 thread_key 聚合会话，保留最新一封作为代表，附带数量。"""
    seen: dict[str, dict] = {}
    order: list[str] = []
    for r in rows:
        key = r.get("thread_key") or f"id:{r['id']}"
        if key in seen:
            seen[key]["count"] += 1
            if not r.get("seen"):
                seen[key]["unseen"] += 1
            seen[key]["ids"].append(r["id"])
        else:
            item = dict(r)
            item["count"] = 1
            item["unseen"] = 0 if r.get("seen") else 1
            item["ids"] = [r["id"]]
            seen[key] = item
            order.append(key)
    return [seen[k] for k in order]
