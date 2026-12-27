"""演示数据：首次截图、离线试用时用。真实账户数据不会走这里。"""

from __future__ import annotations

import time

from .db import thread_key_of

NOW = time.time()


def _ts(hours_ago: float) -> int:
    return int(NOW - hours_ago * 3600)


ACCOUNTS = [
    {
        "email": "demo@example.com",
        "display_name": "演示用户",
        "provider": "Outlook / Live",
        "imap_host": "outlook.office365.com", "imap_port": 993,
        "smtp_host": "smtp-mail.outlook.com", "smtp_port": 587,
        "smtp_ssl": 0, "starttls": 1,
        "color": "#0f6cbd", "signature": "演示用户 · 传输工程部",
    },
    {
        "email": "demo.work@example.com",
        "display_name": "演示用户（工作）",
        "provider": "Gmail",
        "imap_host": "imap.gmail.com", "imap_port": 993,
        "smtp_host": "smtp.gmail.com", "smtp_port": 465,
        "color": "#d93025", "signature": "",
    },
    {
        "email": "1286100@qq.com",
        "display_name": "老用户",
        "provider": "QQ 邮箱",
        "imap_host": "imap.qq.com", "imap_port": 993,
        "smtp_host": "smtp.qq.com", "smtp_port": 465,
        "color": "#12b7f5", "signature": "发自我的 KikiMail",
    },
]

FOLDERS = {
    "inbox": ("INBOX", "收件箱"),
    "sent": ("Sent", "已发送"),
    "drafts": ("Drafts", "草稿箱"),
    "junk": ("Junk", "垃圾邮件"),
    "trash": ("Trash", "已删除"),
    "archive": ("Archive", "归档"),
}

# 一封「响应式网格」营销风格的账单邮件：外层 600px 固定宽、空 <td> 当间距、单元格写 width:100%
# ——这正是以前把正文挤成每行两三个字的那种结构，留在演示数据里当排版回归样本
BILL_HTML = """<table class="container" width="600" style="width:600px;margin:0 auto">
<tr>
  <td width="100%" style="width:100%;height:24px"></td>
  <td width="100%" style="width:100%;height:24px">&nbsp;</td>
</tr>
<tr>
  <th class="x-padding-24" style="padding:0 24px;text-align:left">
    <div style="font-size:12px;letter-spacing:1px;color:#8a94a6">TENCENT CLOUD</div>
    <h1 style="font-size:20px;line-height:1.4;margin:6px 0 0">云服务器 CVM 费用账单</h1>
    <p style="font-size:13px;color:#8a94a6;margin:6px 0 0">2026 年 12 月 · 账户 1000****321</p>
  </th>
</tr>
<tr><td style="height:18px" colspan="2"></td></tr>
<tr>
  <td colspan="2">
    <table width="100%" style="width:100%;border-collapse:collapse;font-size:14px">
      <tr style="background:#f4f7fb">
        <th align="left" style="padding:8px 12px">实例</th>
        <th align="left" style="padding:8px 12px">规格</th>
        <th align="right" style="padding:8px 12px">金额</th>
      </tr>
      <tr>
        <td style="padding:8px 12px;border-top:1px solid #e6ebf2">cvm-ai-server</td>
        <td style="padding:8px 12px;border-top:1px solid #e6ebf2">8 核 32G · 包年</td>
        <td align="right" style="padding:8px 12px;border-top:1px solid #e6ebf2">¥ 986.00</td>
      </tr>
      <tr>
        <td style="padding:8px 12px;border-top:1px solid #e6ebf2">cvm-reverse-proxy</td>
        <td style="padding:8px 12px;border-top:1px solid #e6ebf2">2 核 4G · 按量</td>
        <td align="right" style="padding:8px 12px;border-top:1px solid #e6ebf2">¥ 300.40</td>
      </tr>
    </table>
  </td>
</tr>
<tr><td style="height:16px"></td><td>&nbsp;</td></tr>
<tr>
  <td colspan="2" style="padding:0 24px">
    <p style="font-size:14px;margin:0">本期应付合计 <b>¥1,286.40</b>，已从账户余额扣除。</p>
  </td>
</tr>
<tr><td style="height:20px"></td><td>&nbsp;</td></tr>
<tr>
  <td colspan="2">
    <a href="https://console.cloud.tencent.com" style="display:inline-block;padding:10px 18px;background:#0052d9;color:#ffffff;text-decoration:none">查看账单明细</a>
  </td>
</tr>
<tr><td style="height:28px"></td><td>&nbsp;</td></tr>
<tr>
  <td colspan="2" style="padding:0 24px">
    <p style="font-size:12px;color:#8a94a6;margin:0">此为系统发出的账单通知，如需帮助请工单联系。本邮件由演示数据生成，仅用于界面预览。</p>
  </td>
</tr>
</table>"""


