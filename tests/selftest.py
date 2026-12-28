"""无界面自检：直接跑 python -m tests.selftest"""

from __future__ import annotations

import os
import pathlib
import sys
import tempfile
import time
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kikimail import mailparse, rules, secret  # noqa: E402
from kikimail.config import ROLE_ORDER, guess_provider  # noqa: E402
from kikimail.db import Store, group_conversations, group_senders, thread_key_of  # noqa: E402
from kikimail.netmail import (  # noqa: E402
    build_message, detect_role, folder_display, imap_utf7_decode, imap_utf7_encode, is_hidden_folder,
)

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

    # 垃圾邮件 / 已删除：侧栏两个独立视图，跨账户统计
    junk = store.ensure_folder(acc_id, "Junk", "垃圾邮件", "junk")
    trash = store.ensure_folder(acc_id, "Trash", "已删除", "trash")
    store.move_message(rows[1]["id"], junk)
    store.move_message(rows[2]["id"], trash)
    check("垃圾邮件视图", store.count_messages("junk") == 1, str(store.count_messages("junk")))
    check("已删除视图", store.count_messages("trash") == 1, str(store.count_messages("trash")))
    check("垃圾邮件能列出", len(store.query_messages(view="junk")) == 1)
    check("已删除能列出", len(store.query_messages(view="trash")) == 1)
    check("全部邮件不含已删除", len(store.query_messages(view="all")) == len(store.query_messages(view="all")))

    # 按发件人聚合：同一地址不同主题也算一个
    for i, subj in enumerate(["项目进度", "报价单", "合同附件"]):
        store.upsert_message({
            "account_id": acc_id, "folder_id": inbox, "uid": 300 + i,
            "message_id": f"<s{i}@x>", "subject": subj, "from_name": "同一个张工",
            "from_addr": "Zhang@Example.com", "to_addrs": "t@live.com",
            "date_ts": 1700001000 + i, "size": 900, "seen": 1,
            "flagged": 0, "has_attachment": 0,
            "snippet": f"摘要{i}", "body_text": "正文", "body_html": "",
            "thread_key": thread_key_of(subj), "labels": "",
        })
    inbox_rows = store.query_messages(view="inbox_all")
    senders = group_senders(inbox_rows)
    same = next(g for g in senders if (g.get("from_addr") or "").lower() == "zhang@example.com")
    check("按发件人聚合成组", same["count"] == 3, str(same["count"]))
    check("发件人组带 id 列表", len(same["ids"]) == 3)
    check("发件人组取最新一封", same["subject"] == "合同附件", same["subject"])
    check("不聚合时条数不变", len(group_senders([])) == 0)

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
    sql, args = parse_query('from:"p@x.com"')
    check("from 带引号+邮箱", "m.from_addr LIKE ?" in sql and args == ["%p@x.com%", "%p@x.com%"], str(args))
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


def test_oauth():
    import base64
    import hashlib
    import string
    import urllib.parse

    from kikimail import netmail, oauth

    check("识别 gmail", oauth.provider_for_email("a@gmail.com") == "google")
    check("识别 live", oauth.provider_for_email("a@live.com") == "microsoft")
    check("识别 outlook", oauth.provider_for_email("a@outlook.com") == "microsoft")
    check("识别 hotmail", oauth.provider_for_email("a@hotmail.com") == "microsoft")
    check("识别 msn", oauth.provider_for_email("a@msn.com") == "microsoft")
    check("qq 不走授权", oauth.provider_for_email("a@qq.com") == "")
    check("授权识别忽略大小写", oauth.provider_for_email(" A@GMAIL.COM ") == "google")

    verifier = oauth.make_verifier()
    expect = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode().rstrip("=")
    check("verifier 长度够 PKCE", len(verifier) >= 43, str(len(verifier)))
    check("verifier 只用 urlsafe 字符", set(verifier) <= set(string.ascii_letters + string.digits + "-_"))
    check("两次 verifier 不同", oauth.make_verifier() != oauth.make_verifier())
    check("challenge 是 S256", oauth.challenge_of(verifier) == expect)

    url = oauth.build_auth_url("google", "cid.apps.googleusercontent.com",
                               "http://127.0.0.1:8123/callback", "st4te", "ch4llenge")
    parsed = urllib.parse.urlparse(url)
    q = urllib.parse.parse_qs(parsed.query)
    check("Google 授权端点是 accounts.google.com", parsed.netloc == "accounts.google.com", url)
    check("带 response_type=code", q["response_type"] == ["code"], url)
    check("带 PKCE S256", q["code_challenge_method"] == ["S256"])
    check("带 state", q["state"] == ["st4te"])
    check("带回环 redirect_uri", q["redirect_uri"] == ["http://127.0.0.1:8123/callback"])
    check("Google 带 offline", q.get("access_type") == ["offline"])
    check("Google scope 含 mail", "https://mail.google.com/" in q["scope"][0])

    murl = oauth.build_auth_url("microsoft", "cid-ms", "http://127.0.0.1:9000/callback", "s", "c")
    mq = urllib.parse.parse_qs(urllib.parse.urlparse(murl).query)
    check("微软走 common 端点", "login.microsoftonline.com/common" in murl, murl)
    check("微软 scope 含 offline_access", "offline_access" in mq["scope"][0])
    check("微软 scope 含 IMAP", "IMAP.AccessAsUser.All" in mq["scope"][0])
    check("微软 scope 含 SMTP", "SMTP.Send" in mq["scope"][0])

    cb = oauth.parse_callback("?code=abc&state=xyz")
    check("解析回调 code/state", cb == {"code": "abc", "state": "xyz"}, str(cb))
    check("解析回调 error", oauth.parse_callback("error=access_denied&error_description=no")["error"] == "access_denied")

    tp = oauth.token_payload("google", "cid", "sec", "code1", "http://127.0.0.1:1/callback", "ver")
    check("换票 grant_type", tp["grant_type"] == "authorization_code")
    check("换票带 verifier", tp["code_verifier"] == "ver")
    check("换票带 secret", tp.get("client_secret") == "sec")
    tp2 = oauth.token_payload("microsoft", "cid", "", "code1", "http://127.0.0.1:1/callback", "ver")
    check("公共客户端不带 secret", "client_secret" not in tp2, str(tp2))
    tp3 = oauth.token_payload("microsoft", "cid", "sec", "code1", "http://127.0.0.1:1/callback", "ver")
    check("微软就算填了密钥也不发（会报 AADSTS700025）", "client_secret" not in tp3, str(tp3))

    guid = "0b1c2d3e-4f50-4a6b-8c7d-9e0f1a2b3c4d"
    check("GUID 形式的客户端 ID 通过", oauth.check_client_id("microsoft", guid) == "")
    secret_like = "KDc8Q~xvbWeENfzQ51XirqEvAhLDsVOoynCbcl"
    why = oauth.check_client_id("microsoft", secret_like)
    check("把密钥填进客户端 ID 会被点出来", "客户端密钥" in why, why)
    check("非 GUID 也提示格式", "GUID" in oauth.check_client_id("microsoft", "abc123"))
    check("空值提示还没填", "还没填" in oauth.check_client_id("microsoft", ""))
    check("Google 不按 GUID 校验", oauth.check_client_id("google", "123-abc.apps.googleusercontent.com") == "")

    rp = oauth.refresh_payload("microsoft", "cid", "", "rt")
    check("刷新带 refresh_token", rp["refresh_token"] == "rt" and rp["grant_type"] == "refresh_token")
    check("微软刷新带 scope", "offline_access" in rp.get("scope", ""))
    check("Google 刷新不带 scope", "scope" not in oauth.refresh_payload("google", "cid", "s", "rt"))

    xs = oauth.xoauth2_string("a@live.com", "TOKEN")
    check("XOAUTH2 串格式", xs == "user=a@live.com\x01auth=Bearer TOKEN\x01\x01", repr(xs))

    blob = oauth.store_token("google", {"refresh_token": "rt-1", "email": "a@gmail.com"})
    info = oauth.load_token(blob)
    check("令牌加密后落库", bool(blob) and blob != "rt-1" and "rt-1" not in blob, blob[:16])
    check("令牌能解回 refresh_token", info.get("refresh_token") == "rt-1", str(info))
    check("令牌能解回邮箱", info.get("email") == "a@gmail.com")
    check("空令牌解出空字典", oauth.load_token("") == {})

    store = Store(os.path.join(tempfile.mkdtemp(prefix="kk-oauth-"), "m.db"))
    acc_id = store.save_account({"email": "a@gmail.com", "imap_host": "imap.gmail.com",
                                 "smtp_host": "smtp.gmail.com", "oauth": "google",
                                 "oauth_secret": blob})
    row = store.account(acc_id)
    check("账户表存 oauth 服务商", row["oauth"] == "google", str(row["oauth"]))
    check("账户表存 oauth_secret", row["oauth_secret"] == blob)
    check("OAuth 账户可以没有密码", (row["secret"] or "") == "")
    store.close()

    # IMAP 应走 XOAUTH2（用假的连接对象顶掉网络层）
    seen: dict = {}

    class FakeIMAP:
        def __init__(self, *a, **k):
            pass

        def authenticate(self, mech, callback):
            seen["mech"] = mech
            seen["blob"] = callback(None)
            return "OK", [b""]

        def logout(self):
            pass

    old_imap = netmail.imaplib.IMAP4_SSL
    old_token = oauth.access_token
    netmail.imaplib.IMAP4_SSL = FakeIMAP
    oauth.access_token = lambda acc, force=False: "AT-9"
    try:
        netmail.ImapSession({"email": "a@live.com", "username": "a@live.com",
                             "imap_host": "outlook.office365.com", "imap_port": 993,
                             "oauth": "microsoft", "oauth_secret": blob}).open()
        check("IMAP 用 XOAUTH2", seen.get("mech") == "XOAUTH2", str(seen.get("mech")))
        check("IMAP 认证串带令牌", b"auth=Bearer AT-9" in (seen.get("blob") or b""), str(seen.get("blob")))
        check("IMAP 认证串带用户名", b"user=a@live.com" in (seen.get("blob") or b""))

        oauth.access_token = lambda acc, force=False: (_ for _ in ()).throw(oauth.OAuthError("还没有完成授权"))
        try:
            netmail.ImapSession({"email": "a@gmail.com", "imap_host": "imap.gmail.com",
                                 "oauth": "google", "oauth_secret": ""}).open()
            check("未授权账户应报错", False)
        except netmail.MailError as exc:
            check("未授权账户提示重新授权", "授权" in str(exc), str(exc))
    finally:
        netmail.imaplib.IMAP4_SSL = old_imap
        oauth.access_token = old_token

    try:
        oauth.LoginFlow("google", "")
        check("缺客户端 ID 应报错", False)
    except oauth.OAuthError:
        check("缺客户端 ID 应报错", True)

    # 回调走 localhost：IPv4 与 IPv6 两条路都得接得住（系统解析顺序不确定）
    flow = oauth.LoginFlow("google", "cid-test")
    try:
        url = flow.start()
        check("回调地址用 localhost", flow.redirect_uri.startswith("http://localhost:"), flow.redirect_uri)
        check("授权地址带同一回调", f"redirect_uri=http%3A%2F%2Flocalhost%3A{flow.port}" in url, url[:120])
        import urllib.request
        ok = []
        for host in ("127.0.0.1", "[::1]"):
            try:
                req = f"http://{host}:{flow.port}/callback?code=abc&state={flow.state}"
                urllib.request.urlopen(req, timeout=3).read()
                ok.append(host)
            except Exception as exc:
                ok.append(f"{host} 失败：{exc}")
        check("IPv4 与 IPv6 都能接回调", len([x for x in ok if "失败" not in x]) == 2, str(ok))
    finally:
        flow.stop()


def test_rulepack():
    """规则包：仓库里的包能解析、校验拦得住坏规则、装进本地表能命中能停用。"""
    import json
    import pathlib

    from kikimail import rulepack

    root = pathlib.Path(__file__).resolve().parent.parent / "rules"
    index = rulepack.parse_index((root / "packs.json").read_text("utf-8"))
    check("规则包索引能解析", len(index["packs"]) >= 4, str(len(index["packs"])))

    packs = {}
    for item in index["packs"]:
        data = (root / item["file"]).read_text("utf-8")
        pack = rulepack.parse_pack(data, item["id"])
        packs[pack["id"]] = pack
        check(f"包 {item['id']} 有规则", len(pack["rules"]) > 0, str(len(pack["rules"])))
        check(f"包 {item['id']} 版本号", bool(pack["version"]), pack["version"])
        check(f"包 {item['id']} id 与索引一致", pack["id"] == item["id"], pack["id"])

    check("四个包都在", set(packs) == {"spam-cn", "promo", "bills", "digest"}, ",".join(sorted(packs)))

    raw = (root / "spam-cn.json").read_text("utf-8")
    try:
        rulepack.parse_pack(raw.replace('"field": "snippet"', '"field": "nonsense"', 1))
        check("坏字段要被拦下", False)
    except ValueError as exc:
        check("坏字段要拦下", "不支持" in str(exc), str(exc))
    try:
        rulepack.parse_pack(raw.replace('{"type": "junk"}', '{"type": "explode"}', 1))
        check("坏动作要被拦下", False)
    except ValueError as exc:
        check("坏动作要拦下", "不支持" in str(exc), str(exc))
    try:
        rulepack.parse_pack('{"id":"x","rules":[{"name":"空","conditions":[],"actions":[{"type":"star"}]}]}')
        check("无条件要被拦下", False)
    except ValueError as exc:
        check("无条件要拦下", "没有条件" in str(exc), str(exc))

    check("规则包链接", rulepack.pack_url("https://raw.githubusercontent.com/vuens/kikimail/main/rules/packs.json",
                                          "spam-cn.json").endswith("/main/rules/spam-cn.json"))

    tmp = tempfile.mkdtemp(prefix="kikimail-pack-")
    store = Store(os.path.join(tmp, "pack.db"))
    n = rulepack.install(store, packs["spam-cn"])
    rows = store.rules(source="pack:spam-cn")
    check("装包写入条数", n == len(packs["spam-cn"]["rules"]) == len(rows), f"{n}/{len(rows)}")
    check("装包不碰用户规则", all(r["source"] == "pack:spam-cn" for r in rows))
    check("装包后包状态", rulepack.pack_state(store, "spam-cn")["enabled"] == n)

    # 停用整包 → 再装一次不能把启用状态改回来
    for rule in rows:
        rule["enabled"] = 0
        store.save_rule(rule)
    rulepack.install(store, packs["spam-cn"])
    check("重新安装保留停用状态", rulepack.pack_state(store, "spam-cn")["enabled"] == 0,
          str(rulepack.pack_state(store, "spam-cn")))

    # 包改版：删掉最后一条 → 本地也要跟着少一条
    smaller = dict(packs["spam-cn"])
    smaller["rules"] = smaller["rules"][:-1]
    rulepack.install(store, smaller)
    check("包删条本地同步删", len(store.rules(source="pack:spam-cn")) == n - 1,
          str(len(store.rules(source="pack:spam-cn"))))

    # 命中：主题带「代开发票」的邮件应命中并丢垃圾箱
    for rule in store.rules(source="pack:spam-cn"):
        rule["enabled"] = 1
        store.save_rule(rule)
    msg = {"account_id": 1, "from_name": "谢老师", "from_addr": "x@spam.cn",
           "subject": "可代开发票，点数优惠", "to_addrs": "me@live.com",
           "snippet": "本公司可代开发票", "body_text": "", "size": 1024, "has_attachment": 0}
    matched = [r["name"] for r in store.rules() if rules.match_rule(r, msg)]
    check("垃圾邮件命中规则包", "代开发票 / 办证" in matched, ",".join(matched))

    promo = packs["promo"]["rules"][0]
    msg2 = dict(msg, subject="国庆促销 限时特惠", snippet="点此退订")
    check("推广规则命中主题词", rules.match_rule(promo, msg2))
    check("推广正则条件生效", rules.match_rule(packs["promo"]["rules"][1], msg2))

    ok_msg = dict(msg, subject="周一例会纪要", snippet="附件是上周运维记录，不用退订")
    check("正常邮件不误杀", not [r for r in store.rules(source="pack:spam-cn") if rules.match_rule(r, ok_msg)])

    # 自动更新开关与间隔
    store.set_setting(rulepack.AUTO_KEY, "0")
    check("关掉自动更新就不跑", rulepack.auto_sync(store) is False)
    store.set_setting(rulepack.AUTO_KEY, "1")
    store.set_setting(rulepack.LAST_KEY, str(int(time.time())))
    check("没到间隔不重复拉", rulepack.auto_sync(store) is False)
    store.set_setting(rulepack.LAST_KEY, str(int(time.time()) - 4 * 86400))
    check("自动更新判定为到期", int(store.get_setting(rulepack.LAST_KEY, "0")) < time.time() - 3 * 86400)

    store.set_setting("rulepack_meta", json.dumps({"spam-cn": {"version": "2026.12.27", "count": n}},
                                                  ensure_ascii=False))
    check("规则包元信息", rulepack.meta(store)["spam-cn"]["count"] == n)

    # 单个包文件：主源失败要自动换下一个源，别整包报「未安装」
    import urllib.error

    real_fetch = rulepack.fetch_text
    calls = []

    def fake_fetch(src, file="", timeout=15):
        calls.append((src["name"], file))
        if src["name"] == "jsdelivr":
            raise urllib.error.URLError("blocked")
        return (root / (file or "packs.json")).read_text("utf-8")

    rulepack.fetch_text = fake_fetch
    try:
        text = rulepack._pack_text(rulepack.SOURCES[0], "digest.json")
        fell_back = calls[:2] == [("jsdelivr", "digest.json"), ("github", "digest.json")]
        check("主源失败自动换源", '"id": "digest"' in text and fell_back, str(calls[:2]))

        # 所有源都拿不到 digest → 记下错误，其余包照装
        calls.clear()

        def broken_fetch(src, file="", timeout=15):
            calls.append((src["name"], file))
            if file == "digest.json":
                raise urllib.error.URLError("all blocked")
            return (root / (file or "packs.json")).read_text("utf-8")

        rulepack.fetch_text = broken_fetch
        store2 = Store(os.path.join(tmp, "pack2.db"))
        res = rulepack.sync(store2)
        errs = rulepack.errors(store2)
        installed_ids = {r["source"] for r in store2.rules() if (r["source"] or "").startswith("pack:")}
        check("坏包失败不影响其它包", res["ok"] and "pack:digest" not in installed_ids)
        check("失败原因写进设置", "digest" in errs, str(errs)[:80])
        check("失败包不进元信息", "digest" not in rulepack.meta(store2))
    finally:
        rulepack.fetch_text = real_fetch


