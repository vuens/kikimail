"""列表模型、行绘制、正文阅读器与几个小控件。"""

from __future__ import annotations

import re
from html import escape as html_escape

from PyQt6.QtCore import (
    QAbstractListModel, QModelIndex, QPointF, QRect, QRectF, QSize, Qt, pyqtSignal,
)
from PyQt6.QtGui import (
    QBrush, QColor, QFont, QFontMetrics, QIcon, QPainter, QPen, QPixmap, QPolygonF,
)
from PyQt6.QtWidgets import (
    QListView, QProxyStyle, QStyle, QStyledItemDelegate, QTextBrowser, QWidget,
)

from ..mailparse import fmt_date


def app_icon(size: int = 64) -> QIcon:
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#2f6fed"))
    p.drawRoundedRect(QRectF(1, 1, size - 2, size - 2), size * 0.24, size * 0.24)
    p.setPen(QPen(QColor("#ffffff"), max(2.0, size * 0.06)))
    rect = QRectF(size * 0.22, size * 0.3, size * 0.56, size * 0.4)
    p.drawRoundedRect(rect, size * 0.05, size * 0.05)
    p.drawLine(rect.topLeft() + QRectF(0, size * 0.03, 0, 0).topLeft(),
               rect.center())
    p.drawLine(rect.center(), rect.topRight() + QRectF(0, size * 0.03, 0, 0).topLeft())
    p.end()
    return QIcon(pm)


def dot_icon(color: str, size: int = 14) -> QIcon:
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    p.drawEllipse(1, 1, size - 2, size - 2)
    p.end()
    return QIcon(pm)


def badge_icon(count: int, size: int = 64) -> QIcon:
    """托盘图标：右下角叠未读数；count<=0 时返回普通图标。"""
    base = app_icon(size).pixmap(size, size)
    if int(count or 0) <= 0:
        return QIcon(base)
    pm = QPixmap(base)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    text = "99+" if count > 99 else str(int(count))
    font = QFont("Microsoft YaHei UI")
    font.setBold(True)
    font.setPointSizeF(max(6.0, size * 0.3))
    painter.setFont(font)
    metrics = QFontMetrics(font)
    width = max(size * 0.46, metrics.horizontalAdvance(text) + size * 0.16)
    height = size * 0.44
    rect = QRectF(size - width, size - height, width, height)
    painter.setPen(QPen(QColor("#ffffff"), max(1.0, size * 0.028)))
    painter.setBrush(QColor("#e5484d"))
    painter.drawRoundedRect(rect, height / 2, height / 2)
    painter.setPen(QColor("#ffffff"))
    painter.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), text)
    painter.end()
    return QIcon(pm)


class BigBranchStyle(QProxyStyle):
    """侧栏账户前面的展开三角自己画，比系统默认那个大一圈、颜色跟主题走。"""

    def drawPrimitive(self, element, option, painter, widget=None):  # noqa: N802
        if element == QStyle.PrimitiveElement.PE_IndicatorBranch:
            state = option.state
            if not (state & QStyle.StateFlag.State_Children):
                return
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            rect = option.rect
            span = max(7.0, min(13.0, min(rect.width(), rect.height()) * 0.55))
            half = span / 2
            cx, cy = rect.center().x() + 0.5, rect.center().y() + 0.5
            if state & QStyle.StateFlag.State_Selected:
                color = option.palette.highlightedText().color()
            else:
                color = option.palette.text().color()
                color.setAlpha(200)
            if state & QStyle.StateFlag.State_Open:
                poly = QPolygonF([QPointF(cx - half, cy - half * 0.55),
                                  QPointF(cx + half, cy - half * 0.55),
                                  QPointF(cx, cy + half * 0.95)])
            else:
                poly = QPolygonF([QPointF(cx - half * 0.55, cy - half),
                                  QPointF(cx - half * 0.55, cy + half),
                                  QPointF(cx + half * 0.95, cy)])
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(color))
            painter.drawPolygon(poly)
            painter.restore()
            return
        super().drawPrimitive(element, option, painter, widget)


class MessageModel(QAbstractListModel):
    def __init__(self, palette: dict, parent=None):
        super().__init__(parent)
        self.p = palette
        self.rows: list[dict] = []

    def set_rows(self, rows: list[dict]):
        self.beginResetModel()
        self.rows = rows or []
        self.endResetModel()

    def row_at(self, index: QModelIndex) -> dict | None:
        if not index.isValid() or index.row() >= len(self.rows):
            return None
        return self.rows[index.row()]

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row = self.rows[index.row()]
        if role == Qt.ItemDataRole.UserRole:
            return row
        if role == Qt.ItemDataRole.ToolTipRole:
            return f"{row.get('subject','')}\n{row.get('from_name','')} <{row.get('from_addr','')}>"
        return None


