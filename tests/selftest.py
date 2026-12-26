"""无界面自检：直接跑 python -m tests.selftest"""

from __future__ import annotations

import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kikimail import mailparse, rules, secret  # noqa: E402
from kikimail.config import guess_provider  # noqa: E402
from kikimail.db import Store, group_conversations, thread_key_of  # noqa: E402
from kikimail.netmail import build_message, detect_role, imap_utf7_decode, imap_utf7_encode  # noqa: E402

PASS = 0
FAIL = 0
FAILS: list[str] = []


def check(name: str, cond: bool, extra: str = ""):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        FAILS.append(f"{name} {extra}")
        print(f"  ✗ {name} {extra}")


SAMPLE = """From: =?utf-8?B?546L5bel?= <wang.gong@example.com>
To: demo@example.com
Cc: a@b.com, =?utf-8?B?5p2O6Z2Z?= <li@b.com>
Subject: =?utf-8?B?5Ymy5o6l56qX5Y+j56Gu6K6k?=
Date: Wed, 24 Dec 2026 10:30:00 +0800
Message-ID: <abc123@example.com>
Content-Type: multipart/mixed; boundary="BOUND"

--BOUND
Content-Type: multipart/alternative; boundary="ALT"

--ALT
Content-Type: text/plain; charset=utf-8
Content-Transfer-Encoding: base64

5L2g5aW977yM5Ymy5o6l56qX5Y+j5Zyo5ZGo5LiJIDAwOjAw44CC

--ALT
Content-Type: text/html; charset=utf-8
Content-Transfer-Encoding: base64

PGI+5L2g5aW977yMPC9iPjxwPuWJsuWllueql+WPo+WcqOWRqOS4iSAwMDowMDwvcD4=

--ALT--
--BOUND
Content-Type: application/zip; name="script.zip"
Content-Disposition: attachment; filename="script.zip"
Content-Transfer-Encoding: base64

UEsDBAoAAAAAAA==

--BOUND--
"""


def test_parse():
    parsed = mailparse.parse_mail(SAMPLE.encode("utf-8"))
    check("解析主题", parsed["subject"] == "割接窗口确认", parsed["subject"])
    check("解析发件人", parsed["from_addr"] == "wang.gong@example.com", parsed["from_addr"])
    check("解析发件人姓名", parsed["from_name"] == "王工", parsed["from_name"])
    check("解析抄送", "li@b.com" in parsed["cc_addrs"], parsed["cc_addrs"])
    check("解析时间", parsed["date_ts"] > 1700000000, str(parsed["date_ts"]))
    check("正文含中文", "你好" in parsed["body_text"], parsed["body_text"][:40])
    check("HTML 正文", "<b>" in parsed["body_html"])
    check("识别附件", parsed["has_attachment"] == 1)
    check("附件名", parsed["attachments"][0]["filename"] == "script.zip",
          str(parsed["attachments"]))
    check("snippet 非空", bool(parsed["snippet"]))

    with_att = mailparse.parse_mail(SAMPLE.encode("utf-8"), keep_attachments=True)
    check("附件载荷可取", with_att["attachments"][0]["_payload"].startswith(b"PK"))

    header_only = mailparse.parse_header_block(SAMPLE.encode("utf-8"))
    check("仅头部解析", header_only["subject"] == "割接窗口确认")


def test_thread_key():
    check("Re 前缀剥离", thread_key_of("Re: 你好") == "你好")
    check("多层前缀", thread_key_of("回复：Re: Fwd: 项目进度") == "项目进度")
    check("空主题回退", thread_key_of("", "<id@x>") == "<id@x>")