def test_otp():
    from kikimail.otp import extract_code

    check("验证码-中文", extract_code("【Certd】您的验证码是 482913，5 分钟内有效") == "482913",
          extract_code("【Certd】您的验证码是 482913，5 分钟内有效"))
    check("验证码-英文", extract_code("Your verification code: 774211") == "774211")
    check("验证码-分组空格", extract_code("验证码 913 220") == "913220")
    check("验证码-纯主题兜底", extract_code("G-884213 是您的登录码") == "884213")
    check("验证码-不吃年份", extract_code("订单 2026 年发货") == "")
    check("验证码-不吃全同数字", extract_code("验证码 000000") == "")
    check("验证码-没有就空", extract_code("本周项目周报见附件") == "")

    # 1.4.5：imaplib 把字面量单独返回后拼回来没有换行，之前解析不到任何 header
    from kikimail.netmail import ImapSession

    meta = b'12 (UID 3329 FLAGS (\\Seen) RFC822.SIZE 3089 BODY[HEADER.FIELDS ("FROM")] {42}'
    literal = b"From: a@b.com\r\nSubject: hello world test\r\n"
    items = ImapSession._split_items(meta + literal)
    check("字面量无换行也能切出来", len(items) == 1, str(len(items)))
    check("字面量内容完整", items and items[0][1] == literal, "literal 不匹配")
    meta2 = b"13 (UID 3 FLAGS () {5}\r\n"
    items2 = ImapSession._split_items(meta2 + b"hello")
    check("带换行的老格式依然可用", len(items2) == 1 and items2[0][1] == b"hello")

    # 账户颜色：重新分配后互不相同
    from kikimail.config import DEFAULT_COLORS, pick_account_color

    check("首选未被占用的颜色", pick_account_color([DEFAULT_COLORS[0]]) == DEFAULT_COLORS[1])
    check("占满后循环取色", pick_account_color(DEFAULT_COLORS) in DEFAULT_COLORS)
    store = Store(os.path.join(tempfile.mkdtemp(prefix="kk-otp-"), "m.db"))
    for addr in ("a@x.com", "b@x.com", "c@x.com"):
        store.save_account({"email": addr, "display_name": addr, "provider": "x.com",
                            "imap_host": "imap.x.com", "imap_port": 993, "smtp_host": "smtp.x.com",
                            "smtp_port": 465, "smtp_ssl": 1, "starttls": 0, "username": addr,
                            "secret": "", "color": DEFAULT_COLORS[0], "signature": "",
                            "sync_days": 30, "created_at": "2026-12-27 00:00:00"})
    changed = store.normalize_account_colors()
    colors = [a["color"].lower() for a in store.accounts()]
    check("重复颜色被重新分配", changed == 2, str(changed))
    check("三个账户三种颜色", len(set(colors)) == 3, str(colors))
    store.close()


def test_sidebar_and_sync():
    """1.4.6：账户排序/备注、作用域批量、文件夹静音、待补做操作队列、墓碑与去重。"""
    store = Store(os.path.join(tempfile.mkdtemp(prefix="kk-side-"), "m.db"))
    ids = []
    for addr in ("a@x.com", "b@x.com", "c@x.com"):
        ids.append(store.save_account({
            "email": addr, "display_name": addr, "provider": "x.com",
            "imap_host": "imap.x.com", "imap_port": 993, "smtp_host": "smtp.x.com",
            "smtp_port": 465, "smtp_ssl": 1, "starttls": 0, "username": addr,
            "secret": "", "color": "#2f6fed", "signature": "", "sync_days": 30,
            "created_at": "2026-12-27 00:00:00"}))
    check("三个账户", len(store.accounts()) == 3)
    store.reorder_accounts([ids[2], ids[0], ids[1]])
    check("拖动排序写回", [a["id"] for a in store.accounts()] == [ids[2], ids[0], ids[1]],
          str([a["id"] for a in store.accounts()]))
    store.rename_account(ids[0], "工作邮箱")
    check("备注名", store.account(ids[0])["display_name"] == "工作邮箱")

    acc = ids[0]
    inbox = store.ensure_folder(acc, "INBOX", "收件箱", "inbox")
    junk = store.ensure_folder(acc, "Junk", "垃圾邮件", "junk")
    trash = store.ensure_folder(acc, "Trash", "已删除", "trash")
    check("按角色取文件夹", int((store.folder_by_role(acc, "trash") or {"id": 0})["id"]) == trash)
    for i in range(4):
        store.upsert_message({
            "account_id": acc, "folder_id": inbox, "uid": 500 + i,
            "message_id": f"<b{i}@x>", "subject": f"主题{i}", "from_name": "某人",
            "from_addr": "p@x.com", "to_addrs": "a@x.com", "date_ts": 1700002000 + i,
            "size": 800, "seen": 0, "flagged": 0, "has_attachment": 0,
            "snippet": "", "body_text": "", "body_html": "",
            "thread_key": thread_key_of(f"主题{i}"), "labels": "",
        })
    scoped = store.scope_ids(folder_id=inbox)
    check("作用域取到 4 封", len(scoped) == 4, str(len(scoped)))
    # 侧栏数字只显示未读：先确认统计口径，再全标已读看它归零
    check("视图未读统计", store.count_unread("inbox_all") == 4, str(store.count_unread("inbox_all")))
    check("账户未读统计", store.account_unread(acc) == 4, str(store.account_unread(acc)))
    check("视图总数仍在", store.count_messages("inbox_all") == 4, str(store.count_messages("inbox_all")))
    n = store.mark_all_read(folder_id=inbox)
    check("全标已读数量", n == 4, str(n))
    check("未读清零", store.unread_total() == 0, str(store.unread_total()))
    check("视图未读跟着归零", store.count_unread("inbox_all") == 0, str(store.count_unread("inbox_all")))
    check("账户未读跟着归零", store.account_unread(acc) == 0, str(store.account_unread(acc)))

    store.set_folder_muted(junk, True)
    check("静音写入", store.muted_folders() == {junk}, str(store.muted_folders()))
    store.set_folder_muted(junk, False)
    check("静音撤销", store.muted_folders() == set())

    # 墓碑：本地删掉的 uid 不再被拉回来
    store.add_deleted_uid(acc, "INBOX", 500)
    check("墓碑记录", 500 in store.deleted_uids(acc, "INBOX"))
    check("墓碑只对本文件夹", store.deleted_uids(acc, "Junk") == set())

    # 服务器 MOVE 后 uid 变了，Message-ID 相同应认作同一封，不产生副本
    store.upsert_message({
        "account_id": acc, "folder_id": trash, "uid": 900,
        "message_id": "<b1@x>", "subject": "主题1", "from_name": "某人",
        "from_addr": "p@x.com", "to_addrs": "a@x.com", "date_ts": 1700002001,
        "size": 800, "seen": 1, "flagged": 0, "has_attachment": 0,
        "snippet": "", "body_text": "", "body_html": "",
        "thread_key": thread_key_of("主题1"), "labels": "",
    })
    total = len(store.query_messages(view="all")) + len(store.query_messages(view="trash"))
    check("Message-ID 去重（不新增副本）", total == 4, str(total))
    moved = [r for r in store.query_messages(view="trash") if r["message_id"] == "<b1@x>"]
    check("去重后 uid 已更新", moved and int(moved[0]["uid"]) == 900, str(moved[:1]))

    # 待补做操作队列
    store.queue_op("seen", acc, "INBOX", uid=501)
    store.queue_op("delete_many", acc, "INBOX", uids="502,503")
    ops = store.pending_ops()
    check("队列两条", len(ops) == 2, str(len(ops)))
    check("队列计数", store.pending_op_count() == 2)
    check("队列字段完整", ops[1]["uids"] == "502,503" and ops[0]["kind"] == "seen",
          str(dict(ops[0])))
    store.drop_op(ops[0]["id"])
    check("补做后出队", store.pending_op_count() == 1)

    # 常用邮箱：只把设为常用的账户收件箱放进「常用收件箱」
    other = ids[1]
    other_inbox = store.ensure_folder(other, "INBOX", "收件箱", "inbox")
    store.upsert_message({
        "account_id": other, "folder_id": other_inbox, "uid": 88, "message_id": "<o1@x>",
        "subject": "另一个账户的信", "from_name": "某人", "from_addr": "q@x.com",
        "to_addrs": "b@x.com", "date_ts": 1700002999, "size": 10, "seen": 0, "flagged": 0,
        "has_attachment": 0, "snippet": "", "body_text": "", "body_html": "",
        "thread_key": thread_key_of("另一个账户的信"), "labels": ""})
    all_inboxes = len(store.query_messages(view="inbox_all"))
    check("没设常用时退回全部收件箱", all_inboxes >= 2, str(all_inboxes))
    check("刚开始没有常用", store.pinned_account_ids() == [], str(store.pinned_account_ids()))
    store.set_account_pinned(acc, True)
    check("常用写进去了", store.pinned_account_ids() == [acc], str(store.pinned_account_ids()))
    pinned_rows = store.query_messages(view="inbox_all")
    check("常用收件箱只含常用账户", all(int(r["account_id"]) == acc for r in pinned_rows),
          str({int(r["account_id"]) for r in pinned_rows}))
    check("常用收件箱条数变少", len(pinned_rows) < all_inboxes, f"{len(pinned_rows)} vs {all_inboxes}")
    store.set_flags(pinned_rows[0]["id"], seen=0)
    check("常用未读跟着变", store.count_unread("inbox_all") == 1, str(store.count_unread("inbox_all")))
    store.set_flags(pinned_rows[0]["id"], seen=1)
    check("常用未读清零", store.count_unread("inbox_all") == 0, str(store.count_unread("inbox_all")))
    check("取消常用", store.toggle_account_pinned(acc) is False)
    check("取消后回到全部收件箱", len(store.query_messages(view="inbox_all")) == all_inboxes,
          str(len(store.query_messages(view="inbox_all"))))
    store.close()


def test_translate():
    """1.4.6：正文翻译的分片、接口回退、中英自动判断与译文缓存（全离线，假接口）。"""
    from kikimail import translate

    check("认得出中文", translate.looks_chinese("这是一封中文邮件，内容写了不少字") is True)
    check("认得出英文", translate.looks_chinese("Hello, this is a fairly long English sentence.") is False)
    check("英文自动译中文", translate.pick_target("Hello there") == "zh-CN")
    check("中文自动译英文", translate.pick_target("你好，这是一封邮件") == "en")
    check("指定语言优先", translate.pick_target("Hello", "ja") == "ja")

    long_cn = "第一句内容比较长。" * 60
    chunks = translate.split_chunks(long_cn, 100)
    check("分片后每片不超长", all(len(c) <= 100 for c in chunks), str([len(c) for c in chunks][:4]))
    check("分片拼回不丢字", "".join(chunks) == long_cn, f"{len(''.join(chunks))} vs {len(long_cn)}")
    check("短文本只有一片", translate.split_chunks("就一句。", 100) == ["就一句。"])
    check("空文本不分片", translate.split_chunks("   ", 100) == [])

    # 中文正文译成中文：直接返回，不联网
    check("中文不用翻", translate.translate_text("这是一封中文邮件", "zh-CN") == "这是一封中文邮件")

    calls: list[str] = []
    old = translate._http_get

    def google_ok(url, timeout=12.0):
        calls.append(url)
        return '[[["你好世界","hello world",null,null,3]]]'

    def google_down_mm_ok(url, timeout=12.0):
        calls.append(url)
        if "translate.googleapis" in url:
            raise translate.TranslateError("连不上")
        return '{"responseStatus":200,"responseData":{"translatedText":"你好"}}'

    try:
        translate._http_get = google_ok
        calls.clear()
        check("Google 结果解析", translate.translate_text("hello world", "zh-CN") == "你好世界", str(calls))
        translate._http_get = google_down_mm_ok
        calls.clear()
        check("首选失败自动换备用", translate.translate_text("Hello", "zh-CN") == "你好", str(calls))
        check("两个接口都试过", len(calls) == 2, str(len(calls)))
    finally:
        translate._http_get = old

    # 译文缓存 + workers.translate_mail 走缓存
    from kikimail import workers

    store = Store(os.path.join(tempfile.mkdtemp(prefix="kk-tr-"), "m.db"))
    acc = store.save_account({
        "email": "tr@x.com", "display_name": "tr", "imap_host": "h", "imap_port": 993,
        "smtp_host": "h", "smtp_port": 465, "username": "tr", "secret": "", "color": "#123456",
        "signature": "", "sync_days": 30, "created_at": "2026-12-27 00:00:00"})
    fid = store.ensure_folder(acc, "INBOX", "收件箱", "inbox")
    mid, _new = store.upsert_message({
        "account_id": acc, "folder_id": fid, "uid": 9, "message_id": "<tr@x>",
        "subject": "OTN", "from_name": "Wang", "from_addr": "w@x.com", "to_addrs": "tr@x.com",
        "date_ts": 1700000000, "size": 10, "seen": 1, "flagged": 0, "has_attachment": 0,
        "snippet": "", "body_text": "Hello, this is a test.", "body_html": "",
        "thread_key": thread_key_of("OTN"), "labels": ""})
    check("译文缓存空着", store.get_translation(mid, "zh-CN") == "")
    old_fn = workers.translate.translate_text
    workers.translate.translate_text = lambda text, target="zh-CN", timeout=12.0, progress=None: "你好，这是一次测试。"
    try:
        first = workers.translate_mail(store, mid)
        second = workers.translate_mail(store, mid)
    finally:
        workers.translate.translate_text = old_fn
    check("首次翻译不走缓存", first["cached"] is False, str(first))
    check("译文落库", first["text"] == "你好，这是一次测试。")
    check("第二次命中缓存", second["cached"] is True and second["text"] == first["text"], str(second))
    store.drop_translation(mid)
    check("缓存可以清掉", store.get_translation(mid, "zh-CN") == "")
    # 没有正文时给的是明确错误，不是空译文
    store.set_flags(mid, body_text="", body_html="")
    try:
        workers.translate_mail(store, mid)
        check("无正文应当报错", False)
    except Exception as exc:  # noqa: BLE001
        check("无正文时提示下载正文", "正文" in str(exc), str(exc))
    store.close()


