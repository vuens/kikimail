"""聚合（会话 / 发件人）视图的阅读页排版。

一页里放同一组的多封邮件：新的在上，第一封默认展开成「头像 + 发件人 + 发至/收起 + 时间」
加一张灰色详情卡（发件人 / 收件人 / 主题 / 时间）和正文；其余各封只留一行，点一行就换成
那封展开，其余收起（同时只展开一封）。折叠行的链接是 `km-show:<邮件 id>`，展开后的
「收起」是 `km-hide:<邮件 id>`，由主窗口拦下来重新渲染，不会真的去导航。
"""

from __future__ import annotations

from datetime import datetime
from html import escape

from .darkmail import darken_html

SHOW_PREFIX = "km-show:"
HIDE_PREFIX = "km-hide:"


def _stamp(ts: int) -> str:
    """展开那封右上角的时间：2026/12/26 19:04。"""
    if not ts:
        return ""
    return datetime.fromtimestamp(int(ts)).strftime("%Y/%m/%d %H:%M")


def _short_stamp(ts: int) -> str:
    """折叠行右侧的时间：今天只给时:分，其余给 月/日 时:分。"""
    if not ts:
        return ""
    dt = datetime.fromtimestamp(int(ts))
    if dt.date() == datetime.now().date():
        return dt.strftime("%H:%M")
    return dt.strftime("%m/%d %H:%M")


def who_of(row: dict) -> str:
    return (row.get("from_name") or row.get("from_addr") or "（未知发件人）").strip()


def initial_of(text: str) -> str:
    """头像上的那个字：中文取首字，英文取首字母大写。"""
    for ch in (text or "").strip():
        if not ch.strip() or ch in "<>\"'":
            continue
        return ch.upper() if ch.isascii() else ch
    return "?"


def order_rows(rows: list[dict]) -> list[dict]:
    """新的在上、老的在下。"""
    return sorted(rows, key=lambda r: int(r.get("date_ts") or 0), reverse=True)


def _avatar(color: str, text: str) -> str:
    return (
        f"<table cellspacing='0' cellpadding='0' width='30'><tr>"
        f"<td width='30' align='center' bgcolor='{color}'>"
        f"<font color='#ffffff'><b>{escape(initial_of(text))}</b></font>"
        f"</td></tr></table>"
    )


def _detail_card(p: dict, row: dict) -> str:
    from_addr = row.get("from_addr") or ""
    from_name = row.get("from_name") or ""
    sender = f"{from_name} <{from_addr}>" if from_name and from_addr else (from_addr or from_name)
    lines = [
        ("发件人", sender),
        ("收件人", row.get("to_addrs") or "本人"),
        ("主题", row.get("subject") or "（无主题）"),
        ("时间", _stamp(int(row.get("date_ts") or 0))),
    ]
    cells = []
    for label, value in lines:
        cells.append(
            f"<tr>"
            f"<td width='58' valign='top' bgcolor='{p['panel_alt']}'>"
            f"<font color='{p['text_sub']}' size='2'>{label}</font></td>"
            f"<td bgcolor='{p['panel_alt']}'>"
            f"<font color='{p['text_mid']}' size='2'>{escape(str(value))}</font></td>"
            f"</tr>"
        )
    return (
        f"<table width='100%' cellspacing='0' cellpadding='5'>"
        + "".join(cells)
        + "</table>"
    )


def _body_of(row: dict, p: dict | None = None) -> str:
    html = (row.get("body_html") or "").strip()
    if html:
        # 聚合页的正文也走暗色处理，否则白底深字会直接糊在深色页面上
        return darken_html(html, p) if p else html
    text = (row.get("body_text") or "").strip()
    if text:
        return f"<div style='white-space:pre-wrap;'>{escape(text)}</div>"
    return ""