class MessageDelegate(QStyledItemDelegate):
    ROW_H = 84

    def __init__(self, palette: dict, parent=None):
        super().__init__(parent)
        self.p = palette

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return QSize(option.rect.width(), self.ROW_H)

    def paint(self, painter: QPainter, option, index):  # noqa: N802
        row = index.data(Qt.ItemDataRole.UserRole) or {}
        p = self.p
        r = QRect(option.rect)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hover = bool(option.state & QStyle.StateFlag.State_MouseOver)
        bg = QColor(p["accent_soft"] if selected else (p["hover"] if hover else p["panel"]))
        painter.fillRect(r, bg)

        unseen = not int(row.get("seen") or 0)
        if selected:
            painter.fillRect(QRect(r.left(), r.top(), 3, r.height()), QColor(p["accent"]))
        else:
            painter.fillRect(QRect(r.left(), r.top(), 3, r.height()), QColor(row.get("account_color") or p["accent"]))

        if unseen:
            painter.setBrush(QColor(p["accent"]))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(r.left() + 12, r.top() + 20, 6, 6)

        left = r.left() + 26
        right = r.right() - 14
        width = right - left

        base = QFont(option.font)
        f_sender = QFont(base)
        f_sender.setPointSizeF(base.pointSizeF() * 1.0)
        f_sender.setBold(unseen)
        f_date = QFont(base)
        f_date.setPointSizeF(base.pointSizeF() * 0.86)
        f_subject = QFont(base)
        f_subject.setPointSizeF(base.pointSizeF() * 0.96)
        f_subject.setBold(unseen)
        f_snippet = QFont(base)
        f_snippet.setPointSizeF(base.pointSizeF() * 0.88)

        date_text = fmt_date(int(row.get("date_ts") or 0))
        fm_date = QFontMetrics(f_date)
        date_w = fm_date.horizontalAdvance(date_text) + 4
        painter.setFont(f_date)
        painter.setPen(QColor(p["text_sub"]))
        painter.drawText(QRect(right - date_w, r.top() + 12, date_w, 18),
                         int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), date_text)

        sender = row.get("from_name") or row.get("from_addr") or "（未知发件人）"
        count = int(row.get("count") or 1)
        badge_w = 0
        if count > 1:
            badge_text = str(count)
            f_badge = QFont(base)
            f_badge.setPointSizeF(base.pointSizeF() * 0.8)
            fm_b = QFontMetrics(f_badge)
            badge_w = max(20, fm_b.horizontalAdvance(badge_text) + 12)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(p["border"]))
            painter.drawRoundedRect(QRectF(right - date_w - badge_w - 8, r.top() + 14, badge_w, 16), 8, 8)
            painter.setFont(f_badge)
            painter.setPen(QColor(p["text_mid"]))
            painter.drawText(QRect(right - date_w - badge_w - 8, r.top() + 14, badge_w, 16),
                             int(Qt.AlignmentFlag.AlignCenter), badge_text)

        fm_sender = QFontMetrics(f_sender)
        sender_rect = QRect(left, r.top() + 9, width - date_w - badge_w - 16, 22)
        painter.setFont(f_sender)
        painter.setPen(QColor(p["text"] if unseen else p["text_mid"]))
        painter.drawText(sender_rect, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                         fm_sender.elidedText(sender, Qt.TextElideMode.ElideRight, sender_rect.width()))

        subject = row.get("subject") or "（无主题）"
        prefix = "★ " if int(row.get("flagged") or 0) else ""
        labels = [x for x in (row.get("labels") or "").split(",") if x]
        label_text = " ".join(f"#{x}" for x in labels[:2])
        sub_rect = QRect(left, r.top() + 33, width, 21)
        painter.setFont(f_subject)
        painter.setPen(QColor(p["text"] if unseen else p["text_mid"]))
        text = prefix + subject + (("   " + label_text) if label_text else "")
        fm_sub = QFontMetrics(f_subject)
        painter.drawText(sub_rect, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                         fm_sub.elidedText(text, Qt.TextElideMode.ElideRight, sub_rect.width()))

        snippet = row.get("snippet") or ""
        snip_left = left
        if int(row.get("has_attachment") or 0):
            chip = QRect(left, r.top() + 56, 18, 16)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(p["border"]))
            painter.drawRoundedRect(QRectF(chip), 4, 4)
            f_chip = QFont(base)
            f_chip.setPointSizeF(max(7.0, base.pointSizeF() * 0.74))
            painter.setFont(f_chip)
            painter.setPen(QColor(p["text_mid"]))
            painter.drawText(chip, int(Qt.AlignmentFlag.AlignCenter), "附")
            snip_left = left + 24
        if snippet:
            snip_rect = QRect(snip_left, r.top() + 55, width - (snip_left - left), 20)
            painter.setFont(f_snippet)
            painter.setPen(QColor(p["text_sub"]))
            fm_snip = QFontMetrics(f_snippet)
            painter.drawText(snip_rect, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                             fm_snip.elidedText(snippet, Qt.TextElideMode.ElideRight, snip_rect.width()))

        painter.setPen(QPen(QColor(p["border"]), 1))
        painter.drawLine(r.left() + 14, r.bottom(), r.right() - 6, r.bottom())
        painter.restore()