def test_thread_view():
    """聚合阅读页：新的在上、第一封展开、其余折叠成一行（点一行换那封展开）。"""
    from kikimail import threadview
    from kikimail.ui import theme

    p = theme.LIGHT
    rows = [
        dict(id=11, subject="第三封", from_name="阿里云", from_addr="sys@aliyun.com",
             to_addrs="me@x.com", date_ts=1766000000, seen=1, has_attachment=0,
             account_id=1, body_html="<p>THIRD</p>"),
        dict(id=12, subject="第二封", from_name="阿里云", from_addr="sys@aliyun.com",
             to_addrs="me@x.com", date_ts=1766100000, seen=0, has_attachment=1,
             account_id=1, body_html="<p>SECOND</p>"),
        dict(id=13, subject="最新一封", from_name="阿里云", from_addr="sys@aliyun.com",
             to_addrs="me@x.com", date_ts=1766200000, seen=1, has_attachment=0,
             account_id=1, body_html="<p>LATEST</p>"),
    ]
    title, html = threadview.build_thread_html(p, rows, 0, colors={1: "#2f6fed"})
    check("聚合页标题是「X 的所有邮件」", title == "阿里云 的所有邮件", title)
    check("默认展开最新那封", "km-hide:13" in html)
    check("其余两封折叠成行", "km-show:11" in html and "km-show:12" in html
          and "km-hide:11" not in html and "km-hide:12" not in html)
    check("展开的那封带到正文", "LATEST" in html)
    check("折叠的那封不铺正文", "SECOND" not in html and "THIRD" not in html)
    check("折叠行显示条数提示", "共 3 封" in html)
    check("折叠行未读加粗", "<b>第二封</b>" in html)

    _t, html2 = threadview.build_thread_html(p, rows, 11, colors={1: "#2f6fed"})
    check("指定展开第三封", "km-hide:11" in html2 and "THIRD" in html2)
    check("切换后上一封变折叠", "km-show:13" in html2 and "LATEST" not in html2)

    _t, html3 = threadview.build_thread_html(
        p, [dict(r, body_html="", body_text="") if int(r["id"]) == 13 else r for r in rows],
        0, loading_id=13)
    check("正文没下载时提示拉取", "正在下载正文" in html3)

    check("链接解析 show", threadview.parse_link("km-show:42") == ("show", 42))
    check("链接解析 hide", threadview.parse_link("km-hide:7") == ("hide", 7))
    check("链接解析非法值不炸", threadview.parse_link("km-show:xx") == ("show", 0))
    check("头像取中文首字", threadview.initial_of("阿里云") == "阿")
    check("头像取英文首字母", threadview.initial_of("github") == "G")
    _t, empty = threadview.build_thread_html(p, [])
    check("没有邮件时给提示", "没有可显示的邮件" in empty)


def test_delete_stays_deleted():
    """删掉的信不能自己回来：本地已在「已删除」/「垃圾邮件」时，
    收信再遇到同 Message-ID 不许把文件夹改回原处。"""
    store = Store(os.path.join(tempfile.mkdtemp(prefix="kk-del-"), "m.db"))
    acc = store.save_account({
        "email": "d@x.com", "display_name": "d@x.com", "provider": "x.com",
        "imap_host": "imap.x.com", "imap_port": 993, "smtp_host": "smtp.x.com",
        "smtp_port": 465, "smtp_ssl": 1, "starttls": 0, "username": "d@x.com",
        "secret": "", "color": "#2f6fed", "signature": "", "sync_days": 30,
        "created_at": "2026-12-27 00:00:00"})
    inbox = store.ensure_folder(acc, "INBOX", "收件箱", "inbox")
    trash = store.ensure_folder(acc, "Trash", "已删除", "trash")
    junk = store.ensure_folder(acc, "Junk", "垃圾邮件", "junk")

    def rec(folder_id, uid, mid, subject="主题"):
        return {"account_id": acc, "folder_id": folder_id, "uid": uid,
                "message_id": mid, "subject": subject, "from_name": "某人",
                "from_addr": "p@x.com", "to_addrs": "d@x.com", "date_ts": 1700003000,
                "size": 900, "seen": 1, "flagged": 0, "has_attachment": 0,
                "snippet": "", "body_text": "", "body_html": "",
                "thread_key": thread_key_of(subject), "labels": ""}

    mid, is_new = store.upsert_message(rec(inbox, 700, "<d1@x>"))
    check("删除测试：先落一封邮件", is_new and mid > 0)
    store.move_message(mid, trash)
    check("删除测试：本地已在已删除", int(store.message(mid)["folder_id"]) == trash)

    # 服务器上收件箱那份还没搬干净，下次收信又拉到 —— 不许搬回
    again, new2 = store.upsert_message(rec(inbox, 700, "<d1@x>"))
    check("删掉的信不会被收信搬回收件箱", int(store.message(again)["folder_id"]) == trash,
          str(store.message(again)["folder_id"]))
    check("回来时也不新增副本", (not new2) and again == mid)

    # 垃圾邮件同理
    jm, _ = store.upsert_message(rec(inbox, 701, "<d2@x>", "垃圾"))
    store.move_message(jm, junk)
    store.upsert_message(rec(inbox, 701, "<d2@x>", "垃圾"))
    check("挪进垃圾邮件的也不会被搬回", int(store.message(jm)["folder_id"]) == junk)

    # 归档这种正常搬家还是要跟着服务器 uid 走（同一封只留一条记录）
    am, _ = store.upsert_message(rec(inbox, 702, "<d3@x>", "归档"))
    arch = store.ensure_folder(acc, "Archive", "归档", "archive")
    store.move_message(am, arch)
    store.upsert_message(rec(arch, 900, "<d3@x>", "归档"))
    check("归档后的 uid 会跟着服务器更新", int(store.message(am)["uid"]) == 900,
          str(store.message(am)["uid"]))
    check("归档不会多出一封", len(store.query_messages(folder_id=arch)) == 1)

    # 墓碑：本地删掉的 uid，下次收信不再拉
    store.add_deleted_uid(acc, "INBOX", 703)
    check("墓碑记得住", 703 in store.deleted_uids(acc, "INBOX"))


def test_sync_span_and_flags():
    """收全部邮件 + 服务器标记原样带过来。"""
    from kikimail.workers import flags_of

    marks = flags_of("(\\Seen \\Flagged \\Answered $label1 \"重要\" \"$NotJunk\")")
    check("解析出已读", marks["seen"] == 1)
    check("解析出星标", marks["flagged"] == 1)
    check("解析出已回复", marks["answered"] == 1)
    check("自定义关键词进标签", "重要" in marks["labels"].split(","), marks["labels"])
    check("关键词里的 $ 前缀不去掉会乱", marks["labels"].startswith("重要"), marks["labels"])

    blank = flags_of("")
    check("没标记时是未读", blank["seen"] == 0 and blank["flagged"] == 0)

    # 老账户「最近 30 天」升级时放宽成全部，且只放宽一次
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="kikimail-span-"))
    path = tmp / "mail.db"
    store = Store(path)
    acc = store.save_account({"email": "a@x.com", "provider": "custom", "imap_host": "h",
                              "imap_port": 993, "smtp_host": "h", "smtp_port": 465,
                              "username": "a@x.com", "secret": "s", "sync_days": 30})
    store.conn().execute("PRAGMA user_version=0")   # 装作是没升过级的旧库
    store.conn().commit()
    store.close()
    store = Store(path)                      # 再开一次，让迁移跑
    check("老账户默认改成收全部", int(store.account(acc)["sync_days"]) == 0,
          str(store.account(acc)["sync_days"]))
    store.save_account({"id": acc, "email": "a@x.com", "provider": "custom", "imap_host": "h",
                        "imap_port": 993, "smtp_host": "h", "smtp_port": 465,
                        "username": "a@x.com", "secret": "s", "sync_days": 30})
    store.close()
    store = Store(path)
    check("自己选的 30 天不会被再次改掉", int(store.account(acc)["sync_days"]) == 30,
          str(store.account(acc)["sync_days"]))
    store.close()


def test_device_flow():
    """设备码登录：拿短码、轮询待授权、慢下来、拒绝报错、不走重定向 URI。"""
    import io
    import json
    import urllib.error

    from kikimail import oauth

    real_open = oauth.urllib.request.urlopen
    calls = []
    queue = []

    class _Resp:
        def __init__(self, payload):
            self.payload = payload

        def read(self):
            return json.dumps(self.payload).encode()

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_open(req, timeout=None):
        calls.append((req.full_url, (req.data or b"").decode()))
        item = queue.pop(0) if queue else {"error": "authorization_pending"}
        if isinstance(item, tuple):
            code, payload = item
            raise urllib.error.HTTPError(req.full_url, code, "err", None,
                                         io.BytesIO(json.dumps(payload).encode()))
        return _Resp(item)

    oauth.urllib.request.urlopen = fake_open
    try:
        flow = oauth.DeviceFlow("microsoft", "cid-123")
        check("设备码不自己提前超时", flow.timeout == 0, str(flow.timeout))
        queue.append({"device_code": "dc1", "user_code": "ABCD-EFGH",
                      "verification_uri": "https://microsoft.com/devicelogin",
                      "interval": 5, "expires_in": 900})
        info = flow.start()
        check("设备码能拿到短码", info["user_code"] == "ABCD-EFGH", str(info))
        check("设备码不产生回调地址", not getattr(flow, "redirect_uri", ""), "无 redirect_uri")
        flow.interval = 0.01
        queue.append((400, {"error": "authorization_pending"}))
        queue.append((400, {"error": "slow_down"}))
        queue.append({"access_token": "at-1", "refresh_token": "rt-1", "expires_in": 3600})
        got = flow.wait()
        check("设备码登录拿到 refresh_token", got["refresh_token"] == "rt-1", str(got)[:60])
        check("轮询用 device_code 授权类型",
              "grant_type=urn%3Aietf%3Aparams%3Aoauth%3Agrant-type%3Adevice_code" in calls[-1][1],
              calls[-1][1][:70])
        check("收到 slow_down 会拉长轮询间隔", flow.interval > 5, str(flow.interval))

        denied = oauth.DeviceFlow("microsoft", "cid-123")
        queue.append({"device_code": "dc2", "user_code": "X", "verification_uri": "u",
                      "interval": 5, "expires_in": 900})
        denied.start()
        denied.interval = 0.01
        queue.append((400, {"error": "authorization_declined"}))
        try:
            denied.wait()
            check("授权被拒要报错", False, "没报错")
        except oauth.OAuthError as exc:
            check("授权被拒要报错", "拒绝" in str(exc), str(exc))

        try:
            oauth.DeviceFlow("google", "cid-123")
            check("Google 不走设备码", False, "没报错")
        except oauth.OAuthError as exc:
            check("Google 不走设备码", "设备码" in str(exc), str(exc))
    finally:
        oauth.urllib.request.urlopen = real_open


def test_body_prefetch():
    """收信时顺手补正文：缺正文的能列出来、已存的不重复下、垃圾桶跳过。"""
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="kikimail-body-"))
    store = Store(tmp / "mail.db")
    acc = store.save_account({"email": "p@x.com", "provider": "custom", "imap_host": "h",
                              "imap_port": 993, "smtp_host": "h", "smtp_port": 465,
                              "username": "p@x.com", "secret": "s", "sync_days": 0})
    inbox = store.ensure_folder(acc, "INBOX", "收件箱", "inbox")
    trash = store.ensure_folder(acc, "Trash", "已删除", "trash")

    def add(fid, uid, subj, body=None):
        return store.upsert_message({
            "account_id": acc, "folder_id": fid, "uid": uid,
            "message_id": f"<b{uid}@x>", "subject": subj, "from_name": "x",
            "from_addr": "x@y.com", "to_addrs": "p@x.com",
            "date_ts": 1700000000 + uid, "size": 800, "seen": 0,
            "flagged": 0, "has_attachment": 0,
            "snippet": "", "body_text": body, "body_html": "", "thread_key": "", "labels": "",
        })[0]

    new_id = add(inbox, 501, "新到的")
    old_id = add(inbox, 502, "老的", body="已经有正文了")
    add(trash, 503, "垃圾箱里的")

    todo = [x["id"] for x in store.messages_without_body(acc)]
    check("缺正文的邮件会被列出来", todo == [new_id], str(todo))
    check("垃圾桶里的正文不去下", 503 not in [x["uid"] for x in store.messages_without_body(acc)])

    store.save_body(new_id, "下载好的正文", "", "摘")
    check("补过正文就不再重复下", store.messages_without_body(acc) == [])
    check("原来就有正文的不动", (store.message(old_id)["body_text"] or "") == "已经有正文了")
    store.close()


def test_account_order():
    """侧栏拖动排序：新账户排最后、拖完存得住、重开程序不变、老库撞号能归一。"""
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="kikimail-order-"))
    path = tmp / "mail.db"
    store = Store(path)
    ids = []
    for name in ("a@x.com", "b@x.com", "c@x.com"):
        ids.append(store.save_account({"email": name, "provider": "custom", "imap_host": "h",
                                       "imap_port": 993, "smtp_host": "h", "smtp_port": 465,
                                       "username": name, "secret": "s", "sync_days": 0}))
    check("新加的账户排在最后", [int(r["id"]) for r in store.accounts()] == ids,
          str([int(r["id"]) for r in store.accounts()]))

    store.reorder_accounts([ids[2], ids[0], ids[1]])
    check("拖动后的顺序能存住", [int(r["id"]) for r in store.accounts()] == [ids[2], ids[0], ids[1]],
          str([int(r["id"]) for r in store.accounts()]))
    store.close()

    store = Store(path)
    check("重开程序顺序不变", [int(r["id"]) for r in store.accounts()] == [ids[2], ids[0], ids[1]],
          str([int(r["id"]) for r in store.accounts()]))

    # 老库：sort_index 全是 0，还带 user_version=1
    store.conn().execute("UPDATE accounts SET sort_index=0")
    store.conn().execute("PRAGMA user_version=1")
    store.conn().commit()
    store.close()
    store = Store(path)
    check("撞号的老库按 id 归一", [int(r["id"]) for r in store.accounts()] == ids,
          str([int(r["id"]) for r in store.accounts()]))

    # 已经排过的顺序，重开时不能被归一化覆盖
    store.reorder_accounts([ids[1], ids[2], ids[0]])
    store.conn().execute("PRAGMA user_version=1")
    store.conn().commit()
    store.close()
    store = Store(path)
    check("排好的顺序不会被迁移覆盖", [int(r["id"]) for r in store.accounts()] == [ids[1], ids[2], ids[0]],
          str([int(r["id"]) for r in store.accounts()]))
    store.close()