def _expanded(p: dict, row: dict, color: str, loading: bool) -> str:
    mid = int(row["id"])
    who = who_of(row)
    addr = row.get("from_addr") or ""
    when = _stamp(int(row.get("date_ts") or 0))
    to_line = row.get("to_addrs") or "本人"
    head = (
        f"<table width='100%' cellspacing='0' cellpadding='4'><tr>"
        f"<td width='34' valign='top'>{_avatar(color, who)}</td>"
        f"<td>"
        f"<div style='font-size:14px; font-weight:600; color:{p['text']};'>{escape(who)}"
        f"<font color='{p['text_sub']}' size='2'>　{escape(addr)}</font></div>"
        f"<div style='font-size:12px; color:{p['text_sub']};'>发至 {escape(to_line)}　"
        f"<a href='{HIDE_PREFIX}{mid}' style='color:{p['accent']}; text-decoration:none;'>收起</a></div>"
        f"</td>"
        f"<td align='right' valign='top'>"
        f"<font color='{p['text_sub']}' size='2'>{escape(when)}</font></td>"
        f"</tr></table>"
    )
    body = _body_of(row, p)
    if body:
        content = f"<div style='margin:2px 0 4px 0;'>{body}</div>"
    elif loading:
        content = f"<div style='color:{p['text_sub']}; font-size:12px;'>正在下载正文…</div>"
    else:
        content = (
            f"<div style='color:{p['text_sub']}; font-size:12px;'>"
            f"（这封的正文还没下载，点它那一行会去服务器拉取）</div>"
        )
    return head + _detail_card(p, row) + content


def _collapsed(p: dict, row: dict, color: str) -> str:
    mid = int(row["id"])
    who = who_of(row)
    subject = row.get("subject") or "（无主题）"
    when = _short_stamp(int(row.get("date_ts") or 0))
    unread = not int(row.get("seen") or 0)
    name_tag = f"<b>{escape(who)}</b>" if unread else escape(who)
    subj = f"<b>{escape(subject)}</b>" if unread else escape(subject)
    attach = "　▤" if int(row.get("has_attachment") or 0) else ""
    return (
        f"<table width='100%' cellspacing='0' cellpadding='6'><tr>"
        f"<td width='34' valign='middle'>{_avatar(color, who)}</td>"
        f"<td>"
        f"<a href='{SHOW_PREFIX}{mid}' style='color:{p['text']}; text-decoration:none;'>{name_tag}</a>"
        f"<a href='{SHOW_PREFIX}{mid}' style='color:{p['text_mid']}; text-decoration:none;'>"
        f"　{subj}{attach}</a></td>"
        f"<td align='right' valign='middle'>"
        f"<a href='{SHOW_PREFIX}{mid}' style='color:{p['text_sub']}; text-decoration:none;'>"
        f"{escape(when)}</a></td>"
        f"</tr></table>"
    )


def build_thread_html(p: dict, rows: list[dict], expanded_id: int = 0,
                      colors: dict | None = None, loading_id: int = 0) -> tuple[str, str]:
    """返回 (标题, HTML)。expanded_id 为 0 时默认展开最上面（最新）那封。"""
    colors = colors or {}
    ordered = order_rows(rows)
    if not ordered:
        return "", f"<div style='color:{p['text_sub']}'>没有可显示的邮件</div>"
    title = f"{who_of(ordered[0])} 的所有邮件"
    ids = [int(r["id"]) for r in ordered]
    if expanded_id not in ids:
        expanded_id = ids[0]
    parts = [
        f"<div style='font-size:16px; font-weight:600; color:{p['text']}; margin:0 0 4px 0;'>"
        f"{escape(title)}</div>",
        f"<div style='font-size:12px; color:{p['text_sub']}; margin:0 0 10px 0;'>"
        f"共 {len(ordered)} 封 · 新的在上 · 点任意一行展开，同时只留一封</div>",
    ]
    for idx, row in enumerate(ordered):
        mid = int(row["id"])
        color = (row.get("account_color")
                 or colors.get(int(row.get("account_id") or 0))
                 or p["accent"])
        if mid == expanded_id:
            parts.append(_expanded(p, row, color, loading=mid == int(loading_id or 0)))
        else:
            parts.append(_collapsed(p, row, color))
        if idx != len(ordered) - 1:
            parts.append("<hr>")
    return title, "".join(parts)


def parse_link(link: str) -> tuple[str, int]:
    """把 km-show:12 / km-hide:12 拆成 ("show"|"hide", 12)。"""
    for kind, prefix in (("show", SHOW_PREFIX), ("hide", HIDE_PREFIX)):
        if link.startswith(prefix):
            try:
                return kind, int(link[len(prefix):])
            except ValueError:
                return kind, 0
    return "", 0
