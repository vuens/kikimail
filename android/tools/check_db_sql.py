"""用真实 SQLite 校验 Db.java 里的建表语句和查询语句（桌面 Python 即可跑）。

思路：从 Db.java 里抽出所有 execSQL / rawQuery 的字符串字面量，拼成完整 SQL，
建库执行一遍；再把 query() 动态拼接出来的五种视图 SQL 也跑一遍，确认列名都对得上。
"""
import os
import re
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DB_JAVA = os.path.join(HERE, "..", "app", "src", "com", "kikimail", "app", "Db.java")

LITERAL = re.compile(r'"((?:[^"\\]|\\.)*)"')


def java_string(expr):
    parts = LITERAL.findall(expr)
    return "".join(p.encode().decode("unicode_escape") if "\\" in p else p for p in parts)


def extract_calls(src, name):
    """粗略提取 name(...) 里的第一个参数表达式（到匹配的右括号为止）。"""
    out = []
    for m in re.finditer(r"\b" + name + r"\(", src):
        i = m.end()
        depth = 1
        start = i
        while i < len(src) and depth:
            c = src[i]
            if c == '"':
                i += 1
                while i < len(src) and src[i] != '"':
                    i += 2 if src[i] == "\\" else 1
            elif c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
            i += 1
        out.append(src[start:i - 1])
    return out


def main():
    src = open(DB_JAVA, encoding="utf-8").read()
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row

    ddl = [java_string(e) for e in extract_calls(src, "execSQL")]
    print("建表语句 %d 条" % len(ddl))
    for sql in ddl:
        con.execute(sql)

    # 插入样例数据，为后面跑查询做准备
    con.execute("INSERT INTO accounts (email, display_name, imap_host, imap_port, smtp_host, smtp_port,"
                " starttls, username, secret, color, signature, sync_days, created_at)"
                " VALUES ('a@b.com','A','imap.a','993','smtp.a',465,0,'a@b.com','x','#2f6fed','',30,'0')")
    for name, role in [("INBOX", "inbox"), ("Sent", "sent"), ("Drafts", "drafts"),
                       ("Trash", "trash"), ("Junk", "junk")]:
        con.execute("INSERT INTO folders (account_id, name, display, role) VALUES (1,?,?,?)",
                    (name, name, role))
    con.execute("INSERT INTO messages (account_id, folder_id, uid, message_id, subject, from_name,"
                " from_addr, to_addrs, cc_addrs, date_ts, size, seen, flagged, has_attachment,"
                " attach_names, snippet, body_text, body_html, thread_key, labels)"
                " VALUES (1,1,101,'<m1>','主题','张三','z@b.com','a@b.com','',1000,2048,0,1,0,'','摘要','正文','','t','')")
    con.execute("INSERT INTO rules (name, enabled, priority, match_all, account_id, conditions, actions)"
                " VALUES ('r1',1,10,1,NULL,'[]','[]')")

    # 1) 所有 rawQuery 里的固定 SQL（把 ? 换成 NULL 即可验证语法与列名）
    checked = 0
    for expr in extract_calls(src, "rawQuery"):
        sql = java_string(expr)
        if not sql.strip():
            continue
        sql = re.sub(r"\? ?\+ ?\w+", "NULL", sql)   # 'WHERE role=? AND account_id=' + id
        try:
            con.execute(sql.replace("?", "NULL")).fetchall()
            checked += 1
        except sqlite3.Error as e:
            print("SQL 错误：", e)
            print("   ", sql)
            return 1

    # 2) Db.query() 动态拼接的五种视图
    base = ("SELECT m.*, a.email AS account_email, a.color AS account_color FROM messages m "
            "JOIN folders f ON m.folder_id=f.id JOIN accounts a ON m.account_id=a.id WHERE ")
    views = {
        "inbox": "f.role='inbox'",
        "unread": "f.role='inbox' AND m.seen=0",
        "flagged": "m.flagged=1",
        "attach": "f.role='inbox' AND m.has_attachment=1",
        "all": "f.role<>'trash'",
    }
    for key, where in views.items():
        sql = base + where
        try:
            rows = con.execute(sql + " ORDER BY m.date_ts DESC LIMIT 300").fetchall()
        except sqlite3.Error as e:
            print("视图 %s 出错：%s" % (key, e))
            return 1
        print("视图 %-8s 命中 %d 行" % (key, len(rows)))
        checked += 1

    # 3) 搜索分支
    like = "%主题%"
    sql = base + "f.role='inbox' AND (m.subject LIKE ? OR m.from_name LIKE ? OR m.from_addr LIKE ? OR m.snippet LIKE ?)"
    rows = con.execute(sql + " ORDER BY m.date_ts DESC LIMIT 300", (like,) * 4).fetchall()
    print("搜索命中 %d 行" % len(rows))
    checked += 1

    # 4) 未读数统计
    n = con.execute("SELECT COUNT(*) FROM messages m JOIN folders f ON m.folder_id=f.id"
                    " WHERE f.role='inbox' AND m.seen=0").fetchone()[0]
    print("未读数 %d" % n)

    print("SQL-CHECK-OK  共执行 %d 条语句" % checked)
    return 0


if __name__ == "__main__":
    sys.exit(main())