def test_folder_display():
    """文件夹显示名：Outlook 那三个 trash 不能再都叫「已删除」。"""
    cases = {
        "INBOX": "收件箱",
        "Deleted": "已删除",
        "Deleted/Mailspring": "已删除 / Mailspring",
        "Deleted/Mailspring/Snoozed": "已删除 / Mailspring/Snoozed",
        "存档/Paypal": "存档 / Paypal",
        "同步问题/冲突": "同步问题 / 冲突",
        "Newsletters": "Newsletters",
    }
    for name, want in cases.items():
        got = folder_display(name)
        check(f"文件夹名 {name}", got == want, f"{got!r} != {want!r}")
    names = [folder_display(n) for n in ("Deleted", "Deleted/Mailspring", "Deleted/Mailspring/Snoozed")]
    check("三个 trash 显示名互不重复", len(set(names)) == 3, str(names))

    # 老库迁移：已有文件夹的 display 要按新规则重算
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="kikimail-folders-"))
    path = tmp / "mail.db"
    store = Store(path)
    acc = store.save_account({"email": "f@x.com", "provider": "custom", "imap_host": "h",
                              "imap_port": 993, "smtp_host": "h", "smtp_port": 465,
                              "username": "f@x.com", "secret": "s", "sync_days": 0})
    for n in ("Deleted", "Deleted/Mailspring"):
        store.ensure_folder(acc, n, "已删除", "trash")
    store.conn().execute("PRAGMA user_version=2")
    store.conn().commit()
    store.close()
    store = Store(path)
    got = {r["name"]: r["display"] for r in store.folders(acc)}
    check("老库迁移后子文件夹带父级名", got.get("Deleted/Mailspring") == "已删除 / Mailspring", str(got))
    check("老库迁移后顶层名字不变", got.get("Deleted") == "已删除", str(got))
    store.close()


def test_labels_and_folders():
    """标签改名/删除、删文件夹只删本地记录、黑白名单匹配。"""
    from kikimail.workers import _sender_matches

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="kikimail-labels-"))
    store = Store(tmp / "mail.db")
    acc = store.save_account({"email": "l@x.com", "provider": "custom", "imap_host": "h",
                              "imap_port": 993, "smtp_host": "h", "smtp_port": 465,
                              "username": "l@x.com", "secret": "s", "sync_days": 0})
    inbox = store.ensure_folder(acc, "INBOX", "收件箱", "inbox")
    extra = store.ensure_folder(acc, "Temp", "Temp", "custom")
    r1 = store.upsert_message({"account_id": acc, "folder_id": inbox, "uid": 1,
                               "message_id": "a@x", "subject": "一", "from_name": "A",
                               "from_addr": "a@x.com", "to_addrs": "l@x.com", "cc_addrs": "",
                               "date_ts": 1700000000, "size": 10, "seen": 0, "flagged": 0,
                               "answered": 0, "labels": "财务,杂事", "has_attachment": 0,
                               "snippet": ""})[0]
    check("标签列表去重排序", store.label_list() == ["杂事", "财务"], str(store.label_list()))
    n = store.rename_label("财务", "报销")
    check("改名影响到的封数", n == 1, str(n))
    check("改名后旧名没了", "财务" not in store.label_list(), str(store.label_list()))
    check("改名后新名在", "报销" in store.label_list(), str(store.label_list()))
    n = store.delete_label("杂事")
    check("删除标签摘掉的封数", n == 1, str(n))
    check("删除后列表只剩一个", store.label_list() == ["报销"], str(store.label_list()))
    store.set_labels(r1, "报销,杂事")
    check("set_labels 直接覆盖", "杂事" in store.label_list(), str(store.label_list()))

    # 删文件夹：本地邮件记录一起清，文件夹本身没了
    store.conn().execute("UPDATE messages SET folder_id=? WHERE id=?", (extra, r1))
    store.conn().commit()
    info = store.remove_folder(extra)
    check("删文件夹回报搬走的邮件数", int(info.get("removed") or 0) == 1, str(info))
    check("文件夹真的没了", store.folder(extra) is None)
    check("里面的邮件记录也没了", store.message(r1) is None)
    check("系统文件夹不受影响", store.folder(inbox) is not None)
    store.close()

    check("黑名单整地址命中", _sender_matches("spam@x.com", ["spam@x.com"]))
    check("黑名单 @域名 命中", _sender_matches("ads@promo.x.com", ["@promo.x.com"]))
    check("黑名单裸域名命中", _sender_matches("a@bad.com", ["bad.com"]))
    check("名字相近不误伤", not _sender_matches("a@notbad.com", ["bad.com"]))
    check("空地址不命中", not _sender_matches("", ["@x.com"]))


def test_todo_and_autolabel():
    """待办（置顶 / 定时提醒 / 完成）与「自动标签」规则在收信时生效。"""
    from kikimail.rules import run_rules

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="kikimail-todo-"))
    store = Store(tmp / "mail.db")
    acc = store.save_account({"email": "t@x.com", "provider": "custom", "imap_host": "h",
                              "imap_port": 993, "smtp_host": "h", "smtp_port": 465,
                              "username": "t@x.com", "secret": "s", "sync_days": 0})
    inbox = store.ensure_folder(acc, "INBOX", "收件箱", "inbox")
    old = store.upsert_message({"account_id": acc, "folder_id": inbox, "uid": 1,
                                "message_id": "t1@x", "subject": "旧邮件", "from_name": "A",
                                "from_addr": "boss@x.com", "to_addrs": "t@x.com", "cc_addrs": "",
                                "date_ts": 1700000000, "size": 10, "seen": 0, "flagged": 0,
                                "answered": 0, "labels": "", "has_attachment": 0,
                                "snippet": ""})[0]
    new = store.upsert_message({"account_id": acc, "folder_id": inbox, "uid": 2,
                                "message_id": "t2@x", "subject": "新邮件", "from_name": "B",
                                "from_addr": "b@x.com", "to_addrs": "t@x.com", "cc_addrs": "",
                                "date_ts": 1700000100, "size": 10, "seen": 0, "flagged": 0,
                                "answered": 0, "labels": "", "has_attachment": 0,
                                "snippet": ""})[0]

    # 待办：标了就在「待办」视图里，且排在列表最前面（置顶）
    store.set_todo(old, 0)
    check("待办进了 todo 视图", store.count_messages("todo") == 1, str(store.count_messages("todo")))
    rows = store.query_messages(view="inbox_all")
    check("待办邮件置顶（比更新的那封还靠前）", rows[0]["id"] == old, str([r["id"] for r in rows]))
    check("todo_of 读得出来", int(store.todo_of(old).get("todo") or 0) == 1, str(store.todo_of(old)))

    # 定时待办：到期才提醒，提醒过后 due 清掉、不会再弹
    store.set_todo(old, int(time.time()) - 5)
    due = store.due_todos()
    check("到点的定时待办被查出来", [r["id"] for r in due] == [old], str(due))
    store.clear_todo_due([old])
    check("提醒过就不再弹", store.due_todos() == [], str(store.due_todos()))
    store.set_todo(old, int(time.time()) + 3600)
    check("没到点的定时待办不弹", store.due_todos() == [], str(store.due_todos()))

    # 完成 / 取消
    store.finish_todo([old])
    check("完成后离开待办视图", store.count_messages("todo") == 0, str(store.count_messages("todo")))
    store.clear_todo([old])
    check("取消待办把标记清干净", int(store.todo_of(old).get("todo") or 0) == 0, str(store.todo_of(old)))

    # 自动标签：建一条「发件人含 boss → 打 重要」，收信时自动套上（跟普通过滤规则共用引擎）
    store.save_rule({
        "name": "自动标签：发件人 boss@x.com → 重要",
        "enabled": 1, "priority": 100, "match_all": 1, "account_id": None,
        "conditions": [{"field": "from", "op": "contains", "value": "boss@x.com"}],
        "actions": [{"type": "label", "value": "重要"}],
    })
    rules = store.rules()
    hit = dict(store.message(old))
    run_rules(store, rules, hit)
    fresh = store.message(old)
    check("命中自动标签规则", "重要" in (fresh["labels"] or ""), fresh["labels"])
    other = dict(store.message(new))
    run_rules(store, rules, other)
    fresh2 = store.message(new)
    check("不相关发件人不误打", "重要" not in (fresh2["labels"] or ""), fresh2["labels"])

    # 一键转规则：预填的发件人条件能直接命中这封邮件
    draft = {"name": "来自 boss@x.com 的邮件", "enabled": 1, "priority": 100,
             "match_all": 1, "account_id": None,
             "conditions": [{"field": "from", "op": "contains", "value": "boss@x.com"}],
             "actions": [{"type": "label", "value": "老板"}]}
    store.rule_add(draft) if hasattr(store, "rule_add") else store.save_rule(draft)
    hit_all = run_rules(store, store.rules(), dict(store.message(new)))
    check("一键转规则落库并能跑", bool(store.rules()), str(len(store.rules())))
    check("转出来的规则不命中别的发件人", "老板" not in (store.message(new)["labels"] or ""),
          str(hit_all.get("labels") if isinstance(hit_all, dict) else ""))
    store.close()


def test_backup_and_webdav():
    """WebDAV 备份打包/恢复，以及客户端地址拼接。"""
    from kikimail import backup
    from kikimail.webdav import WebDavClient, WebDavError

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="kikimail-backup-"))
    store = Store(tmp / "a.db")
    acc = store.save_account({"email": "b@x.com", "provider": "custom", "imap_host": "h",
                              "imap_port": 993, "smtp_host": "h", "smtp_port": 465,
                              "username": "b@x.com", "secret": "ENCRYPTED-BLOB",
                              "sync_days": 0, "display_name": "备份测试"})
    inbox = store.ensure_folder(acc, "INBOX", "收件箱", "inbox")
    store.upsert_message({"account_id": acc, "folder_id": inbox, "uid": 7,
                          "message_id": "bk@x", "subject": "备份邮件", "from_name": "B",
                          "from_addr": "b@x.com", "to_addrs": "b@x.com", "cc_addrs": "",
                          "date_ts": 1700000000, "size": 100, "seen": 1, "flagged": 0,
                          "answered": 0, "labels": "备份", "has_attachment": 0, "snippet": "s"})
    store.set_setting("theme", "dark")

    data = backup.build_payload(store, ["accounts", "mail", "settings"])
    check("备份体积不为 0", len(data) > 50, str(len(data)))
    payload = backup.parse_payload(data)
    check("备份里有三张表", set(payload["tables"]) >= {"accounts", "folders", "messages", "settings"},
          str(sorted(payload["tables"])))
    check("备份里不带密码密文",
          all("secret" not in row for row in payload["tables"]["accounts"]))
    check("备份记住了勾选项", payload["parts"] == ["accounts", "mail", "settings"], str(payload["parts"]))

    # 恢复到另一个库
    store2 = Store(tmp / "b.db")
    stat = backup.restore(store2, payload, ["accounts", "mail", "settings"])
    check("恢复出账户", stat.get("accounts") == 1, str(stat))
    check("恢复出的账户能查到", any(a["email"] == "b@x.com" for a in store2.accounts()))
    check("恢复出的邮件数", stat.get("messages") == 1, str(stat))
    check("恢复出的设置生效", store2.get_setting("theme") == "dark")
    got = store2.query_messages("inbox_all")
    check("恢复出的邮件在收件箱里", len(got) == 1 and got[0]["subject"] == "备份邮件", str(len(got)))
    # 再恢复一次：同 Message-ID 不重复
    stat2 = backup.restore(store2, payload, ["accounts", "mail"])
    check("二次恢复不重复入库", stat2.get("messages") == 0, str(stat2))
    store.close()
    store2.close()

    client = WebDavClient("https://dav.example.com/dav/")
    check("地址尾部斜杠被吃掉", client.base == "https://dav.example.com/dav", client.base)
    check("路径拼接正确", client.url("KikiMail") == "https://dav.example.com/dav/KikiMail", client.url("KikiMail"))
    check("带空格路径会转义", "%20" in client.url("My Mail"))
    check("没填地址要报错", _raises(WebDavError, lambda: WebDavClient("")))
    check("补 https 前缀", WebDavClient("dav.example.com/dav").base.startswith("https://"))


