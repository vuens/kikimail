"""邮件解析：头部解码、正文提取、附件清单、会话键。"""

from __future__ import annotations

import base64
import binascii
import email
import email.policy
import email.utils
import html
import re
from datetime import datetime, timezone
from email.header import decode_header

_TAG = re.compile(r"<[^>]+>")
_STYLE = re.compile(r"(?is)<(script|style).*?</\1>")
_BR = re.compile(r"(?i)<br\s*/?>|</p>|</div>|</tr>")
_WS = re.compile(r"[ \t\u00a0]+")


def decode_header_value(value: str | None) -> str:
    if not value:
        return ""
    try:
        parts = decode_header(value)
    except Exception:
        return str(value)
    out = []
    for text, charset in parts:
        if isinstance(text, bytes):
            for enc in (charset, "utf-8", "gb18030", "latin-1"):
                if not enc:
                    continue
                try:
                    out.append(text.decode(enc, errors="replace"))
                    break
                except (LookupError, UnicodeDecodeError):
                    continue
            else:
                out.append(text.decode("utf-8", errors="replace"))
        else:
            out.append(text)
    return "".join(out).strip()


def parse_address(value: str | None) -> tuple[str, str]:
    """返回 (显示名, 地址)。"""
    if not value:
        return "", ""
    name, addr = email.utils.parseaddr(decode_header_value(value))
    addr = (addr or "").strip()
    name = (name or "").strip().strip('"')
    if not name:
        name = addr.split("@")[0] if addr else ""
    return name, addr


def split_addresses(value: str | None) -> list[tuple[str, str]]:
    if not value:
        return []
    out = []
    for raw in decode_header_value(value).replace(";", ",").split(","):
        raw = raw.strip()
        if not raw:
            continue
        name, addr = email.utils.parseaddr(raw)
        if addr or name:
            out.append((name.strip() or addr, addr.strip()))
    return out


def html_to_text(html_text: str) -> str:
    if not html_text:
        return ""
    t = _STYLE.sub(" ", html_text)
    t = _BR.sub("\n", t)
    t = _TAG.sub(" ", t)
    t = html.unescape(t)
    t = _WS.sub(" ", t)
    lines = [ln.strip() for ln in t.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def snippet_of(text: str, limit: int = 160) -> str:
    flat = _WS.sub(" ", (text or "").replace("\r", " ").replace("\n", " ")).strip()
    return flat[:limit]


def _ts(value: str | None, fallback: float | None = None) -> int:
    if not value:
        return int(fallback or 0)
    try:
        dt = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return int(fallback or 0)
    if dt is None:
        return int(fallback or 0)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


class ParsedMail(dict):
    """解析结果的轻量字典，方便直接喂给 Store.upsert_message。"""


def describe_part(part) -> dict | None:
    filename = part.get_filename()
    disp = (part.get_content_disposition() or "").lower()
    if not filename and disp != "attachment":
        return None
    payload = part.get_payload(decode=True) or b""
    return {
        "filename": decode_header_value(filename) or "附件",
        "size": len(payload),
        "mime": part.get_content_type(),
        "part": str(part.get("Content-ID") or ""),
        "_payload": payload,
    }


def parse_mail(raw: bytes, keep_attachments: bool = False) -> dict:
    """把 RFC822 原始邮件解析成入库用的字典。"""
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    subject = decode_header_value(msg.get("Subject"))
    from_name, from_addr = parse_address(msg.get("From"))
    to_list = split_addresses(msg.get("To"))
    cc_list = split_addresses(msg.get("Cc"))
    to_addrs = ", ".join(a or n for n, a in to_list)
    cc_addrs = ", ".join(a or n for n, a in cc_list)
    date_ts = _ts(msg.get("Date"))

    text_parts, html_parts, attachments = [], [], []
    for part in msg.walk():
        if part.get_content_maintype() == "multipart":
            continue
        info = describe_part(part)
        if info is not None:
            if keep_attachments:
                attachments.append(info)
            else:
                attachments.append({k: v for k, v in info.items() if k != "_payload"})
            continue
        ctype = part.get_content_type()
        if ctype == "text/plain":
            try:
                text_parts.append(part.get_content())
            except Exception:
                payload = part.get_payload(decode=True) or b""
                text_parts.append(payload.decode(part.get_content_charset() or "utf-8", errors="replace"))
        elif ctype == "text/html":
            try:
                html_parts.append(part.get_content())
            except Exception:
                payload = part.get_payload(decode=True) or b""
                html_parts.append(payload.decode(part.get_content_charset() or "utf-8", errors="replace"))

    body_html = "\n".join(p for p in html_parts if p)
    body_text = "\n".join(p for p in text_parts if p)
    if not body_text and body_html:
        body_text = html_to_text(body_html)

    return {
        "message_id": (msg.get("Message-ID") or "").strip(),
        "subject": subject,
        "from_name": from_name,
        "from_addr": from_addr,
        "to_addrs": to_addrs,
        "cc_addrs": cc_addrs,
        "to_me": 1,
        "date_ts": date_ts,
        "body_text": body_text,
        "body_html": body_html,
        "snippet": snippet_of(body_text or html_to_text(body_html)),
        "has_attachment": 1 if attachments else 0,
        "attachments": attachments,
        "list_id": (msg.get("List-Id") or "").strip(),
        "references": (msg.get("References") or "").strip(),
    }


def parse_header_block(raw: bytes) -> dict:
    """只解析头部（同步列表用）。"""
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    from_name, from_addr = parse_address(msg.get("From"))
    return {
        "subject": decode_header_value(msg.get("Subject")),
        "from_name": from_name,
        "from_addr": from_addr,
        "to_addrs": ", ".join(a or n for n, a in split_addresses(msg.get("To"))),
        "cc_addrs": ", ".join(a or n for n, a in split_addresses(msg.get("Cc"))),
        "date_ts": _ts(msg.get("Date")),
        "message_id": (msg.get("Message-ID") or "").strip(),
        "content_type": (msg.get("Content-Type") or "").split(";")[0].strip().lower(),
    }


def fmt_size(size: int) -> str:
    n = float(size or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def fmt_date(ts: int) -> str:
    if not ts:
        return ""
    dt = datetime.fromtimestamp(ts)
    now = datetime.now()
    if dt.date() == now.date():
        return dt.strftime("%H:%M")
    if dt.year == now.year:
        return dt.strftime("%m-%d")
    return dt.strftime("%Y-%m-%d")


def fmt_full_date(ts: int) -> str:
    if not ts:
        return ""
    return datetime.fromtimestamp(ts).strftime("%Y年%m月%d日 %H:%M")


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def unb64(text: str) -> bytes:
    try:
        return base64.b64decode(text)
    except (binascii.Error, ValueError):
        return b""
