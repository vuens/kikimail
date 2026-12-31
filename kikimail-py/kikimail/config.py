"""路径、邮箱服务商预设、全局常量。"""

from __future__ import annotations

import os
import pathlib

APP_DIR_NAME = "KikiMail"


def app_home() -> pathlib.Path:
    """数据目录。可用 KIKIMAIL_HOME 覆盖（演示/测试用）。"""
    env = os.environ.get("KIKIMAIL_HOME", "").strip()
    if env:
        p = pathlib.Path(env).expanduser()
    else:
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        p = pathlib.Path(base) / APP_DIR_NAME
    p.mkdir(parents=True, exist_ok=True)
    return p


def db_path() -> pathlib.Path:
    return app_home() / "mail.db"


def log_path() -> pathlib.Path:
    return app_home() / "kikimail.log"


# ---------------------------------------------------------------- 服务商预设
# imap/smtp 默认都走 SSL 端口，能用应用专用密码的直接登录
PROVIDERS: dict[str, dict] = {
    "gmail.com": {
        "label": "Gmail",
        "imap_host": "imap.gmail.com",
        "imap_port": 993,
        "smtp_host": "smtp.gmail.com",
        "smtp_port": 465,
        "color": "#d93025",
        "hint": "推荐「应用专用密码」：开两步验证后在 myaccount.google.com/apppasswords 生成 16 位，粘进密码框即可（带空格也行）。",
    },
    "googlemail.com": {
        "label": "Gmail",
        "imap_host": "imap.gmail.com",
        "imap_port": 993,
        "smtp_host": "smtp.gmail.com",
        "smtp_port": 465,
        "color": "#d93025",
        "hint": "推荐「应用专用密码」：开两步验证后在 myaccount.google.com/apppasswords 生成 16 位，粘进密码框即可。",
    },
    "outlook.com": {
        "label": "Outlook",
        "imap_host": "outlook.office365.com",
        "imap_port": 993,
        "smtp_host": "smtp-mail.outlook.com",
        "smtp_port": 587,
        "smtp_ssl": 0,
        "starttls": 1,
        "color": "#0f6cbd",
        "hint": "微软已停用基本认证，点「用 Microsoft 登录」走浏览器授权（应用密码多数账户也已失效）。",
    },
    "live.com": {
        "label": "Outlook / Live",
        "imap_host": "outlook.office365.com",
        "imap_port": 993,
        "smtp_host": "smtp-mail.outlook.com",
        "smtp_port": 587,
        "smtp_ssl": 0,
        "starttls": 1,
        "color": "#0f6cbd",
        "hint": "微软已停用基本认证，点「用 Microsoft 登录」走浏览器授权（应用密码多数账户也已失效）。",
    },
    "hotmail.com": {
        "label": "Outlook / Hotmail",
        "imap_host": "outlook.office365.com",
        "imap_port": 993,
        "smtp_host": "smtp-mail.outlook.com",
        "smtp_port": 587,
        "smtp_ssl": 0,
        "starttls": 1,
        "color": "#0f6cbd",
        "hint": "微软已停用基本认证，点「用 Microsoft 登录」走浏览器授权（应用密码多数账户也已失效）。",
    },
    "msn.com": {
        "label": "Outlook / MSN",
        "imap_host": "outlook.office365.com",
        "imap_port": 993,
        "smtp_host": "smtp-mail.outlook.com",
        "smtp_port": 587,
        "smtp_ssl": 0,
        "starttls": 1,
        "color": "#0f6cbd",
        "hint": "微软已停用基本认证，直接用「用 Microsoft 登录」授权。",
    },
    "qq.com": {
        "label": "QQ 邮箱",
        "imap_host": "imap.qq.com",
        "imap_port": 993,
        "smtp_host": "smtp.qq.com",
        "smtp_port": 465,
        "color": "#12b7f5",
        "hint": "在 QQ 邮箱设置 → 账户中开启 IMAP/SMTP 服务，密码填「授权码」。",
    },
    "foxmail.com": {
        "label": "Foxmail",
        "imap_host": "imap.qq.com",
        "imap_port": 993,
        "smtp_host": "smtp.qq.com",
        "smtp_port": 465,
        "color": "#12b7f5",
        "hint": "密码填 QQ 邮箱的「授权码」。",
    },
    "163.com": {
        "label": "网易 163",
        "imap_host": "imap.163.com",
        "imap_port": 993,
        "smtp_host": "smtp.163.com",
        "smtp_port": 465,
        "color": "#d0021b",
        "hint": "在网页版设置里开启 IMAP/SMTP，密码填「客户端授权密码」。",
    },
    "126.com": {
        "label": "网易 126",
        "imap_host": "imap.126.com",
        "imap_port": 993,
        "smtp_host": "smtp.126.com",
        "smtp_port": 465,
        "color": "#d0021b",
        "hint": "在网页版设置里开启 IMAP/SMTP，密码填「客户端授权密码」。",
    },
    "yeah.net": {
        "label": "网易 yeah",
        "imap_host": "imap.yeah.net",
        "imap_port": 993,
        "smtp_host": "smtp.yeah.net",
        "smtp_port": 465,
        "color": "#d0021b",
        "hint": "密码填「客户端授权密码」。",
    },
    "sina.com": {
        "label": "新浪邮箱",
        "imap_host": "imap.sina.com",
        "imap_port": 993,
        "smtp_host": "smtp.sina.com",
        "smtp_port": 465,
        "color": "#f5a623",
        "hint": "需在网页版开启 IMAP/SMTP 服务。",
    },
    "139.com": {
        "label": "移动 139",
        "imap_host": "imap.139.com",
        "imap_port": 993,
        "smtp_host": "smtp.139.com",
        "smtp_port": 465,
        "color": "#1a7fd4",
        "hint": "需在网页版开启 IMAP/SMTP 服务。",
    },
    "189.cn": {
        "label": "电信 189",
        "imap_host": "imap.189.cn",
        "imap_port": 993,
        "smtp_host": "smtp.189.cn",
        "smtp_port": 465,
        "color": "#0a6ebd",
        "hint": "需在网页版开启 IMAP/SMTP 服务。",
    },
    "aliyun.com": {
        "label": "阿里邮箱",
        "imap_host": "imap.aliyun.com",
        "imap_port": 993,
        "smtp_host": "smtp.aliyun.com",
        "smtp_port": 465,
        "color": "#ff6a00",
    },
    "icloud.com": {
        "label": "iCloud",
        "imap_host": "imap.mail.me.com",
        "imap_port": 993,
        "smtp_host": "smtp.mail.me.com",
        "smtp_port": 587,
        "smtp_ssl": 0,
        "starttls": 1,
        "color": "#3a3a3c",
        "hint": "需在 Apple ID 里生成「App 专用密码」。",
    },
    "me.com": {
        "label": "iCloud",
        "imap_host": "imap.mail.me.com",
        "imap_port": 993,
        "smtp_host": "smtp.mail.me.com",
        "smtp_port": 587,
        "smtp_ssl": 0,
        "starttls": 1,
        "color": "#3a3a3c",
        "hint": "需使用「App 专用密码」。",
    },
    "yahoo.com": {
        "label": "Yahoo",
        "imap_host": "imap.mail.yahoo.com",
        "imap_port": 993,
        "smtp_host": "smtp.mail.yahoo.com",
        "smtp_port": 465,
        "color": "#6001d2",
        "hint": "需在账户安全里生成「应用密码」。",
    },
}