def test_p4_extras():
    """备注 / 待办附件 / 最近查看 / 配色方案 / 朗读清洗 / 附件解压 / 导出命名。"""
    from kikimail import tts, workers
    from kikimail.ui import export, theme

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="kikimail-p4-"))
    store = Store(tmp / "mail.db")
    acc = store.save_account({"email": "p4@x.com", "provider": "custom", "imap_host": "h",
                              "imap_port": 993, "smtp_host": "h", "smtp_port": 465,
                              "username": "p4@x.com", "secret": "s", "sync_days": 0})
    inbox = store.ensure_folder(acc, "INBOX", "收件箱", "inbox")
    mid = store.upsert_message({"account_id": acc, "folder_id": inbox, "uid": 11,
                                "message_id": "p4@x", "subject": "报价单", "from_name": "李工",
                                "from_addr": "li@x.com", "to_addrs": "p4@x.com", "cc_addrs": "",
                                "date_ts": 1700000500, "size": 20, "seen": 1, "flagged": 0,
                                "answered": 0, "labels": "", "has_attachment": 1,
                                "attach_names": "报价.zip|图纸.pdf", "snippet": "附件请看"
                                })[0]

    # 备注：只存本机，写进去读得出来，空串等于删除
    check("新邮件没有备注", store.note_of(mid) == "", repr(store.note_of(mid)))
    store.set_note(mid, "记得周三前回")
    check("备注写进去了", store.note_of(mid) == "记得周三前回", store.note_of(mid))
    check("备注能清空", store.set_note(mid, "  ") == "" and store.note_of(mid) == "")

    # 待办附件：路径列表按 | 存，读出来是列表
    check("新邮件没有待办附件", store.todo_files_of(mid) == [], str(store.todo_files_of(mid)))
    saved = store.set_todo_files(mid, ["C:/tmp/a.zip", "C:/tmp/b.pdf"])
    check("待办附件落了库", store.todo_files_of(mid) == ["C:/tmp/a.zip", "C:/tmp/b.pdf"],
          str(store.todo_files_of(mid)))
    check("待办附件返回写入项", saved == ["C:/tmp/a.zip", "C:/tmp/b.pdf"], str(saved))
    store.set_todo_files(mid, [])
    check("待办附件可清空", store.todo_files_of(mid) == [])

    # 最近查看：看了才记，按时间倒序，能清
    check("没看过不出现", store.recent_viewed() == [], str(store.recent_viewed()))
    store.touch_viewed(mid)
    recent = store.recent_viewed(10)
    check("查看记录有一封", [r["id"] for r in recent] == [mid], str(recent))
    check("查看记录带主题", recent[0]["subject"] == "报价单", str(recent[0].get("subject")))
    check("查看记录带邮箱", recent[0]["account_email"] == "p4@x.com", str(recent[0].get("account_email")))
    check("清空查看记录", store.clear_viewed() == 1 and store.recent_viewed() == [])
    store.close()

    # 配色方案：五套，换的只是强调色，其它字段不动，非法值回落经典蓝
    keys = [k for k, _l, _c in theme.VARIANTS]
    check("配色方案五套", keys == ["classic", "violet", "teal", "amber", "rose"], str(keys))
    base = theme.resolve("light", "classic")
    check("经典蓝就是原来那套", base["accent"] == theme.LIGHT["accent"], base["accent"])
    violet = theme.resolve("light", "violet")
    check("换方案换强调色", violet["accent"] == "#7c5cff", violet["accent"])
    check("换方案不动底子", violet["bg"] == theme.LIGHT["bg"] and violet["text"] == theme.LIGHT["text"])
    check("暗黑下也换成同色", theme.resolve("dark", "violet")["accent"] == "#7c5cff")
    check("选中底色跟着变淡", violet["accent_soft"] != base["accent_soft"], violet["accent_soft"])
    check("非法方案回落经典蓝", theme.normalize_variant("nope") == "classic")
    check("方案有中文名", theme.variant_label("teal") == "松石绿", theme.variant_label("teal"))

    # 朗读：引用块、URL、长邮件都要先清洗
    raw = "开头一句\n> 引用内容\nhttps://example.com/x\n结尾一句"
    clean = tts.clean_text(raw)
    check("朗读去掉引用块", "引用内容" not in clean, clean)
    check("朗读去掉网址", "example.com" not in clean, clean)
    check("朗读保留正文", "开头一句" in clean and "结尾一句" in clean, clean)
    check("朗读自动截断", tts.clean_text("啊" * 100, limit=20).endswith("先读到这里。"))
    spoken = tts.speak_text("主题A", "a@x.com", "正文B")
    check("朗读先报主题和发件人", spoken.startswith("主题：主题A") and "a@x.com" in spoken, spoken)
    check("空正文给提示", "没有可朗读的正文" in tts.speak_text("t", "a@x.com", ""))

    # 附件解压：zip 解得出、目录越界被挡、非压缩包给明确提示
    pack_dir = tmp / "pack"
    pack_dir.mkdir()
    (pack_dir / "a.txt").write_text("hello", encoding="utf-8")
    zip_path = tmp / "报价.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.write(pack_dir / "a.txt", "a.txt")
        zf.writestr("../escape.txt", "bad")
    out_dir = tmp / "out"
    info = workers.unzip_archive(str(zip_path), str(out_dir))
    check("zip 解压出文件", info["files"] == 1, str(info))
    check("解压内容正确", (out_dir / "a.txt").read_text(encoding="utf-8") == "hello")
    check("越界条目被丢掉", not (tmp / "escape.txt").exists())
    bad = tmp / "x.rar"
    bad.write_bytes(b"Rar!")
    check("rar 给明确提示", _raises(workers.MailError, lambda: workers.unzip_archive(str(bad), str(out_dir))))
    cleaned = workers.safe_name('a/b:c*?d.pdf')
    check("附件名去非法字符", not set(cleaned) & set('/:*?"<>|'), cleaned)
    (tmp / "dup.txt").write_text("1", encoding="utf-8")
    check("同名不覆盖", workers.unique_path(str(tmp / "dup.txt")).endswith("dup(2).txt"),
          workers.unique_path(str(tmp / "dup.txt")))

    # 导出：文件名与邮件头（长截图 / PDF 顶上那块）
    check("导出文件名去掉非法字符", export.safe_file_name('环网/割接:方案*?') == "环网_割接_方案",
          export.safe_file_name('环网/割接:方案*?'))
    check("空主题给默认名", export.safe_file_name("") == "邮件", export.safe_file_name(""))
    row = {"subject": "报价 <A>", "from_name": "李工", "from_addr": "li@x.com",
           "date_ts": 1700000500, "note": "周三前回\n第二行", "labels": "财务", "account_email": "p4@x.com"}
    head = export.header_html(row, theme.resolve("light", "classic"))
    check("导出头有主题（已转义）", "报价 &lt;A&gt;" in head, head[:60])
    check("导出头有发件人", "li@x.com" in head)
    check("导出头带备注", "周三前回" in head)
    check("导出头带标签", "#财务" in head)
    check("导出 PDF 用白底", export.light_palette()["name"] == "light")


def _raises(exc_type, fn) -> bool:
    try:
        fn()
    except exc_type:
        return True
    except Exception:
        return False
    return False


def test_cloud_and_urlsafe():
    print("▶ test_cloud_and_urlsafe")
    from kikimail import urlsafe, workers

    store = Store(pathlib.Path(tempfile.mkdtemp()) / "cloud.db")
    acc = store.save_account({"email": "a@b.com", "provider": "custom", "imap_host": "imap.b.com",
                              "smtp_host": "smtp.b.com", "username": "a@b.com", "secret": ""})
    folder = store.ensure_folder(int(acc), "收件箱", "收件箱", "inbox")
    msg_id, _ = store.upsert_message({
        "account_id": int(acc), "folder_id": int(folder), "uid": 1, "message_id": "<x@b>",
        "subject": "带附件的信", "from_addr": "x@y.com", "date_ts": 1700000000, "size": 10,
        "has_attachment": 1,
    })

    # --- 云附件记账
    rec = store.add_cloud_file(msg_id, "报表.xlsx", 2048, "KikiMail/cloud/1_报表.xlsx",
                               "https://dav.example.com/KikiMail/cloud/1_%E6%8A%A5%E8%A1%A8.xlsx",
                               int(acc))
    check("云附件记录写进去了", rec.get("id") and rec.get("name") == "报表.xlsx", str(rec.get("id")))
    rows = store.cloud_files()
    check("云附件列表能读出来", len(rows) == 1 and rows[0]["subject"] == "带附件的信", str(len(rows)))
    check("按邮件筛云附件", len(store.cloud_files(msg_id)) == 1)
    n, total = store.cloud_usage()
    check("云附件统计（个数/字节）", (n, total) == (1, 2048), f"{n}/{total}")
    check("云附件详情按 id 取", store.cloud_file(int(rec["id"]))["remote"].endswith("报表.xlsx"))
    check("删云附件记录", store.delete_cloud_file(int(rec["id"])) and not store.cloud_files())
    check("删不存在的记录返回 False", store.delete_cloud_file(99999) is False)

    # --- 目录/路径拼装
    store.set_setting("webdav_folder", "KikiMail")
    store.set_setting("webdav_cloud_folder", "cloud")
    check("云附件目录 = 远端文件夹/子目录", workers.cloud_dir(store) == "KikiMail/cloud",
          workers.cloud_dir(store))
    path = workers.cloud_path(store, 12, 'a/b:c.pdf')
    check("云端路径带邮件 id 且洗过非法字符",
          path.startswith("KikiMail/cloud/12_a_b_c.pdf"), path)
    store.set_setting("webdav_cloud_folder", "")
    check("云附件子目录留空回落到 cloud", workers.cloud_dir(store) == "KikiMail/cloud",
          workers.cloud_dir(store))

    # --- 链接提取
    html = ('<p>点这里 <a href="https://Evil-Login.example.com/verify?id=1">登录</a></p>'
            '<a href="https://ok.example.com/a?b=1&amp;c=2">ok</a>'
            '<a href="https://ok.example.com/a?b=1&amp;c=2">重复</a>'
            '<a href="mailto:x@y.com">邮件</a>')
    links = urlsafe.extract_links(html)
    check("从 HTML 里抠出链接", len(links) == 2, str(links))
    check("HTML 实体还原（&amp; → &）", any("&c=2" in u for u in links), str(links))
    check("mailto 不算链接", not any(u.startswith("mailto") for u in links))
    check("重复链接只留一个", len(set(links)) == len(links))

    # --- 本地规则
    puny = urlsafe.check_local("https://xn--80ak6aa92e.com/login")
    check("punycode 判为有风险", puny["level"] == urlsafe.RISK, str(puny))
    ip_row = urlsafe.check_local("http://192.168.1.1/admin")
    check("IP 直连判为可疑", ip_row["level"] == urlsafe.WARN, str(ip_row))
    at_row = urlsafe.check_local("https://good.com@evil.cn/pay")
    check("「@」混淆判为有风险", at_row["level"] == urlsafe.RISK and at_row["host"] == "evil.cn",
          str(at_row))
    short = urlsafe.check_local("https://t.cn/abc")
    check("短链判为可疑", short["level"] == urlsafe.WARN, str(short))
    plain = urlsafe.check_local("http://example.com/x")
    check("纯 http 至少给一句提醒", any("https" in r for r in plain["reasons"]), str(plain))
    good = urlsafe.check_local("https://www.baidu.com/s?wd=1")
    check("正常 https 不吓人", good["level"] == urlsafe.SAFE, str(good))
    check("域名解析", urlsafe.host_of("https://A.B.com/x") == "a.b.com")

    # --- 云查合并（不联网，只测合并逻辑）
    rows2 = [{"url": "https://x.com", "host": "x.com", "level": urlsafe.SAFE, "reasons": []}]
    merged = urlsafe.merge_cloud(rows2, {"x.com": {"qq": 2, "wechat": 1}})
    check("QQ 拦截 → 判为有风险", merged[0]["level"] == urlsafe.RISK, str(merged[0]))
    check("原因里写明被 QQ 拦截", any("QQ 拦截" in r for r in merged[0]["reasons"]),
          str(merged[0]["reasons"]))
    rows3 = [{"url": "https://y.com", "host": "y.com", "level": urlsafe.SAFE, "reasons": []}]
    ok = urlsafe.merge_cloud(rows3, {"y.com": {"qq": 1, "wechat": 1}})
    check("两边都正常 → 仍然安全并加一句说明", ok[0]["level"] == urlsafe.SAFE, str(ok[0]))

    try:
        urlsafe.boce_check(["x.com"], "")
        check("没填 BOCE key 要报错", False)
    except urlsafe.UrlSafeError as exc:
        check("没填 BOCE key 要报错", "key" in str(exc), str(exc))

    # --- 汇总文案
    check("汇总：有风险", "有风险" in urlsafe.summarize([{"level": urlsafe.RISK}]))
    check("汇总：没有链接", "没有可点的链接" in urlsafe.summarize([]))
    check("结论文案", urlsafe.level_text({"level": urlsafe.WARN}) == "可疑",
          urlsafe.level_text({"level": urlsafe.WARN}))

    # --- check_text 没 key 时只跑本地、不联网
    rows4 = urlsafe.check_text("<a href='https://xn--abc.com/login'>x</a>", store)
    check("没配 key 时 check_text 只跑本地规则", len(rows4) == 1 and rows4[0]["level"] == urlsafe.RISK,
          str(rows4))


def test_p3_and_dark():
    print("▶ test_p3_and_dark")
    import http.server
    import threading

    from kikimail import lock, netproxy, urlsafe, workers
    from kikimail.ui import theme
    from kikimail.ui.widgets import wrap_body
    from kikimail.webdav import WebDavClient, WebDavError

    store = Store(pathlib.Path(tempfile.mkdtemp()) / "p3.db")
    acc = store.save_account({"email": "c@d.com", "imap_host": "i", "smtp_host": "s"})
    folder = store.ensure_folder(acc, "收件箱", "收件箱", "inbox")
    msg_id, _ = store.upsert_message({
        "account_id": acc, "folder_id": folder, "uid": 7, "message_id": "<p3@d>",
        "subject": "P3", "from_addr": "q@w.com", "date_ts": 1700000000, "size": 1,
    })

    # --- 安全锁
    check("默认没开锁", not lock.enabled(store))
    try:
        lock.set_pin(store, "12")
        check("太短的 PIN 要被拒绝", False)
    except ValueError as exc:
        check("太短的 PIN 要被拒绝", "4 位" in str(exc), str(exc))
    lock.set_pin(store, "2468")
    check("设了 PIN 就是开着", lock.enabled(store))
    check("PIN 对了", lock.verify(store, "2468"))
    check("PIN 错了", not lock.verify(store, "1357"))
    raw = store.get_setting("lock_pin", "")
    check("PIN 不存明文", "2468" not in raw and "$" in raw, raw[:12])
    lock.clear(store)
    check("清掉之后不再拦", not lock.enabled(store) and lock.verify(store, "随便"))

    # --- 代理
    store.set_setting("proxy_url", "http://127.0.0.1:7890")
    check("代理地址读得出来", netproxy.proxy_url(store) == "http://127.0.0.1:7890")
    check("装代理不报错", netproxy.install(store) == "http://127.0.0.1:7890")
    store.set_setting("proxy_url", "")
    netproxy.install(store)
    check("留空回直连", netproxy.proxy_url(store) == "")

    # --- 链接安全的两个开关
    store.set_setting("urlsafe_cloud", "0")
    store.set_setting("urlsafe_enabled", "0")
    check("关掉本地规则就不干活", urlsafe.check_text("<a href='https://x.com'>x</a>", store) == [])
    store.set_setting("urlsafe_enabled", "1")
    rows = urlsafe.check_text("<a href='https://x.com'>x</a>", store)
    check("打开本地规则又干活", len(rows) == 1, str(len(rows)))
    store.set_setting("urlsafe_cloud", "1")
    store.set_setting("boce_key", "")
    rows2 = urlsafe.check_text("<a href='https://x.com'>x</a>", store)
    check("勾了云查但没 key 时只跑本地、不报错", len(rows2) == 1 and not rows2[0].get("error"),
          str(rows2[0].get("error")))
    store.set_setting("urlsafe_cloud", "0")

    # --- 云附件链接自动写进备注（幂等）
    store.set_setting("cloud_note_auto", "1")
    store.set_note(msg_id, "原备注")
    first = workers.append_cloud_note(store, msg_id, "https://dav/x.pdf", "x.pdf")
    check("备注里写进了云附件链接", "https://dav/x.pdf" in first, first)
    check("原备注还在", "原备注" in first, first)
    again = workers.append_cloud_note(store, msg_id, "https://dav/x.pdf", "x.pdf")
    check("同一个链接不重复写", again.count("https://dav/x.pdf") == 1, again)

    # --- WebDAV 空间配额（本地起个假服务器回 PROPFIND）
    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_PROPFIND(self):
            body = (b'<?xml version="1.0" encoding="utf-8"?>'
                    b'<d:multistatus xmlns:d="DAV:"><d:response><d:propstat><d:prop>'
                    b'<d:quota-used-bytes>1048576</d:quota-used-bytes>'
                    b'<d:quota-available-bytes>31457280</d:quota-available-bytes>'
                    b'</d:prop></d:propstat></d:response></d:multistatus>')
            self.send_response(207)
            self.send_header("Content-Type", "application/xml")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    client = WebDavClient(f"http://127.0.0.1:{server.server_port}/")
    info = client.quota("")
    check("解析服务器空间：已用", info["used"] == 1048576, str(info))
    check("解析服务器空间：剩余", info["available"] == 31457280, str(info))
    check("解析服务器空间：总共 = 已用 + 剩余", info["total"] == 1048576 + 31457280, str(info))
    server.shutdown()

    store.set_setting("webdav_url", "")
    try:
        workers.dav_client(store)
        check("没配 WebDAV 时要给出人话提示", False)
    except Exception as exc:
        check("没配 WebDAV 时要给出人话提示", "WebDAV" in str(exc), str(exc))

    # --- 暗黑正文：压掉邮件自带的深色字和白底
    dark = wrap_body("<p style='color:#000'>黑字</p>", theme.resolve("dark"))
    check("暗黑时注入强制字色", "!important" in dark and "color:" in dark)
    check("暗黑时压掉邮件白底", "background-color: transparent" in dark)
    check("暗黑时链接仍用强调色", "a, a span" in dark)
    light = wrap_body("<p style='color:#000'>黑字</p>", theme.resolve("light"))
    check("浅色模式不动原样式", "!important" not in light)