class MessageListView(QListView):
    mail_activated = pyqtSignal(dict)
    mail_selected = pyqtSignal(dict)

    def __init__(self, palette: dict, parent=None):
        super().__init__(parent)
        self.p = palette
        self.model_ = MessageModel(palette, self)
        self.setModel(self.model_)
        self.setItemDelegate(MessageDelegate(palette, self))
        self.setMouseTracking(True)
        self.setUniformItemSizes(True)
        self.setSelectionMode(QListView.SelectionMode.SingleSelection)
        self.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFrameShape(QListView.Shape.NoFrame)
        self.setStyleSheet(f"QListView {{ background: {palette['panel']}; border: none; }}")
        self.doubleClicked.connect(self._on_double)
        if self.selectionModel() is not None:
            self.selectionModel().currentChanged.connect(self._on_current)

    def apply_palette(self, palette: dict):
        self.p = palette
        self.setItemDelegate(MessageDelegate(palette, self))
        self.setStyleSheet(f"QListView {{ background: {palette['panel']}; border: none; }}")
        self.update()

    def set_rows(self, rows: list[dict], keep_id: int | None = None):
        self.model_.set_rows(rows)
        if keep_id is not None:
            for i, row in enumerate(rows):
                if int(row.get("id") or 0) == keep_id:
                    self.setCurrentIndex(self.model_.index(i, 0))
                    return

    def current_row(self) -> dict | None:
        return self.model_.row_at(self.currentIndex())

    def _on_current(self, current: QModelIndex, _previous: QModelIndex):
        row = self.model_.row_at(current)
        if row:
            self.mail_selected.emit(row)

    def _on_double(self, index: QModelIndex):
        row = self.model_.row_at(index)
        if row:
            self.mail_activated.emit(row)


class MailReader(QTextBrowser):
    """只显示，不执行脚本；远程图片默认拦截。"""

    def __init__(self, palette: dict, parent=None):
        super().__init__(parent)
        self.p = palette
        self.allow_remote = False
        self.setOpenExternalLinks(True)
        self.setOpenLinks(False)
        self.setFrameShape(QTextBrowser.Shape.NoFrame)
        self.document().setDocumentMargin(10)
        self.apply_palette(palette)

    def apply_palette(self, palette: dict):
        self.p = palette
        self.setStyleSheet(
            f"QTextBrowser {{ background: {palette['reader_bg']}; border: none; "
            f"color: {palette['text']}; padding: 2px 12px; }}"
        )

    def loadResource(self, type_: int, url):  # noqa: N802
        text = url.toString() if hasattr(url, "toString") else str(url)
        if re.match(r"^(https?:)?//", text) and not self.allow_remote:
            return None
        return super().loadResource(type_, url)

    def show_mail(self, row: dict | None, body_html: str = "", body_text: str = "",
                  loading: bool = False, translation: str = "", translation_lang: str = ""):
        if row is None:
            self.setHtml(
                f"<div style='color:{self.p['text_sub']}; margin-top:60px; text-align:center;'>"
                f"选择左侧邮件开始阅读</div>"
            )
            return
        if loading:
            self.setHtml(
                f"<div style='color:{self.p['text_sub']}; margin-top:40px;'>正在下载正文…</div>"
            )
            return
        head = self._translation_panel(translation, translation_lang) if translation else ""
        if body_html and body_html.strip():
            self.setHtml(head + self._wrap(body_html))
        elif body_text:
            self.setHtml(head + self._wrap(
                f"<div style='white-space:pre-wrap;'>{html_escape(body_text)}</div>"))
        elif head:
            self.setHtml(head)
        else:
            self.setHtml(f"<div style='color:{self.p['text_sub']}'>（这封邮件没有可显示的正文）</div>")

    def _translation_panel(self, text: str, lang: str = "") -> str:
        label = f"译文 · {lang}" if lang else "译文"
        body = html_escape(text).replace("\n", "<br>")
        return (
            f"<div style='border-left:3px solid {self.p['accent']}; background:{self.p['hover']}; "
            f"padding:10px 14px; margin:2px 0 16px 0; border-radius:4px;'>"
            f"<div style='color:{self.p['text_sub']}; font-size:12px; margin-bottom:6px;'>{label}</div>"
            f"<div style='font-size:14px; line-height:1.75;'>{body}</div></div>"
            f"<div style='color:{self.p['text_sub']}; font-size:12px; margin:0 0 6px 0;'>原文</div>"
        )

    def _wrap(self, html: str) -> str:
        base = f"""
        <style>
          body {{ font-size: 14px; line-height: 1.6; color: {self.p['text']}; }}
          img {{ max-width: 100%; }}
          table {{ max-width: 100%; }}
          blockquote {{ color: {self.p['text_mid']}; border-left: 3px solid {self.p['border']};
                        margin-left: 4px; padding-left: 10px; }}
          a {{ color: {self.p['accent']}; }}
          pre {{ white-space: pre-wrap; }}
        </style>
        """
        return base + html
