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
"""

_HEADER_PREFIX = re.compile(
    r"^\s*(?:(?:re|fw|fwd|aw|sv|回复|答复|转发|转)\s*[:：]\s*)+", re.IGNORECASE
)

_NOW = "CAST(strftime('%s','now') AS INTEGER)"
_QUERY_TOKEN = re.compile(r'(from|to|subject|snippet|label|has|is):("[^"]*"|\S+)', re.IGNORECASE)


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
        ):
            if name not in cols:
                c.execute(ddl)
        acc_cols = {r[1] for r in c.execute("PRAGMA table_info(accounts)").fetchall()}
        for name, ddl in (
            ("oauth", "ALTER TABLE accounts ADD COLUMN oauth TEXT DEFAULT ''"),
            ("oauth_secret", "ALTER TABLE accounts ADD COLUMN oauth_secret TEXT DEFAULT ''"),
        ):
            if name not in acc_cols:
                c.execute(ddl)
        rule_cols = {r[1] for r in c.execute("PRAGMA table_info(rules)").fetchall()}
        if "source" not in rule_cols:
            c.execute("ALTER TABLE rules ADD COLUMN source TEXT DEFAULT ''")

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
        c.commit()
        return int(acc_id)

    def accounts(self) -> list[sqlite3.Row]:
        return list(self.conn().execute("SELECT * FROM accounts ORDER BY id").fetchall())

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
        c.commit()

    def folder_stats(self) -> dict[int, tuple[int, int]]:
        rows = self.conn().execute(
            "SELECT folder_id, SUM(seen=0) AS u, COUNT(*) AS t FROM messages GROUP BY folder_id"
        ).fetchall()
        return {r["folder_id"]: (int(r["u"] or 0), int(r["t"] or 0)) for r in rows}

    # ------------------------------------------------------------ 邮件
    def existing_uids(self, folder_id: int) -> set[int]:
        rows = self.conn().execute(
            "SELECT uid FROM messages WHERE folder_id=?", (folder_id,)
        ).fetchall()
        return {int(r["uid"]) for r in rows}

    def upsert_message(self, m: dict) -> tuple[int, bool]:
        """返回 (message_id, is_new)。同账号同文件夹同 uid 视为同一封。"""
        c = self.conn()
        uid = int(m.get("uid") or 0)
        if uid == 0:
            uid = -int(time.time() * 1000)
            m["uid"] = uid
        row = c.execute(
            "SELECT id FROM messages WHERE account_id=? AND folder_id=? AND uid=?",
            (m["account_id"], m["folder_id"], uid),
        ).fetchone()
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
                     if k not in ("account_id", "folder_id", "uid") and data[k] is not None]
            sets = ", ".join(f"{k}=?" for k, _ in pairs)
            c.execute(f"UPDATE messages SET {sets} WHERE id=?", [v for _, v in pairs] + [row["id"]])
            c.commit()
            return int(row["id"]), False
        marks = ", ".join("?" for _ in cols)
        cur = c.execute(f"INSERT INTO messages ({', '.join(cols)}) VALUES ({marks})", [data[k] for k in cols])
        c.commit()
        return int(cur.lastrowid), True

    def message(self, msg_id: int):
        return self.conn().execute("SELECT * FROM messages WHERE id=?", (msg_id,)).fetchone()

    def set_flags(self, msg_id: int, **flags):
        if not flags:
            return
        sets = ", ".join(f"{k}=?" for k in flags)
        c = self.conn()
        c.execute(f"UPDATE messages SET {sets} WHERE id=?", list(flags.values()) + [msg_id])
        c.commit()

    def move_message(self, msg_id: int, folder_id: int):
        c = self.conn()
        c.execute("UPDATE messages SET folder_id=? WHERE id=?", (folder_id, msg_id))
        c.commit()

    def delete_message(self, msg_id: int):
        c = self.conn()
        c.execute("DELETE FROM messages WHERE id=?", (msg_id,))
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
        "unread": "f.role='inbox' AND m.seen=0 AND COALESCE(m.snooze_until,0)<=" + _NOW,
        "flagged": "m.flagged=1 AND f.role<>'trash'",
        "attach": "f.role='inbox' AND m.has_attachment=1 AND COALESCE(m.snooze_until,0)<=" + _NOW,
        "snoozed": "COALESCE(m.snooze_until,0)>" + _NOW + " AND f.role<>'trash'",
        "all": "f.role<>'trash'",
        "junk": "f.role='junk'",
        "trash": "f.role='trash'",
    }

    def query_messages(self, view: str | None = None, folder_id: int | None = None,
                       account_id: int | None = None, search: str = "",
                       limit: int = 400) -> list[dict]:
        where, args = [], []
        if folder_id is not None:
            where.append("m.folder_id=?")
            args.append(folder_id)
        elif view:
            cond = self._VIEW_SQL.get(view)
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
        sql += "ORDER BY m.date_ts DESC LIMIT ?"
        args.append(limit)
        return [dict(r) for r in self.conn().execute(sql, args).fetchall()]

    def count_messages(self, view: str) -> int:
        cond = self._VIEW_SQL.get(view, "1=1")
        row = self.conn().execute(
            "SELECT COUNT(*) AS n FROM messages m JOIN folders f ON m.folder_id=f.id WHERE " + cond
        ).fetchone()
        return int(row["n"] or 0)

    def unread_total(self) -> int:
        row = self.conn().execute(
            "SELECT COUNT(*) AS n FROM messages m JOIN folders f ON m.folder_id=f.id "
            "WHERE f.role='inbox' AND m.seen=0"
        ).fetchone()
        return int(row["n"] or 0)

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