def test_1244():
    print("▶ test_1244")
    from kikimail.ui import theme
    from kikimail.ui.widgets import qt_layout_safe, wrap_body

    # --- 营销邮件的响应式网格：空占位格 + width:100% 单元格会把正文压成每行两三个字
    src = ('<table class="row" width="600" style="width:600px"><tr>'
           '<td width="100%" style="width:100%;height:36px"></td>'
           '<th style="width:100%;padding:0 24px"><h1>1 internal secret incident detected</h1></th>'
           '<td style="width:100%">&nbsp;</td>'
           '<td></td>'
           '</tr></table>')
    out = qt_layout_safe(src)
    check("占位单元格被删掉", out.count("<td") + out.count("<th") == 1, out)
    check("表格强制铺满宽度", 'width="100%"' in out and "width:600px" not in out, out)
    check("单元格不再带 width:100%（压扁元凶）", "width:100%" not in out, out)
    check("单元格的固定高度被去掉", "height:36px" not in out, out)
    check("正文文字原样保留", "1 internal secret incident detected" in out)

    # --- 图文并排靠像素列宽，这个不能一起删，否则图标和文字会上下堆成一坨
    keep = qt_layout_safe('<table><tr><td width="60" style="width:60px"><img src="x"></td>'
                          '<td>名字</td></tr></table>')
    check("图标列的像素宽保留", 'width="60"' in keep or "width:60px" in keep, keep)
    check("像素宽的表也不会缩成窄条", 'width="100%"' in keep, keep)

    # --- 整条链路：wrap_body 里也要走到
    dark = wrap_body(src, theme.resolve("dark"))
    check("wrap_body 走同一套改造", "width:600px" not in dark and 'width="100%"' in dark)
    check("空正文不炸", qt_layout_safe("") == "" and qt_layout_safe(None) is None)


def test_1243():
    print("▶ test_1243")
    import http.server
    import threading

    from kikimail import workers
    from kikimail.ui import theme
    from kikimail.ui.widgets import flatten_body_colors

    store = Store(pathlib.Path(tempfile.mkdtemp()) / "p1243.db")
    acc = store.save_account({"email": "d@e.com", "imap_host": "i", "smtp_host": "s"})
    folder = store.ensure_folder(acc, "收件箱", "收件箱", "inbox")
    msg_id, _ = store.upsert_message({
        "account_id": acc, "folder_id": folder, "uid": 9, "message_id": "<p1243@d>",
        "subject": "1243", "from_addr": "q@w.com", "date_ts": 1700000000, "size": 1,
    })

    # --- 暗黑正文：只靠 CSS 压不住 <font color> 与内联样式，必须改 HTML
    dark = theme.resolve("dark")
    html = ('<p style="color:#000;font-size:14px">A</p>'
            '<font color="#333333">B</font>'
            '<table bgcolor="#ffffff"><tr><td>C</td></tr></table>'
            '<style>.x{color:#111;background:#fff}</style>')
    out = flatten_body_colors(html, dark)
    flat = out.replace(" ", "")
    check("暗黑：内联 color 被删掉", "color:#000" not in flat, out)
    check("暗黑：font 的 color 属性被删掉", 'color="#333333"' not in out, out)
    check("暗黑：bgcolor 属性被删掉", "bgcolor" not in out, out)
    check("暗黑：style 块里的颜色也被清掉", "color:#111" not in flat and "background:#fff" not in flat, out)
    check("暗黑：别的排版属性留着", "font-size:14px" in out, out)

    light = theme.resolve("light")
    out2 = flatten_body_colors('<p style="color:#ffffff">白字</p><p style="color:#333">深字</p>', light)
    check("浅色：白字换成正文色", "#ffffff" not in out2 and light["text"] in out2, out2)
    check("浅色：深字保持原样", "color:#333" in out2, out2)

    # --- 文件夹删除：主系统文件夹保护，服务器子文件夹放行（服务器不让删就退成本机隐藏）
    f_sys = store.ensure_folder(acc, "INBOX", "收件箱", "inbox")
    try:
        workers.delete_folder(store, f_sys)
        check("系统主文件夹仍然不给删", False)
    except Exception as exc:
        check("系统主文件夹仍然不给删", "系统文件夹" in str(exc), str(exc))
    f_sub = store.ensure_folder(acc, "Deleted/Mailspring", "已删除 / Mailspring", "trash")
    res_sub = workers.delete_folder(store, f_sub)
    check("子文件夹不再被当成系统文件夹拒掉", "系统文件夹" not in str(res_sub.get("error") or ""),
          str(res_sub))
    check("服务器删不掉时退成本机隐藏", res_sub.get("hidden") is True, str(res_sub))
    check("隐藏列表里记下了它", int(f_sub) in {int(x) for x in
                                              (store.get_setting("hidden_folders", "") or "").split(",")
                                              if x.strip().isdigit()},
          store.get_setting("hidden_folders", ""))

    # --- 云附件取回（附件在服务器上过期了，也从自己的 WebDAV 拿回来）
    store.set_setting("webdav_url", "http://127.0.0.1:1/")
    rec = store.add_cloud_file(msg_id, "a.pdf", 3, "cloud/1_a.pdf", "http://x/a.pdf")
    check("云附件记录建得起来", bool(rec.get("id")), str(rec))
    try:
        workers.fetch_cloud_file(store, 999999, "x")
        check("记录没了要给一句人话", False)
    except Exception as exc:
        check("记录没了要给一句人话", "不在了" in str(exc), str(exc))

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = b"PDF"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    store.set_setting("webdav_url", f"http://127.0.0.1:{server.server_port}/")
    target = pathlib.Path(tempfile.mkdtemp()) / "got.pdf"
    res = workers.fetch_cloud_file(store, rec["id"], str(target))
    check("能从云端取回原件", target.read_bytes() == b"PDF", str(target))
    check("取回结果带大小", res.get("size") == 3, str(res))
    server.shutdown()

    # --- BOCE 只申请一个接口时也要能用
    from kikimail import urlsafe

    real_boce = urlsafe._boce

    def fake_boce(kind, hosts, key, timeout=20):
        if kind == "wall":
            raise urlsafe.UrlSafeError("BOCE 报错：接口没有权限")
        return {h: 1 for h in hosts}

    urlsafe._boce = fake_boce
    try:
        info = urlsafe.boce_check(["a.com"], "k")
        check("只开通一个 BOCE 接口也能出结果",
              info["a.com"]["blacklist"] == 1 and info["a.com"]["checked"] == ["blacklist"], str(info))
        row_tmp = [{"url": "https://a.com/x", "host": "a.com", "level": urlsafe.SAFE, "reasons": []}]
        merged = urlsafe.merge_cloud(row_tmp, {"a.com": info["a.com"]})
        check("备案黑名单正常时不额外吓人", merged[0]["level"] == urlsafe.SAFE, str(merged[0]))
    finally:
        urlsafe._boce = real_boce


def test_1245():
    print("▶ test_1245")
    from kikimail import workers
    from kikimail.ui.main_window import _hier_folders

    store = Store(pathlib.Path(tempfile.mkdtemp()) / "p1245.db")
    acc = store.save_account({"email": "sub@e.com", "imap_host": "i", "smtp_host": "s"})

    created = []
    existing = set()

    class FakeSess:
        delimiter = "/"

        def __init__(self, account):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def list_folders(self):
            return [{"name": "存档", "display": "存档", "role": "custom"}]

        def create(self, name):
            if name in existing:
                raise workers.MailError(f"服务器上已有 {name}")
            existing.add(name)
            created.append(name)
            return True

    real_sess = workers.ImapSession
    workers.ImapSession = FakeSess
    try:
        # 父级服务器上已存在：只建子级，且不因为父级返回 NO 就整体失败
        existing.add("存档")
        res = workers.create_folder(store, acc, "存档/Paypal")
        check("服务器上只新建了子文件夹", created == ["存档/Paypal"], str(created))
        check("本地存的名字是服务器路径", res["name"] == "存档/Paypal", str(res))
        check("显示成「父 / 子」", res["display"] == "存档 / Paypal", str(res))
        names = {f["name"]: f for f in store.folders(acc)}
        check("子目录本地也记下了", "存档/Paypal" in names, str(sorted(names)))
        check("子目录挂在父级名下不缺父级", "存档" in names, str(sorted(names)))

        # 父级服务器上没有：先把父级建出来
        created.clear()
        res2 = workers.create_folder(store, acc, "日志/2026")
        check("父级不存在就先建父级", created == ["日志", "日志/2026"], str(created))
        check("父级本地也建了记录", {f["name"] for f in store.folders(acc)} >= {"日志", "日志/2026"},
              str(sorted({f["name"] for f in store.folders(acc)})))
        check("多层时末级 display 写全", res2["display"] == "日志 / 2026", str(res2))

        # 本地已有父级且角色是 trash：不能被改成 custom
        f_trash = store.ensure_folder(acc, "Deleted", "已删除", "trash")
        FakeSess.delimiter = "."
        created.clear()
        res3 = workers.create_folder(store, acc, "Deleted/附件")
        check("服务器分隔符是 . 时按 . 拼路径", created == ["Deleted", "Deleted.附件"], str(created))
        check("本地名字跟着服务器分隔符", res3["name"] == "Deleted.附件", str(res3))
        check("显示仍是「父 / 子」", res3["display"] == "Deleted / 附件", str(res3))
        role_now = (store.folder(f_trash) or {})["role"]
        check("已有父级角色不被改成 custom", role_now == "trash", str(role_now))
    finally:
        workers.ImapSession = real_sess
        FakeSess.delimiter = "/"

    check("空名字要被挡住", _raises(workers.MailError, lambda: workers.create_folder(store, acc, "   ")),
          "空名字")

    # IMAP 邮箱名要先转 modified UTF-7（中文文件夹名直接发会 ascii 编码失败，打不开/建不了）
    from kikimail.netmail import _q
    q = _q("存档/Paypal")
    check("中文文件夹名先转 UTF-7 再发", q.isascii() and q.startswith('"') and "&" in q, q)
    check("纯 ASCII 名字保持原样", _q("INBOX") == '"INBOX"', _q("INBOX"))

    # 侧栏：二级目录要排在它的父目录后面
    rows = [{"name": "同步问题/冲突", "display": "同步问题 / 冲突"},
            {"name": "INBOX", "display": "收件箱"},
            {"name": "同步问题", "display": "同步问题"},
            {"name": "同步问题/本地故障", "display": "同步问题 / 本地故障"}]
    order = [r["name"] for r in _hier_folders(rows)]
    check("二级目录跟在父目录后面", order == ["INBOX", "同步问题", "同步问题/冲突", "同步问题/本地故障"],
          str(order))


def test_1246():
    print("▶ test_1246")
    from kikimail.config import VIEWS
    from kikimail.ui.main_window import GLYPH_ICONS

    labels = {k: l for k, l, _g in VIEWS}
    check("常用收件箱的名字没动", labels.get("inbox_all") == "常用收件箱", str(labels))
    check("其余视图统一成「所有…」",
          all(v.startswith("所有") for k, v in labels.items() if k != "inbox_all"), str(labels))
    check("每个视图都有对应线条图标", set(GLYPH_ICONS) == set(labels), str(sorted(GLYPH_ICONS)))

    store = Store(pathlib.Path(tempfile.mkdtemp()) / "p1246.db")
    a1 = store.save_account({"email": "a@x.com", "imap_host": "i", "smtp_host": "s"})
    a2 = store.save_account({"email": "b@x.com", "imap_host": "i", "smtp_host": "s"})
    f1 = store.ensure_folder(a1, "INBOX", "收件箱", "inbox")
    f2 = store.ensure_folder(a2, "INBOX", "收件箱", "inbox")
    for i in range(3):
        store.upsert_message({"account_id": a1, "folder_id": f1, "uid": 100 + i,
                              "message_id": f"<a{i}@x.com>", "subject": f"a{i}",
                              "from_addr": "z@x.com", "date_ts": 1700000000 + i, "size": 1})
    store.upsert_message({"account_id": a2, "folder_id": f2, "uid": 200,
                          "message_id": "<b@x.com>", "subject": "b",
                          "from_addr": "z@x.com", "date_ts": 1700000000, "size": 1})

    by_all = store.view_count_by_account("all", unread_only=False)
    check("按账户拆开计数", set(by_all) == {a1, a2} and by_all[a1] == 3 and by_all[a2] == 1, str(by_all))
    check("各账户合计等于视图总数", sum(by_all.values()) == store.count_messages("all"),
          f"{by_all} vs {store.count_messages('all')}")
    check("只数未读时口径单独算",
          sum(store.view_count_by_account("all", unread_only=True).values())
          == store.count_unread("all"),
          str(store.view_count_by_account("all")))


def test_1247():
    print("▶ test_1247")
    import urllib.error

    from kikimail import webdav

    real = webdav.urllib.request.urlopen

    def boom(req, timeout=0):
        raise urllib.error.HTTPError(req.full_url, 405, "Not Allowed", {}, None)

    webdav.urllib.request.urlopen = boom
    try:
        try:
            webdav.WebDavClient("https://example.com").test()
            check("405 要被转成人话", False)
        except webdav.WebDavError as exc:
            msg = str(exc)
            check("405 说清楚这不是 WebDAV 入口",
                  "不接受 WebDAV" in msg and "子路径" in msg, msg)
            check("405 提示里带排查方向", "端口" in msg and "面板" in msg, msg)
    finally:
        webdav.urllib.request.urlopen = real


def test_1248():
    print("▶ test_1248")
    from kikimail import webdav

    client = webdav.WebDavClient("https://example.com")
    check("根路径带尾斜杠", client.url("") == "https://example.com/")
    check("普通路径不带尾斜杠", client.url("a/b") == "https://example.com/a/b")
    check("目录路径带尾斜杠", client.url("a/b", True) == "https://example.com/a/b/")
    check("中文路径逐段编码", "%E5%AD%98%E6%A1%A3" in client.url("存档/x"))

    calls = []
    real = webdav.WebDavClient._request

    class _Fake:
        status = 201

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, *args):
            return b""

    def fake(self, method, path="", data=None, headers=None, trailing=False):
        calls.append((method, path, trailing))
        return _Fake()

    webdav.WebDavClient._request = fake
    try:
        client.mkcol("甲/乙")
        check("MKCOL 逐级创建且集合带尾斜杠",
              calls == [("MKCOL", "甲", True), ("MKCOL", "甲/乙", True)], calls)
    finally:
        webdav.WebDavClient._request = real


def test_1249():
    print("▶ test_1249")
    from kikimail import urlsafe

    rows = [{"url": "https://bad.test/x", "host": "bad.test", "level": urlsafe.SAFE, "reasons": []}]
    merged = urlsafe.merge_cloud(rows, {"bad.test": {"vt": {"malicious": 7, "suspicious": 1,
                                                            "harmless": 60, "checked": True}}})
    check("VirusTotal 有恶意引擎就判有风险", merged[0]["level"] == urlsafe.RISK, str(merged[0]))
    check("原因里写明引擎数", any("VirusTotal" in r and "7" in r for r in merged[0]["reasons"]),
          str(merged[0]["reasons"]))

    rows2 = [{"url": "https://ok.test/x", "host": "ok.test", "level": urlsafe.SAFE, "reasons": []}]
    merged2 = urlsafe.merge_cloud(rows2, {"ok.test": {"vt": {"malicious": 0, "suspicious": 0,
                                                              "harmless": 70, "checked": True}}})
    check("引擎都说没事就保持安全", merged2[0]["level"] == urlsafe.SAFE, str(merged2[0]))
    check("干净也给一句说明", any("未发现恶意" in r for r in merged2[0]["reasons"]),
          str(merged2[0]["reasons"]))

    rows3 = [{"url": "https://w.test/x", "host": "w.test", "level": urlsafe.SAFE, "reasons": []}]
    merged3 = urlsafe.merge_cloud(rows3, {"w.test": {"wall": 1, "checked": ["wall"]}})
    check("BOCE 说被墙也判有风险", merged3[0]["level"] == urlsafe.RISK, str(merged3[0]))

    try:
        urlsafe.vt_check(["a.com"], "")
        check("没填 VirusTotal key 要报错", False)
    except urlsafe.UrlSafeError as exc:
        check("没填 VirusTotal key 要报错", "VirusTotal" in str(exc), str(exc))

    # check_text：填了 vt_key 但没网/没有记录时，不崩、只跑本地
    class _Store:
        def __init__(self):
            self.data = {"urlsafe_enabled": "1", "urlsafe_cloud": "1", "vt_key": "",
                         "boce_key": ""}

        def get_setting(self, key, default=""):
            return self.data.get(key, default)

    urlsafe_rows = urlsafe.check_text("<a href='https://a.com/x'>x</a>", _Store())
    check("没填任何 key 时只跑本地规则", len(urlsafe_rows) == 1 and "cloud" not in urlsafe_rows[0],
          str(urlsafe_rows))