def test_rules():
    msg = {
        "id": 1, "account_id": 2, "account_email": "a@b.com",
        "from_name": "GitHub", "from_addr": "noreply@github.com",
        "subject": "Run failed", "snippet": "build error", "size": 3 * 1024 * 1024,
        "has_attachment": 1, "seen": 0, "flagged": 0, "labels": "",
    }
    rule = {"enabled": 1, "account_id": None, "match_all": 1,
            "conditions": [{"field": "from", "op": "contains", "value": "github"}]}
    check("发件人包含", rules.match_rule(rule, msg))
    rule2 = {"enabled": 1, "account_id": None, "match_all": 1,
             "conditions": [{"field": "subject", "op": "regex", "value": "^Run "}]}
    check("正则匹配", rules.match_rule(rule2, msg))
    rule3 = {"enabled": 1, "account_id": None, "match_all": 1,
             "conditions": [{"field": "size", "op": "gt", "value": "2048"}]}
    check("大小比较", rules.match_rule(rule3, msg))
    rule4 = {"enabled": 1, "account_id": None, "match_all": 0,
             "conditions": [{"field": "subject", "op": "contains", "value": "zznone"},
                            {"field": "has_attachment", "op": "equals", "value": "1"}]}
    check("任一条件", rules.match_rule(rule4, msg))
    rule5 = {"enabled": 0, "account_id": None, "match_all": 1,
             "conditions": [{"field": "from", "op": "contains", "value": "github"}]}
    check("禁用规则不匹配", not rules.match_rule(rule5, msg))
    rule6 = {"enabled": 1, "account_id": 99, "match_all": 1,
             "conditions": [{"field": "from", "op": "contains", "value": "github"}]}
    check("账户隔离", not rules.match_rule(rule6, msg))
    check("规则描述", "发件人 包含" in rules.describe_rule({"conditions": rule["conditions"],
                                                    "actions": [{"type": "star"}],
                                                    "match_all": 1}))


def test_utf7():
    for name in ["INBOX", "已发送", "Sent Items", "垃圾邮件", "项目/奥维地图"]:
        enc = imap_utf7_encode(name)
        dec = imap_utf7_decode(enc)
        check(f"IMAP UTF-7 往返 {name}", dec == name, f"{enc} -> {dec}")
    check("角色识别 收件箱", detect_role("INBOX") == "inbox")
    check("角色识别 已发送", detect_role("已发送") == "sent")
    check("角色识别 已删除", detect_role("已删除") == "trash")
    check("角色识别 垃圾", detect_role("&V4NXPpCuTvY-") == "custom")


def test_secret():
    token = secret.encrypt("my-app-password")
    check("加密非明文", "my-app-password" not in token)
    check("解密还原", secret.decrypt(token) == "my-app-password")
    check("空值安全", secret.encrypt("") == "" and secret.decrypt("") == "")