DEFAULT_COLORS = [
    "#2f6fed",
    "#12b7f5",
    "#d93025",
    "#0f9d58",
    "#f5a623",
    "#8e44ad",
    "#0f6cbd",
    "#e91e63",
]


def pick_account_color(used=()) -> str:
    """按顺序挑一个还没被别的账户占用的颜色，账户多了就循环用。"""
    taken = {str(c).lower() for c in used if c}
    for color in DEFAULT_COLORS:
        if color.lower() not in taken:
            return color
    return DEFAULT_COLORS[len(taken) % len(DEFAULT_COLORS)]


def guess_provider(email: str) -> dict:
    domain = (email or "").split("@")[-1].strip().lower()
    preset = PROVIDERS.get(domain)
    if preset:
        return dict(preset)
    return {
        "label": domain or "自定义",
        "imap_host": f"imap.{domain}" if domain else "",
        "imap_port": 993,
        "smtp_host": f"smtp.{domain}" if domain else "",
        "smtp_port": 465,
        "color": DEFAULT_COLORS[0],
    }


def domain_of(email: str) -> str:
    return (email or "").split("@")[-1].strip().lower()


# ---------------------------------------------------------------- 视图定义
# 名字按网易邮箱大师「快捷视图」的口径统一成「所有…」；「常用收件箱」保留自己的叫法。
VIEWS = [
    ("inbox_all", "常用收件箱", "✉"),
    ("unread", "所有未读", "●"),
    ("all", "所有邮件", "▤"),
    ("trash", "所有已删除", "🗑"),
    ("junk", "所有垃圾邮件", "🚫"),
    ("snoozed", "所有稍后处理", "⏰"),
    ("flagged", "所有星标", "★"),
    ("todo", "所有待办", "☑"),
    ("attach", "所有附件", "📎"),
]

# 列表聚合方式：不聚合 / 同主题会话 / 同一发件人
GROUP_MODES = (
    ("thread", "按会话"),
    ("sender", "按发件人"),
    ("none", "不聚合"),
)
GROUP_MODE_KEYS = tuple(key for key, _ in GROUP_MODES)
GROUP_MODE_LABELS = dict(GROUP_MODES)
DEFAULT_GROUP_MODE = "thread"

ROLE_DISPLAY = {
    "inbox": "收件箱",
    "sent": "已发送",
    "drafts": "草稿箱",
    "trash": "已删除",
    "junk": "垃圾邮件",
    "archive": "归档",
    "custom": "自定义",
}

ROLE_ORDER = ["inbox", "starred", "snoozed", "important", "sent", "drafts", "archive", "junk", "trash", "custom"]