MAILS = [
    # (account_idx, folder_role, hours_ago, from_name, from_addr, subject, snippet/body, flags)
    (0, "inbox", 0.6, "王工", "wang.gong@chinatelecom.cn",
     "OTN 环网割接窗口确认（周三 00:00-04:00）",
     "老用户，机房的割接窗口批下来了，周三凌晨 0 点到 4 点，VM102 那台反代记得先做快照。附件是割接脚本和回退步骤。",
     dict(unseen=True, attach="割接脚本_v3.zip|回退步骤.docx")),
    (1, "inbox", 1.2, "GitHub", "notifications@github.com",
     "[vuens/kikimail] Run failed: build-android #12",
     "The workflow run failed on branch main. Job: build-apk. Error: sdkmanager: command not found.",
     dict(unseen=True)),
    (0, "inbox", 3.4, "财务部-李静", "li.jing@company.com",
     "12 月项目费用报销单已通过，请查收",
     "你的报销单已审批完成，金额 4,860.00 元，预计本周五到账。有问题随时找我。",
     dict(unseen=False)),
    (2, "inbox", 5.1, "雷鸟客服", "service@rayneo.com",
     "Re: 魔盒2 无线 ADB 连接异常的处理进度",
     "您好，关于您反馈的重启后无线调试失联问题，我们已在 V2026101912 版本修复了部分场景，请升级后再试。",
     dict(unseen=True, label="售后")),
    (0, "inbox", 8.7, "阿里云", "system@aliyun.com",
     "【续费提醒】您有 1 台云服务器将于 7 天后到期",
     "实例 i-2ze8kq9x 将于 7 天后到期，为避免业务中断请及时续费。",
     dict(unseen=False)),
    # 同一发件人的一长串，用来看「XX 的所有邮件」聚合页（新的在上，第一封展开、其余折叠）
    (0, "inbox", 30.2, "阿里云", "system@aliyun.com",
     "【账单】2026 年 12 月账单已出，共 128.40 元",
     "本期账单已生成，金额 128.40 元，将于 3 日后自动扣款，可在费用中心查看明细。",
     dict(unseen=False)),
    (0, "inbox", 51.6, "阿里云", "system@aliyun.com",
     "安全提醒：账号在新设备上登录",
     "检测到您的账号在河北联通（新设备）登录，若非本人操作请立即修改登录口令并排查密钥。",
     dict(unseen=False)),
    (0, "inbox", 74.3, "阿里云", "system@aliyun.com",
     "您的域名还有 15 天到期，请及时续费",
     "域名 demo.cc 将于 15 天后到期，到期后 30 天内仍可赎回，但解析会暂停。",
     dict(unseen=False)),
    (1, "inbox", 11.2, "产品-周敏", "zhou.min@gmail.com",
     "Re: 邮件客户端需求对齐（第二轮）",
     "补充两点：1）安卓端必须能收 Gmail 和 Live；2）过滤规则希望支持正则和标签。UI 走简洁风就行。",
     dict(unseen=True)),
    (0, "inbox", 14.5, "周敏", "zhou.min@gmail.com",
     "邮件客户端需求对齐（第一轮）",
     "我们要一个能聚合多个邮箱的客户端，最好 Windows 和安卓都有，能按规则自动分类。",
     dict(unseen=False)),
    (2, "inbox", 20.0, "中国移动", "10086@139.com",
     "您的套餐外流量费用提醒",
     "本月套餐外流量已产生 18.60 元费用，回复 TD 退订。",
     dict(unseen=False, junk_hint=True)),
    (0, "inbox", 26.5, "PVE 通知", "root@pve.local",
     "VM103 磁盘使用率超过 85%",
     "Datastore local 使用率 86%，建议清理 /var/log 与旧快照。",
     dict(unseen=False, attach="disk-report.txt", label="运维")),
    (1, "inbox", 33.0, "Medium Daily", "noreply@medium.com",
     "Today's highlights: Building a mail client from scratch",
     "A practical walkthrough of IMAP IDLE, MIME parsing, and local-first sync.",
     dict(unseen=False)),
    (0, "sent", 4.0, "演示用户", "demo@example.com",
     "Re: OTN 环网割接窗口确认（周三 00:00-04:00）",
     "收到，周三 0 点前我把快照和回退脚本都准备好，割接期间保持电话畅通。",
     dict(unseen=True)),
    (2, "inbox", 47.0, "老同学-张磊", "zhang.lei@163.com",
     "周末聚一下？",
     "老地方，周六中午，人到就行。",
     dict(unseen=True)),
    (0, "inbox", 52.0, "Dell 支持", "support@dell.com",
     "R730 保修状态与备件更换确认",
     "您的 PowerEdge R730 保修至 2027-03，本次更换的背板备件已发出。",
     dict(unseen=False)),
    (1, "inbox", 70.0, "GitHub", "notifications@github.com",
     "[vuens/MiStripPanel] New release v1.2.4 published",
     "Release notes: 修复任务栏按钮在多显示器下的定位偏差。",
     dict(unseen=False)),
    (0, "inbox", 2.0, "腾讯云", "noreply@tencentcloud.com",
     "云服务器 CVM 费用账单（2026 年 12 月）",
     "本期应付 ¥1,286.40，已从账户余额扣除，明细见正文。",
     dict(unseen=False, html=BILL_HTML)),
]

