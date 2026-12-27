"""把一封邮件导出成整张长图（长截图）或 PDF。

长截图：忠于当前配色（所见即所得，直接发群里/存着）；
PDF：固定白底深字（便于打印和转发）。
两个都走同一份 QTextDocument，用的是阅读区那套排版（widgets.wrap_body）。
"""

from __future__ import annotations

import os
import re

from PyQt6.QtCore import QMarginsF, QRectF, QSizeF
from PyQt6.QtGui import QColor, QImage, QPageLayout, QPageSize, QPainter, QPdfWriter, QTextDocument
from PyQt6.QtWidgets import QFileDialog

from ..mailparse import fmt_full_date
from . import theme
from .widgets import wrap_body

_DEFAULT_WIDTH = 880
MAX_PAGE_PX = 40000


def _escape(text: str) -> str:
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def header_html(row: dict, palette: dict) -> str:
    """长图 / PDF 顶上的邮件头：主题 + 发件人 + 时间 + 该邮件的备注与标签。"""
    p = palette
    subject = _escape(row.get("subject") or "（无主题）")
    who = _escape(row.get("from_name") or "")
    addr = _escape(row.get("from_addr") or "")
    sender = f"{who} &lt;{addr}&gt;" if who and addr else (who or addr)
    when = _escape(fmt_full_date(int(row.get("date_ts") or 0)))
    account = _escape(row.get("account_email") or "")
    bits = [x for x in (sender, when, ("来自 " + account) if account else "") if x]
    note = _escape(row.get("note") or "")
    labels = [x.strip() for x in (row.get("labels") or "").split(",") if x.strip()]
    label_html = ""
    if labels:
        label_html = (
            f"<div style='margin-top:6px;'>"
            + " ".join(
                f"<span style='background:{p['accent_soft']}; color:{p['accent']}; "
                f"padding:1px 7px; border-radius:8px; font-size:12px;'>#{_escape(x)}</span>"
                for x in labels
            )
            + "</div>"
        )
    note_html = ""
    if note:
        note_html = (
            f"<div style='margin-top:8px; padding:7px 10px; background:{p['hover']}; "
            f"border-left:3px solid {p['accent']}; border-radius:4px; font-size:13px;'>"
            f"备注：{note.replace(chr(10), '<br>')}</div>"
        )
    return (
        f"<div style='border-bottom:1px solid {p['border']}; padding-bottom:12px; margin-bottom:16px;'>"
        f"<div style='font-size:19px; font-weight:700; color:{p['text']};'>{subject}</div>"
        f"<div style='color:{p['text_sub']}; font-size:12px; margin-top:7px;'>"
        f"{' &nbsp;·&nbsp; '.join(bits)}</div>{label_html}{note_html}</div>"
    )


def body_document(row: dict, body_html: str, body_text: str, palette: dict,
                  width: int = _DEFAULT_WIDTH) -> QTextDocument:
    """按给定配色生成一份独立文档（不动阅读区里那份）。"""
    if body_html and body_html.strip():
        body = wrap_body(body_html, palette)
    elif body_text:
        body = wrap_body(
            f"<div style='white-space:pre-wrap;'>{_escape(body_text).replace(chr(10), '<br>')}</div>",
            palette,
        )
    else:
        body = f"<div style='color:{palette['text_sub']}'>（这封邮件没有可显示的正文）</div>"
    doc = QTextDocument()
    doc.setDocumentMargin(14)
    doc.setHtml(f"<div style='color:{palette['text']};'>{header_html(row, palette)}{body}</div>")
    doc.setTextWidth(width)
    doc.setPageSize(QSizeF(width, MAX_PAGE_PX))
    return doc


def render_image(doc: QTextDocument, palette: dict, scale: float = 2.0) -> QImage:
    """把文档整条渲染成一张图（2x 取样，发出去不糊）。"""
    width = int(doc.textWidth())
    height = min(int(doc.size().height()) + 4, MAX_PAGE_PX)
    scale = max(1.0, float(scale))
    img = QImage(int(width * scale), max(1, int(height * scale)), QImage.Format.Format_RGB32)
    img.fill(QColor(palette["reader_bg"]))
    painter = QPainter(img)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    painter.scale(scale, scale)
    doc.drawContents(painter, QRectF(0, 0, width, height))
    painter.end()
    return img


def save_png(doc: QTextDocument, palette: dict, path: str, scale: float = 2.0) -> str:
    img = render_image(doc, palette, scale=scale)
    if not img.save(path, "PNG"):
        raise OSError("图片写入失败：" + path)
    return path


def save_pdf(doc: QTextDocument, path: str, title: str = "") -> str:
    """白底 A4 PDF：先按明亮配色重排一份，再交给 QPdfWriter 分页输出。"""
    writer = QPdfWriter(path)
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setPageMargins(QMarginsF(12, 12, 12, 12), QPageLayout.Unit.Millimeter)
    writer.setResolution(300)
    if title:
        writer.setTitle(title)
    printable = doc.clone()
    # 页大小交给 QPdfWriter，文档自身不设页面限制（否则只会打出一页超长页）
    printable.setPageSize(QSizeF(0, 0))
    printer = getattr(printable, "print_", None) or getattr(printable, "print", None)
    if printer is None:  # 兜底：老 PyQt 没有 print_ 就自己分页画
        raise OSError("当前 Qt 版本不支持直接打印文档")
    printer(writer)
    return path


def safe_file_name(text: str, default: str = "邮件") -> str:
    """把主题裁成能当文件名的样子，去掉 Windows 不允许的字符。"""
    name = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", (text or "").strip())
    name = name.strip(" ._")
    return (name or default)[:80]


def ask_png_path(parent, default_name: str) -> str:
    path, _ = QFileDialog.getSaveFileName(parent, "保存长截图", default_name, "PNG 图片 (*.png)")
    if not path:
        return ""
    return path if path.lower().endswith(".png") else path + ".png"


def ask_pdf_path(parent, default_name: str) -> str:
    path, _ = QFileDialog.getSaveFileName(parent, "导出 PDF", default_name, "PDF 文件 (*.pdf)")
    if not path:
        return ""
    return path if path.lower().endswith(".pdf") else path + ".pdf"


def light_palette() -> dict:
    """导出 PDF 用的白底版配色（暗黑主题下也能打印）。"""
    return theme.resolve("light", "classic")


def dir_size(paths) -> int:
    total = 0
    for one in paths or []:
        try:
            total += os.path.getsize(one)
        except OSError:
            pass
    return total