def test_store():
    tmp = tempfile.mkdtemp(prefix="kikimail-test-")
    store = Store(os.path.join(tmp, "t.db"))
    acc_id = store.save_account({
        "email": "t@live.com", "display_name": "测试", "imap_host": "imap.x", "imap_port": 993,
        "smtp_host": "smtp.x", "smtp_port": 465, "username": "t@live.com",
        "secret": secret.encrypt("pw"), "color": "#123456",
    })
    check("建账户", acc_id > 0)
    inbox = store.ensure_folder(acc_id, "INBOX", "收件箱", "inbox")
    sent = store.ensure_folder(acc_id, "Sent", "已发送", "sent")
    check("建文件夹", inbox != sent)

    for i, subj in enumerate(["Re: 项目进度", "项目进度", "报价单"]):
        store.upsert_message({
            "account_id": acc_id, "folder_id": inbox, "uid": 100 + i,
            "message_id": f"<m{i}@x>", "subject": subj, "from_name": f"发件人{i}",
            "from_addr": f"s{i}@x.com", "to_addrs": "t@live.com",
            "date_ts": 1700000000 + i, "size": 1000 + i, "seen": 0 if i == 0 else 1,
            "flagged": 0, "has_attachment": 1 if i == 2 else 0,
            "snippet": f"摘要{i}", "body_text": "正文", "body_html": "",
            "thread_key": thread_key_of(subj), "labels": "",
        })
    rows = store.query_messages(view="inbox_all")
    check("查询收件箱", len(rows) == 3, str(len(rows)))
    conv = group_conversations(rows)
    check("会话聚合数量", len(conv) == 2, str(len(conv)))
    check("会话计数", max(c["count"] for c in conv) == 2)
    check("未读统计", store.unread_total() == 1, str(store.unread_total()))
    store.refresh_counts()
    check("文件夹未读", store.folder_stats()[inbox][0] == 1)

    unread_row = next(r for r in rows if not r["seen"])
    store.set_flags(unread_row["id"], seen=1, flagged=1)
    check("标记已读", store.unread_total() == 0)
    check("星标视图", len(store.query_messages(view="flagged")) == 1)
    check("附件视图", len(store.query_messages(view="attach")) == 1)

    store.move_message(rows[0]["id"], sent)
    check("移动邮件", len(store.query_messages(view="inbox_all")) == 2)

    store.save_body(rows[0]["id"], "新正文", "<b>x</b>", "摘要", "a.zip|b.pdf")
    fresh = store.message(rows[0]["id"])
    check("保存正文", fresh["body_text"] == "新正文")
    check("保存附件名", fresh["attach_names"] == "a.zip|b.pdf")

    rid = store.save_rule({"name": "测试规则", "conditions": [{"field": "subject", "op": "contains", "value": "x"}],
                           "actions": [{"type": "star"}]})
    check("保存规则", rid > 0 and len(store.rules()) == 1)
    store.delete_rule(rid)
    check("删除规则", len(store.rules()) == 0)

    store.set_setting("theme", "dark")
    check("设置读写", store.get_setting("theme") == "dark")

    store.delete_account(acc_id)
    check("删账户清数据", store.accounts() == [] and store.query_messages(view="all") == [])


def test_build_message():
    msg = build_message("a@live.com", "演示用户", ["b@gmail.com"], [], "测试主题", "纯文本",
                        "<p>HTML</p>", [("a.txt", b"hello", "text/plain")],
                        reply_to="<x@y>")
    raw = msg.as_bytes()
    check("构造邮件含收件人", b"b@gmail.com" in raw)
    check("构造邮件含附件", b"a.txt" in raw)
    parsed = mailparse.parse_mail(raw, keep_attachments=True)
    check("自解析主题", parsed["subject"] == "测试主题", parsed["subject"])
    check("自解析附件", parsed["attachments"][0]["filename"] == "a.txt")


def test_provider():
    p = guess_provider("x@live.com")
    check("live.com 预设", p["imap_host"] == "outlook.office365.com", p["imap_host"])
    g = guess_provider("y@gmail.com")
    check("gmail 预设", g["smtp_port"] == 465)
    c = guess_provider("z@some-corp.cn")
    check("自定义域名", c["imap_host"] == "imap.some-corp.cn", c["imap_host"])


def test_theme():
    from kikimail.ui import theme

    check("主题三态齐全", [k for k, _ in theme.MODES] == ["light", "dark", "auto"])
    check("主题中文名", theme.mode_label("dark") == "暗黑", theme.mode_label("dark"))
    check("主题默认跟随系统", theme.DEFAULT_MODE == "auto")
    check("非法值回落 auto", theme.normalize("blue") == "auto", theme.normalize("blue"))
    check("空值回落 auto", theme.normalize(None) == "auto")
    check("light 解析", theme.resolve("light")["name"] == "light")
    check("dark 解析", theme.resolve("dark")["name"] == "dark")
    check("auto 跟随系统", theme.resolve("auto")["name"] == theme.system_mode(),
          f"{theme.resolve('auto')['name']} vs {theme.system_mode()}")
    check("系统模式取值合法", theme.system_mode() in ("light", "dark"))
    light_keys = set(theme.LIGHT)
    dark_keys = set(theme.DARK)
    check("两套配色字段一致", light_keys == dark_keys, str(light_keys ^ dark_keys))
    check("配色都有样式表", "QLineEdit" in theme.stylesheet(theme.LIGHT)
          and "QLineEdit" in theme.stylesheet(theme.DARK))