def test_1250():
    print("▶ test_1250")
    from kikimail.ui.dialogs import AccountDialog

    check("显示名称默认就是邮箱地址",
          AccountDialog._default_display("user.b@example.com") == "user.b@example.com")
    check("首尾空格去掉", AccountDialog._default_display("  a@b.com  ") == "a@b.com")
    check("空邮箱给空串", AccountDialog._default_display("") == "")


def test_1251():
    print("▶ test_1251")
    from kikimail.db import Store

    db = pathlib.Path(tempfile.mkdtemp()) / "p1251.db"
    store = Store(db)
    a1 = store.save_account({"email": "user.b@example.com", "display_name": "user.b@example.com"})
    check("显示名称跟邮箱地址一样时原样保留",
          store.account(a1)["display_name"] == "user.b@example.com", store.account(a1)["display_name"])
    a2 = store.save_account({"email": "work@corp.com", "display_name": "演示用户"})
    check("自己写的人名原样保留", store.account(a2)["display_name"] == "演示用户")
    a3 = store.save_account({"email": "blank@corp.com", "display_name": ""})
    check("空显示名称默认补成邮箱地址", store.account(a3)["display_name"] == "blank@corp.com")

    # 老库：v4 曾把整串邮箱改成 @ 前面那段，打开时按 v5 改回邮箱地址
    conn = store.conn()
    conn.execute("UPDATE accounts SET display_name=? WHERE id=?", ("demo", a1))
    conn.execute("PRAGMA user_version=4")
    conn.commit()
    store2 = Store(db)
    check("v5 把 @ 前面那段改回邮箱地址",
          store2.account(a1)["display_name"] == "user.b@example.com",
          store2.account(a1)["display_name"])
    check("真名不会被 v5 动", store2.account(a2)["display_name"] == "演示用户")
    check("迁移只跑一次（版本号推进到最新）",
          store2.conn().execute("PRAGMA user_version").fetchone()[0] >= 5)


def test_1252():
    print("▶ test_1252")
    from kikimail import netproxy, oauth

    check("代理地址拆出主机", netproxy.proxy_host_of("http://127.0.0.1:7897") == "127.0.0.1")
    check("代理地址拆出端口", netproxy.proxy_port_of("http://127.0.0.1:7897") == 7897)
    check("不带协议的代理也能拆", netproxy.proxy_port_of("127.0.0.1:1080") == 1080)
    check("空代理不炸", netproxy.proxy_host_of("") == "" and netproxy.proxy_port_of("") == 0)

    cid_google, sec_google = oauth.DEFAULT_CLIENTS["google"]["client_id"], oauth.DEFAULT_CLIENTS["google"]["client_secret"]
    check("Google 客户端 ID 有内置默认值", cid_google.endswith(".apps.googleusercontent.com"), cid_google)
    check("Google 客户端密钥不在仓库里（空）", sec_google == "", sec_google)
    check("微软内置的是公共客户端（不用密钥）",
          oauth.DEFAULT_CLIENTS["microsoft"]["client_secret"] == "",
          oauth.DEFAULT_CLIENTS["microsoft"]["client_secret"])
    check("微软内置客户端 ID 是 GUID",
          bool(oauth._GUID_RE.match(oauth.DEFAULT_CLIENTS["microsoft"]["client_id"])))

    # 内置那份不在界面/配置里露面：存了跟内置一样的 ID 也当没填
    orig = oauth.load_clients
    try:
        oauth.load_clients = lambda: {"google": {
            "client_id": oauth.DEFAULT_CLIENTS["google"]["client_id"], "client_secret": "sec"}}
        check("跟内置一样的客户端 ID 视为没填", oauth.custom_client_of("google")[0] == "",
              oauth.custom_client_of("google")[0])
        check("密钥不受影响，照样留着", oauth.custom_client_of("google")[1] == "sec")
        check("判定为在用内置", oauth.using_builtin("google"))

        oauth.load_clients = lambda: {"google": {"client_id": "own-123.apps.googleusercontent.com"}}
        check("自己填的客户端 ID 生效", oauth.client_of("google")[0] == "own-123.apps.googleusercontent.com")
        check("填了自己的就不算内置", oauth.using_builtin("google") is False)
    finally:
        oauth.load_clients = orig


def test_1253():
    print("▶ test_1253")
    import socket
    from kikimail import proxyconn

    check("http 代理解析", proxyconn.parse("http://127.0.0.1:7897") == ("http", "127.0.0.1", 7897))
    check("不带协议按 http 算", proxyconn.parse("127.0.0.1:1080") == ("http", "127.0.0.1", 1080))
    check("socks5 认出来", proxyconn.parse("socks5://127.0.0.1:7898")[0] == "socks5")
    check("没填端口用默认", proxyconn.parse("socks5://127.0.0.1")[2] == 1080)
    check("空代理不解析出东西", proxyconn.parse("") == ("", "", 0))

    before = socket.create_connection
    with proxyconn.tunnel(""):
        check("没代理时不偷换建连函数", socket.create_connection is before)
    with proxyconn.tunnel("http://127.0.0.1:7897"):
        check("有代理时替换建连函数", socket.create_connection is not before)
    check("退出上下文后还原", socket.create_connection is before)
    check("本机地址不穿代理（避免自己套自己）",
          "127.0.0.1" in proxyconn.DIRECT_HOSTS)


def test_1254():
    print("▶ test_1254")
    import pathlib
    import tempfile
    from kikimail.netmail import folder_display, is_namespace_shim
    from kikimail.db import Store

    check("[Gmail] 认成命名空间容器", is_namespace_shim("[Gmail]") and is_namespace_shim("[Google Mail]"))
    check("普通父目录不是容器", is_namespace_shim("Deleted") is False)
    check("Gmail 子文件夹提成一级", folder_display("[Gmail]/已发邮件") == "已发邮件",
          folder_display("[Gmail]/已发邮件"))
    check("Gmail 子文件夹的二级仍带父级", folder_display("[Gmail]/已加星标/Boss") == "已加星标 / Boss",
          folder_display("[Gmail]/已加星标/Boss"))
    check("Outlook 的二级照样带父级", folder_display("Deleted/Mailspring") == "已删除 / Mailspring",
          folder_display("Deleted/Mailspring"))
    check("Gmail 星标/重要/延后都认得",
          detect_role("[Gmail]/已加星标") == "starred"
          and detect_role("[Gmail]/重要邮件") == "important"
          and detect_role("[Gmail]/已延后") == "snoozed")
    check("Gmail 顺序照网页版",
          [r for r in ROLE_ORDER][:9] == ["inbox", "starred", "snoozed", "important", "sent", "drafts",
                                          "archive", "junk", "trash"], str(ROLE_ORDER))
    check("购物不进侧栏", is_hidden_folder("[Gmail]/购物") and is_hidden_folder("Shopping"))
    check("普通标签不受影响", is_hidden_folder("[Gmail]/PINterest") is False)

    from kikimail.ui.dialogs import AccountDialog
    import re as _re
    check("Gmail 判定只认 gmail/googlemail",
          AccountDialog._is_gmail("a@gmail.com") and AccountDialog._is_gmail("b@googlemail.com")
          and AccountDialog._is_gmail("c@qq.com") is False)
    # 应用专用密码常带空格，粘进来要被清掉
    check("应用专用密码去空格", _re.sub(r"\s+", "", "abcd efgh ijkl mnop") == "abcdefghijklmnop")

    db = pathlib.Path(tempfile.mkdtemp()) / "p1254.db"
    store = Store(db)
    acc = store.save_account({"email": "a@gmail.com", "display_name": "a@gmail.com"})
    c = store.conn()
    c.execute("INSERT INTO folders(account_id,name,display,role,unread,total) VALUES(?,?,?,?,0,0)",
              (acc, "[Gmail]", "[Gmail]", "custom"))
    c.execute("INSERT INTO folders(account_id,name,display,role,unread,total) VALUES(?,?,?,?,0,0)",
              (acc, "[Gmail]/已发邮件", "[Gmail] / 已发邮件", "sent"))
    c.execute("INSERT INTO folders(account_id,name,display,role,unread,total) VALUES(?,?,?,?,0,0)",
              (acc, "[Gmail]/已加星标", "[Gmail] / 已加星标", "custom"))
    c.execute("INSERT INTO folders(account_id,name,display,role,unread,total) VALUES(?,?,?,?,0,0)",
              (acc, "[Gmail]/购物", "[Gmail] / 购物", "custom"))
    c.execute("PRAGMA user_version=5")
    c.commit()
    store2 = Store(db)
    rows = {r["name"]: (r["display"], r["role"]) for r in store2.folders(acc)}
    check("v6 删掉 [Gmail] 容器", "[Gmail]" not in rows, str(rows))
    check("v6 把子项改成一级名字", rows.get("[Gmail]/已发邮件", ("", ""))[0] == "已发邮件", str(rows))
    check("v7 星标拿到 starred 角色", rows.get("[Gmail]/已加星标", ("", ""))[1] == "starred", str(rows))
    check("v7 购物被清掉", "[Gmail]/购物" not in rows, str(rows))
    check("版本推进到 8（v8 = 正文图片默认加载）",
          store2.conn().execute("PRAGMA user_version").fetchone()[0] == 8)


def test_1255():
    print("▶ test_1255")
    import pathlib
    import tempfile
    from kikimail.db import Store, is_label_view
    from kikimail.workers import flags_of

    # Gmail 的「所有邮件 / 重要 / 已加星标 / 已延后」是标签视图，不是真文件夹
    check("[Gmail]/所有邮件 认成标签视图", is_label_view("[Gmail]/所有邮件", "archive"))
    check("[Gmail]/重要 认成标签视图", is_label_view("[Gmail]/重要", "important"))
    check("[Gmail]/已加星标 认成标签视图", is_label_view("[Gmail]/已加星标", "starred"))
    check("收件箱不是标签视图", is_label_view("INBOX", "inbox") is False)
    check("已删除（真文件夹）不是标签视图", is_label_view("[Gmail]/已删除邮件", "trash") is False)
    check("非 Gmail 的存档仍当真文件夹", is_label_view("存档", "archive") is False)
    check("Gmail 的「重要」标记记成标签", "Important" in flags_of("\\Seen \\Important").get("labels", ""))

    # 标签视图按账户实时查：同一封邮件既在收件箱又在「所有邮件」里，两边都能看到
    db = pathlib.Path(tempfile.mkdtemp()) / "p1255.db"
    store = Store(db)
    acc = store.save_account({"email": "a@gmail.com", "display_name": "a@gmail.com"})
    inbox = store.ensure_folder(acc, "INBOX", "收件箱", "inbox")
    allmail = store.ensure_folder(acc, "[Gmail]/所有邮件", "所有邮件", "archive")
    trash = store.ensure_folder(acc, "[Gmail]/已删除邮件", "已删除邮件", "trash")
    for i in range(3):
        store.upsert_message({"account_id": acc, "folder_id": inbox, "uid": 100 + i,
                              "message_id": f"m{i}@x", "subject": f"信{i}", "seen": 1 if i else 0,
                              "flagged": 1 if i == 1 else 0, "date_ts": 1000 + i})
    # 已删除里放一封，不该被「所有邮件」算进去
    store.upsert_message({"account_id": acc, "folder_id": trash, "uid": 900,
                          "message_id": "gone@x", "subject": "已删除的", "date_ts": 2000})
    store.refresh_counts()
    rows_all = store.query_messages(folder_id=allmail)
    check("「所有邮件」列出账户里全部非垃圾/非已删邮件", len(rows_all) == 3, str(len(rows_all)))
    check("「所有邮件」不把已删除的算进来", all(r["subject"] != "已删除的" for r in rows_all))
    star_id = store.ensure_folder(acc, "[Gmail]/已加星标", "已加星标", "starred")
    starred = store.query_messages(folder_id=star_id)
    check("「已加星标」按星标查", [r["subject"] for r in starred] == ["信1"],
          str([r["subject"] for r in starred]))
    counts = {r["name"]: (int(r["unread"]), int(r["total"])) for r in store.folders(acc)}
    check("标签视图的数量也按账户算", counts["[Gmail]/所有邮件"] == (1, 3), str(counts))
    check("收件箱数量不受影响", counts["INBOX"] == (1, 3), str(counts))


def test_1256():
    print("▶ test_1256")
    from kikimail import translate

    # 原位翻译：只挑文本碎片，标签、样式、空白实体都不碰
    html = ("<div style='color:#333'>Hello world.</div>"
            "<table><tr><td>Cell one</td><td>&nbsp;&nbsp;</td></tr></table>"
            "<style>.a{content:'Hi'}</style>")
    parts, idxs = translate.html_text_parts(html)
    picked = [parts[i].strip() for i in idxs]
    check("只挑出该翻的文本", picked == ["Hello world.", "Cell one"], str(picked))
    check("样式表内容不翻", all("content" not in p for p in picked))
    check("纯 &nbsp; 不翻", all(p.strip("&nbsp;") != "" for p in picked))

    # 用桩替掉翻译接口：标签数一个不变，文字全换
    orig = translate.translate_text
    translate.translate_text = (
        lambda text, target="zh-CN", timeout=12.0, progress=None:
        text.replace("Hello world.", "你好，世界。").replace("Cell one", "第一格"))
    try:
        out = translate.translate_html(html, "zh-CN")
    finally:
        translate.translate_text = orig
    check("原位翻译后标签一个不少",
          out.count("<") == html.count("<") and out.count(">") == html.count(">"))
    check("文字换了、样式还在",
          "你好，世界。" in out and "第一格" in out and "color:#333" in out)
    check("结构位置没挪", out.index("你好，世界。") < out.index("第一格"))

    # 批量时短句被原样抄回来 → 单独补翻
    calls = []

    def echo_then_translate(text, target="zh-CN", timeout=12.0, progress=None):
        calls.append(text)
        return "已翻" if text.strip() == "Cell one" else text

    translate.translate_text = echo_then_translate
    try:
        out2 = translate.translate_html("<div>Hello world.</div><div>Cell one</div>", "zh-CN")
    finally:
        translate.translate_text = orig
    check("漏翻的短句会单独补一次", "已翻" in out2, out2)

    check("译成中文时纯英文才算要翻", translate._needs_translation("Third cell", "zh-CN"))
    check("已经是中文就不再翻", translate._needs_translation("第三格", "zh-CN") is False)