BODY_TEMPLATE = """<div style="font-family:'Microsoft YaHei UI',sans-serif;font-size:14px;line-height:1.7">
<p>你好：</p>
<p>{body}</p>
<p style="color:#8a94a6;font-size:12px;margin-top:24px">—— 本邮件由演示数据生成，仅用于界面预览</p>
</div>"""


def seed(store, reset: bool = False) -> None:
    if store.accounts() and not reset:
        return
    ids = []
    for acc in ACCOUNTS:
        ids.append(store.save_account(dict(acc, secret="", username=acc["email"], sync_days=0)))
    # 演示数据里前两个邮箱设为常用，「常用收件箱」就只收这两个（第三个账户的信留在它自己名下）
    for acc_id in ids[:2]:
        store.set_account_pinned(acc_id, True)

    folder_ids = {}
    for idx, acc_id in enumerate(ids):
        folder_ids[idx] = {}
        for role, (name, display) in FOLDERS.items():
            folder_ids[idx][role] = store.ensure_folder(acc_id, name, display, role)
        folder_ids[idx]["custom"] = store.ensure_folder(acc_id, "Projects/Ovital", "奥维地图项目", "custom")

    for i, (acc_idx, role, hours, from_name, from_addr, subject, body, extra) in enumerate(MAILS):
        folder_id = folder_ids[acc_idx][role if role in folder_ids[acc_idx] else "inbox"]
        seen = 0 if extra.get("unseen") else 1
        store.upsert_message({
            "account_id": ids[acc_idx],
            "folder_id": folder_id,
            "uid": i + 1,
            "message_id": f"<demo-{i}@kikimail.local>",
            "subject": subject,
            "from_name": from_name,
            "from_addr": from_addr,
            "to_addrs": ACCOUNTS[acc_idx]["email"],
            "cc_addrs": "",
            "date_ts": _ts(hours),
            "size": 24000 + i * 3200,
            "seen": seen,
            "flagged": 1 if extra.get("label") == "运维" else 0,
            "answered": 0,
            "has_attachment": 1 if extra.get("attach") else 0,
            "attach_names": extra.get("attach", ""),
            "snippet": body[:120],
            "body_text": body,
            "body_html": extra.get("html") or BODY_TEMPLATE.format(body=body),
            "thread_key": thread_key_of(subject, f"<demo-{i}>"),
            "labels": extra.get("label", ""),
            "to_me": 1,
        })

    # 一条草稿
    store.upsert_message({
        "account_id": ids[0],
        "folder_id": folder_ids[0]["drafts"],
        "uid": 9001,
        "message_id": "<demo-draft@kikimail.local>",
        "subject": "（草稿）安卓端打包说明",
        "from_name": "演示用户",
        "from_addr": ACCOUNTS[0]["email"],
        "to_addrs": "team@company.com",
        "date_ts": _ts(2),
        "size": 1800,
        "seen": 1,
        "has_attachment": 0,
        "snippet": "1. 安装 JDK17 与 Android SDK…",
        "body_text": "1. 安装 JDK17 与 Android SDK\n2. aapt2/javac/d8/apksigner 四步出包",
        "body_html": "",
        "thread_key": "（草稿）安卓端打包说明",
        "to_me": 0,
    })

    store.refresh_counts()
    store.set_setting("last_sync", time.strftime("%Y-%m-%d %H:%M:%S"))
    if not store.rules():
        store.save_rule({
            "name": "GitHub 通知加标签",
            "enabled": 1,
            "priority": 10,
            "match_all": 1,
            "account_id": None,
            "conditions": [{"field": "from", "op": "contains", "value": "github.com"}],
            "actions": [{"type": "label", "value": "GitHub"}, {"type": "mark_read"}],
        })
        store.save_rule({
            "name": "营销邮件进垃圾箱",
            "enabled": 1,
            "priority": 20,
            "match_all": 0,
            "account_id": None,
            "conditions": [
                {"field": "from", "op": "contains", "value": "10086"},
                {"field": "subject", "op": "contains", "value": "退订"},
            ],
            "actions": [{"type": "junk"}],
        })
        store.save_rule({
            "name": "带附件的项目邮件加星",
            "enabled": 1,
            "priority": 30,
            "match_all": 1,
            "account_id": None,
            "conditions": [{"field": "has_attachment", "op": "equals", "value": "1"}],
            "actions": [{"type": "star"}],
        })