def test_autostart():
    from kikimail import autostart

    cmd = autostart.command_line()
    check("自启命令行含 --minimized", "--minimized" in cmd, cmd)
    check("自启命令行含 --sync", "--sync" in cmd, cmd)
    check("自启命令行带引号", cmd.startswith('"'), cmd)
    check("自启任务名固定", autostart.TASK_NAME == "KikiMail-Autostart", autostart.TASK_NAME)
    check("自启状态查询返回布尔", isinstance(autostart.enabled(), bool))
    check("可执行文件存在", os.path.exists(autostart.executable()), autostart.executable())


def test_query_syntax():
    from kikimail.db import parse_query

    sql, args = parse_query("from:张工")
    check("from 语法", "m.from_addr LIKE ?" in sql and args == ["%张工%", "%张工%"], sql)
    sql, args = parse_query('subject:"环网 割接"')
    check("subject 带引号", "m.subject LIKE ?" in sql and args == ["%环网 割接%"], f"{sql} {args}")
    sql, _ = parse_query("has:attachment")
    check("has:attachment", "m.has_attachment=1" in sql, sql)
    sql, _ = parse_query("is:unread")
    check("is:unread", "m.seen=0" in sql, sql)
    sql, _ = parse_query("is:starred")
    check("is:starred", "m.flagged=1" in sql, sql)
    sql, _ = parse_query("is:snoozed")
    check("is:snoozed", "snooze_until" in sql, sql)
    sql, args = parse_query("环网 from:王工")
    check("裸词 + 语法混合", "m.subject LIKE ?" in sql and len(args) == 6, f"{sql} {args}")
    check("空搜索", parse_query("  ") == ("", []))
    check("未知语法当裸词", "m.subject LIKE ?" in parse_query("foo:bar")[0])


def test_snooze_and_attach():
    from kikimail.ui.dialogs import parse_attach_names

    check("附件名按 | 拆", parse_attach_names("a.pdf|b.docx") == ["a.pdf", "b.docx"])
    check("附件名空值", parse_attach_names("") == [])
    check("附件名兼容逗号", parse_attach_names("a.pdf, b.docx") == ["a.pdf", "b.docx"])

    store = Store(os.path.join(tempfile.mkdtemp(prefix="kk-snooze-"), "m.db"))
    acc = store.save_account({"email": "a@x.com", "imap_host": "i", "smtp_host": "s"})
    inbox = store.ensure_folder(acc, "INBOX", "收件箱", "inbox")
    mid, _ = store.upsert_message({
        "account_id": acc, "folder_id": inbox, "uid": 1, "subject": "稍后测试",
        "from_addr": "b@x.com", "date_ts": int(time.time()), "seen": 0,
    })
    check("新邮件默认不稍后", store.query_messages("inbox_all") != [])
    store.set_snooze(mid, int(time.time()) + 3600)
    check("稍后后离开收件箱", store.query_messages("inbox_all") == [])
    check("稍后视图能看到", len(store.query_messages("snoozed")) == 1)
    check("未到点不弹回", store.due_snoozed() == [])
    store.set_snooze(mid, int(time.time()) - 5)
    check("到点能查到", store.due_snoozed() == [mid])
    store.clear_snooze([mid])
    check("取消稍后回收件箱", len(store.query_messages("inbox_all")) == 1)
    store.close()


def main() -> int:
    for fn in (test_parse, test_thread_key, test_rules, test_utf7, test_secret,
               test_store, test_build_message, test_provider, test_theme,
               test_autostart, test_query_syntax, test_snooze_and_attach):
        print(f"▶ {fn.__name__}")
        fn()
    print()
    print(f"通过 {PASS} 项，失败 {FAIL} 项")
    if FAIL:
        print("失败项：")
        for item in FAILS:
            print(" -", item)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