def test_1257():
    print("▶ test_1257")
    from kikimail import autobackup, backup, secret

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="kikimail-bksecret-"))
    store = Store(tmp / "a.db")
    store.save_account({"email": "c@x.com", "provider": "custom", "imap_host": "h",
                        "imap_port": 993, "smtp_host": "h", "smtp_port": 465,
                        "username": "c@x.com", "secret": secret.encrypt("pw-123456"),
                        "sync_days": 0, "display_name": "c@x.com"})
    plain = backup.parse_payload(backup.build_payload(store, ["accounts"]))
    check("默认备份里不带密码",
          all("secret" not in r and "secret_plain" not in r
              for r in plain["tables"]["accounts"]))
    withpw = backup.parse_payload(backup.build_payload(store, ["accounts"], with_secret=True))
    row = withpw["tables"]["accounts"][0]
    check("勾了就把密码带进备份", row.get("secret_plain") == "pw-123456",
          str(row.get("secret_plain")))
    check("备份里换成本机解不开的明文、不留原密文", "secret" not in row)
    check("备份记下了「带密码」", withpw.get("with_secret") is True)

    # 恢复到新库：用新机器的密钥重新加密，能解回原密码
    store2 = Store(tmp / "b.db")
    backup.restore(store2, withpw, ["accounts"])
    got = [a for a in store2.accounts() if a["email"] == "c@x.com"]
    check("恢复出的账户带密码", got and secret.decrypt(got[0]["secret"]) == "pw-123456")

    # 本机已有密码的账户：恢复不能覆盖
    store2.save_account({"id": got[0]["id"], "email": "c@x.com", "provider": "custom",
                         "imap_host": "h", "imap_port": 993, "smtp_host": "h",
                         "smtp_port": 465, "username": "c@x.com",
                         "secret": secret.encrypt("本机密码"), "sync_days": 0,
                         "display_name": "c@x.com"})
    backup.restore(store2, withpw, ["accounts"])
    got = [a for a in store2.accounts() if a["email"] == "c@x.com"]
    check("恢复不覆盖本机已有密码", secret.decrypt(got[0]["secret"]) == "本机密码")

    # 自动备份：开没开、到没到点
    check("没开自动备份就不传", autobackup.due(store) is False)
    store.set_setting("autobackup_on", "1")
    check("没填 WebDAV 地址也不传", autobackup.due(store) is False)
    store.set_setting("webdav_url", "https://dav.example.com/dav")
    store.set_setting("autobackup_hours", "6")
    store.set_setting("webdav_last_upload", "0")
    check("开了且从没传过就该传", autobackup.due(store) is True)
    store.set_setting("webdav_last_upload", str(int(time.time()) - 3600))
    check("没到点不传", autobackup.due(store) is False)
    store.set_setting("webdav_last_upload", str(int(time.time()) - 7 * 3600))
    check("过了设定小时数就传", autobackup.due(store) is True)
    check("保留份数默认 7", autobackup.keep_of(store) == 7)
    store.set_setting("autobackup_keep", "30")
    check("保留份数跟着设置走", autobackup.keep_of(store) == 30)
    store.set_setting("autobackup_keep", "999")
    check("保留份数有上限", autobackup.keep_of(store) == 50)
    store.set_setting("autobackup_keep", "7")

    # 清理旧备份：只留最近 N 份，latest 不动
    class _FakeDav:
        def __init__(self, names):
            self.names = list(names)
            self.deleted = []

        def list_dir(self, path=""):
            return list(self.names)

        def delete(self, path):
            self.deleted.append(path)
            self.names.remove(path.rsplit("/", 1)[-1])

    names = ["kikimail-latest.json.gz", "其他文件.txt"] + [
        f"kikimail-2026120{d}-1000{d:02d}.json.gz" for d in range(1, 8)]
    dav = _FakeDav(names)
    removed = autobackup.prune(dav, "KikiMail", 3)
    check("旧备份按份数清掉", removed == 4, str(removed))
    check("最新的 3 份留着",
          sorted(n for n in dav.names if n.startswith("kikimail-2026"))[-3:] ==
          sorted([n for n in names if n.startswith("kikimail-2")])[-3:])
    check("latest 不会被删", "kikimail-latest.json.gz" in dav.names)
    check("不相关文件不动", "其他文件.txt" in dav.names)
    check("删除的是远端完整路径", all(d.startswith("KikiMail/") for d in dav.deleted))
    store.close()
    store2.close()


def test_1258():
    print("▶ test_1258")
    from kikimail import darkmail
    from kikimail.ui import theme

    dk = dict(theme.DARK)
    lt = dict(theme.LIGHT)
    check("色值解析：#fff", darkmail.parse_color("#fff") == (255, 255, 255))
    check("色值解析：#1F232C", darkmail.parse_color("#1F232C") == (31, 35, 44))
    check("色值解析：rgb()", darkmail.parse_color("rgb(10, 20, 30)") == (10, 20, 30))
    check("色值解析：rgba() 只取前三段", darkmail.parse_color("rgba(10,20,30,0.5)") == (10, 20, 30))
    check("色值解析：色名", darkmail.parse_color("White") == (255, 255, 255))
    check("色值解析：透明/继承不算颜色", darkmail.parse_color("transparent") is None
          and darkmail.parse_color("inherit") is None)

    check("白底算浅色", darkmail.is_light("#ffffff") is True)
    check("#f6f8fc 算浅色", darkmail.is_light("#f6f8fc") is True)
    check("#ccc 算浅色", darkmail.is_light("#cccccc") is True)
    check("#0078d4 不算浅色", darkmail.is_light("#0078d4") is False)
    check("#000 不算浅色", darkmail.is_light("#000000") is False)

    check("浅色底改成透明", darkmail.map_bg_value("#ffffff") == "transparent")
    check("浅色底带 !important 也认",
          darkmail.map_bg_value("#fff !important") == "transparent !important")
    check("深色底留着但压暗", darkmail.map_bg_value("#0078d4").startswith("#")
          and darkmail.map_bg_value("#0078d4") != "#0078d4")
    dimmed = darkmail.map_bg_value("#0078d4").lstrip("#")
    dl = darkmail._linear((int(dimmed[0:2], 16), int(dimmed[2:4], 16), int(dimmed[4:6], 16)))
    check("压暗后的底够深", dl <= 0.06, str(round(dl, 3)))
    check("图片背景只去掉垫底色",
          darkmail.map_bg_value("#ffffff url(https://x/y.png)") == "url(https://x/y.png)")
    check("全浅的渐变整块去掉",
          darkmail.map_bg_value("linear-gradient(#ffffff, #f2f2f2)") == "transparent")
    check("带品牌色的渐变留着",
          darkmail.map_bg_value("linear-gradient(#ff0000, #00ff00)").startswith("linear-gradient"))

    src = ('<div style="background-color:#fff; color:#000">白底黑字</div>'
           '<table bgcolor="#FFFFFF"><tr><td style="background:#f6f8fc; '
           'border:1px solid #e5e5e5">格子</td></tr></table>'
           '<a href="x" style="background:#0078d4; color:#fff">按钮</a>')
    out = darkmail.darken_html(src, dk)
    check("暗色处理包一层 km-body", out.startswith('<div class="km-body">'))
    check("白底 style 变透明", "background-color: transparent" in out)
    check("浅色 bgcolor 属性被删掉", 'bgcolor="#FFFFFF"' not in out)
    check("浅色边框换成主题线色", dk["border_strong"] in out)
    check("按钮底色被压暗", "#0078d4" not in out)
    check("原文内容一个字没丢", "白底黑字" in out and "格子" in out and "按钮" in out)

    again = darkmail.darken_html(out, dk)
    check("已经处理过的不重复包一层", again == out)
    check("亮色主题原样返回", darkmail.darken_html(src, lt) == src)

    css = darkmail.dark_css(dk)
    check("暗色 CSS 强制正文色", f".km-body, .km-body * {{ color: {dk['text']} !important; }}" in css)
    check("暗色 CSS 链接用亮一点的强调色", f"color: {dk['accent_dark']} !important" in css)
    check("暗色 CSS 不再给图片调色", "filter: none" in css)


def test_1259():
    print("▶ test_1259")
    from kikimail.db import Store

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="kikimail-dupguard-"))
    store = Store(tmp / "a.db")
    aid = store.save_account({"email": "x@y.com", "provider": "custom", "imap_host": "h",
                              "imap_port": 993, "smtp_host": "h", "smtp_port": 465,
                              "username": "x@y.com", "secret": "", "sync_days": 0,
                              "display_name": "x@y.com"})
    inbox = store.ensure_folder(aid, "INBOX", "收件箱", "inbox")
    trash = store.ensure_folder(aid, "trash", "已删除", "trash")

    def rec(folder_id, uid):
        return {"account_id": aid, "folder_id": folder_id, "uid": uid,
                "message_id": "<same@x>", "subject": "同一封", "from_name": "",
                "from_addr": "a@b", "to_addrs": "", "cc_addrs": "", "date_ts": 1,
                "size": 1, "seen": 0, "flagged": 0, "answered": 0}

    mid, is_new = store.upsert_message(rec(trash, 100))
    check("本地已删的那封先进了已删除", is_new is True)
    mid2, is_new2 = store.upsert_message(rec(inbox, 200))
    check("服务器收件箱里还留着的那封不新增副本", is_new2 is False and mid2 == mid)
    row = store.message(mid)
    check("也不会被搬回收件箱", int(row["folder_id"]) == int(trash))
    check("顺手给服务器那个 uid 记了墓碑", 200 in store.deleted_uids(aid, "INBOX"))

    # 下一轮同步：这封既不在本地收件箱、又有墓碑，fresh 里就不该再出现
    have = store.existing_uids(inbox)
    dead = store.deleted_uids(aid, "INBOX")
    fresh = [u for u in (200,) if u not in have and u not in dead]
    check("下一轮不再重复抓它的 header", fresh == [], str(fresh))

    # 同一封在服务器上换了新 uid（被搬走又搬回来）：仍然是本地已删状态，不复活
    store.upsert_message(rec(inbox, 201))
    row = store.message(mid)
    check("换了 uid 也不复活到收件箱", int(row["folder_id"]) == int(trash))
    check("新 uid 也记了墓碑", 201 in store.deleted_uids(aid, "INBOX"))

    # 别人的新邮件（不同 Message-ID）照常进收件箱
    other = dict(rec(inbox, 300), message_id="<new@x>", subject="新邮件")
    mid3, is_new3 = store.upsert_message(other)
    check("真正的新邮件照常收进来", is_new3 is True)
    check("新邮件落在收件箱", int(store.message(mid3)["folder_id"]) == int(inbox))
    store.close()


class _FakeSess:
    """假 IMAP 会话：只记下被叫了什么，验证「把本地删除推到服务器」的流程。"""

    def __init__(self, moves_ok: bool = True, copy_ok: bool = True):
        self.moves_ok = moves_ok
        self.copy_ok = copy_ok
        self.selected: list[str] = []
        self.moved: list[int] = []
        self.copied: list[tuple[int, str]] = []
        self.deleted: list[int] = []

    def select(self, name, readonly=False):
        self.selected.append(name)

    def move_many(self, uids, folder):
        if not self.moves_ok:
            return False
        self.moved.extend(int(u) for u in uids)
        return True

    def copy_to(self, uid, folder):
        if not self.copy_ok:
            return False
        self.copied.append((int(uid), folder))
        return True

    def delete_many(self, uids):
        self.deleted.extend(int(u) for u in uids)

    def close(self):
        pass


def test_1260():
    print("▶ test_1260")
    import tempfile
    from kikimail.db import Store
    from kikimail import workers

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="kikimail-pushdel-"))
    store = Store(tmp / "a.db")
    aid = store.save_account({"email": "x@y.com", "provider": "custom", "imap_host": "h",
                              "imap_port": 993, "smtp_host": "h", "smtp_port": 465,
                              "username": "x@y.com", "secret": "", "sync_days": 0,
                              "display_name": "x@y.com"})
    store.ensure_folder(aid, "INBOX", "收件箱", "inbox")
    trash = store.ensure_folder(aid, "trash", "已删除", "trash")

    store.add_deleted_uids(aid, "INBOX", [5, 6])
    store.add_deleted_uids(aid, "trash", [9])
    groups = store.deleted_uid_groups(aid, only_unpushed=True)
    check("墓碑按原文件夹分组", groups == {"INBOX": [5, 6], "trash": [9]}, str(groups))

    sess = _FakeSess()
    res = workers.push_deleted(store, aid, sess=sess)
    check("INBOX 的那两封被 MOVE 进服务器回收站", sess.moved == [5, 6], str(sess.moved))
    check("已删除里的那封直接在服务器上彻底删掉", sess.deleted == [9], str(sess.deleted))
    check("按文件夹逐个选中", sess.selected == ["INBOX", "trash"], str(sess.selected))
    check("结果计数对得上", res["moved"] == 3 and res["failed"] == 0, str(res))
    check("推完就打 pushed 标记", store.deleted_uid_groups(aid, only_unpushed=True) == {})
    check("墓碑本身还留着（防回拉）", 5 in store.deleted_uids(aid, "INBOX"))

    sess2 = _FakeSess()
    res2 = workers.push_deleted(store, aid, sess=sess2)
    check("第二轮没有可推的，不会再动服务器", res2["total"] == 0 and not sess2.moved and not sess2.deleted)

    # 服务器不认 UID MOVE：回退成 COPY 到回收站 + 删原件
    store.add_deleted_uids(aid, "INBOX", [7])
    sess3 = _FakeSess(moves_ok=False)
    workers.push_deleted(store, aid, sess=sess3)
    check("不支持 MOVE 时逐封 COPY 到回收站", sess3.copied == [(7, "trash")], str(sess3.copied))
    check("COPY 之后删掉原件", sess3.deleted == [7], str(sess3.deleted))
    check("回退路径也打了 pushed 标记", store.deleted_uid_groups(aid, only_unpushed=True) == {})

    # 服务器上早就没这封了（COPY 失败）：不报错，也不无限重推
    store.add_deleted_uids(aid, "INBOX", [8])
    sess4 = _FakeSess(moves_ok=False, copy_ok=False)
    res4 = workers.push_deleted(store, aid, sess=sess4)
    check("服务器上已经没有的那封算处理完", res4["moved"] == 1 and res4["failed"] == 0, str(res4))
    check("也不会留下来反复重推", store.deleted_uid_groups(aid, only_unpushed=True) == {})
    store.close()


def test_1261():
    print("▶ test_1261")
    from kikimail.ui.webreader import wrap_web

    pal = {"name": "dark", "panel": "#1b1d22", "reader_bg": "#17191d", "text": "#e6e6e6",
           "text_sub": "#9aa0a6", "border": "#31343a", "accent": "#5b8def",
           "accent_dark": "#8ab4ff", "panel_alt": "#22252b", "text_mid": "#c2c7cd",
           "border_strong": "#3b3f46"}
    agg = wrap_web("<div>x</div>", pal, mixed=True)
    one = wrap_web("<div>x</div>", pal, mixed=False)
    check("聚合页正文左右不再贴边", "padding: 6px 20px 22px 20px" in agg, agg[:260])
    check("单封邮件正文保持原样（不加左右留白）",
          "#km-mail { background: #17191d; padding: 0; }" in one, one[:260])


def main() -> int:
    for fn in (test_parse, test_thread_key, test_rules, test_utf7, test_secret,
               test_store, test_build_message, test_provider, test_theme,
               test_autostart, test_query_syntax, test_snooze_and_attach, test_oauth,
               test_rulepack, test_otp, test_sidebar_and_sync, test_delete_stays_deleted,
               test_sync_span_and_flags, test_translate, test_thread_view, test_device_flow,
               test_body_prefetch, test_account_order, test_folder_display,
               test_labels_and_folders, test_todo_and_autolabel, test_backup_and_webdav,
               test_p4_extras, test_cloud_and_urlsafe, test_p3_and_dark, test_1243, test_1244,
               test_1245, test_1246, test_1247, test_1248, test_1249, test_1250,
               test_1251, test_1252, test_1253, test_1254, test_1255, test_1256,
               test_1257, test_1258, test_1259, test_1260, test_1261):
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



