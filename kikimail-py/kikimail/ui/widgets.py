"""列表模型、行绘制、正文阅读器与几个小控件。"""

from __future__ import annotations

import re
from html import escape as html_escape

from PyQt6.QtCore import (
    QAbstractListModel, QModelIndex, QPointF, QRect, QRectF, QSize, Qt, QTimer, pyqtSignal,
)
from PyQt6.QtGui import (
    QBrush, QColor, QDesktopServices, QFont, QFontMetrics, QGuiApplication, QIcon, QPainter,
    QPainterPath, QPen, QPixmap, QPolygonF,
)
from PyQt6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLayout, QListView, QMenu, QProxyStyle, QPushButton,
    QSizePolicy, QStyle, QStyledItemDelegate, QTextBrowser, QToolButton, QTreeWidget,
    QVBoxLayout, QWidget,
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


def line_icon(kind: str, color: str, size: int = 18) -> QIcon:
    """侧栏聚合视图的线条图标：单色细线，跟网易邮箱大师「快捷视图」一个味道。

    统一按 18×18 的坐标系画，再缩放到目标尺寸，2 倍图避免高分屏发虚。
    """
    pm = QPixmap(size * 2, size * 2)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(QColor(color))
    pen.setWidthF(1.5)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.scale(size / 18.0, size / 18.0)

    if kind == "inbox":
        p.drawRoundedRect(QRectF(1.8, 4.4, 14.4, 10.0), 2.0, 2.0)
        path = QPainterPath(QPointF(2.4, 5.8))
        path.lineTo(9.0, 10.4)
        path.lineTo(15.6, 5.8)
        p.drawPath(path)
    elif kind == "unread":
        p.drawEllipse(QPointF(9.0, 9.0), 6.3, 6.3)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(color))
        p.drawEllipse(QPointF(9.0, 9.0), 2.5, 2.5)
    elif kind == "todo":
        p.drawRoundedRect(QRectF(2.6, 2.8, 12.8, 12.4), 2.4, 2.4)
        path = QPainterPath(QPointF(5.8, 9.2))
        path.lineTo(8.2, 11.6)
        path.lineTo(12.4, 6.6)
        p.drawPath(path)
    elif kind == "flag":
        p.drawLine(QPointF(5.2, 2.6), QPointF(5.2, 15.4))
        path = QPainterPath(QPointF(5.2, 3.4))
        path.lineTo(13.6, 3.4)
        path.lineTo(13.6, 9.2)
        path.lineTo(5.2, 9.2)
        path.closeSubpath()
        p.drawPath(path)
    elif kind == "attach":
        p.save()
        p.translate(9.0, 9.0)
        p.rotate(-38)
        p.drawRoundedRect(QRectF(-1.9, -5.6, 3.8, 11.2), 1.9, 1.9)
        p.drawRoundedRect(QRectF(1.0, -2.4, 2.6, 5.0), 1.3, 1.3)
        p.restore()
    elif kind == "clock":
        p.drawEllipse(QPointF(9.0, 9.0), 6.4, 6.4)
        p.drawLine(QPointF(9.0, 5.2), QPointF(9.0, 9.0))
        p.drawLine(QPointF(9.0, 9.0), QPointF(11.9, 10.6))
    elif kind == "all":
        p.drawRoundedRect(QRectF(2.0, 6.4, 14.0, 9.0), 1.8, 1.8)
        p.drawLine(QPointF(4.2, 4.4), QPointF(13.8, 4.4))
        p.drawLine(QPointF(6.2, 2.4), QPointF(11.8, 2.4))
    elif kind == "junk":
        p.drawEllipse(QPointF(9.0, 9.0), 6.6, 6.6)
        p.drawLine(QPointF(5.0, 5.0), QPointF(13.0, 13.0))
    elif kind == "person":
        # 账户：圆头 + 肩膀
        p.drawEllipse(QPointF(9.0, 6.3), 3.1, 3.1)
        path = QPainterPath(QPointF(3.4, 15.0))
        path.cubicTo(3.6, 11.4, 5.9, 9.8, 9.0, 9.8)
        path.cubicTo(12.1, 9.8, 14.4, 11.4, 14.6, 15.0)
        p.drawPath(path)
    elif kind == "gear":
        # 设置：中间一个圈，外面一圈齿
        p.drawEllipse(QPointF(9.0, 9.0), 2.4, 2.4)
        p.drawEllipse(QPointF(9.0, 9.0), 5.9, 5.9)
        for i in range(8):
            ang = i * 3.14159265 / 4.0
            import math as _m
            x1, y1 = 9.0 + 5.9 * _m.cos(ang), 9.0 + 5.9 * _m.sin(ang)
            x2, y2 = 9.0 + 7.3 * _m.cos(ang), 9.0 + 7.3 * _m.sin(ang)
            p.drawLine(QPointF(x1, y1), QPointF(x2, y2))
    elif kind == "help":
        # 帮助：圆里一个问号
        p.drawEllipse(QPointF(9.0, 9.0), 6.6, 6.6)
        path = QPainterPath(QPointF(6.9, 6.9))
        path.cubicTo(7.1, 4.9, 11.2, 4.9, 11.1, 7.1)
        path.cubicTo(11.0, 8.6, 9.0, 8.7, 9.0, 10.6)
        p.drawPath(path)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(color))
        p.drawEllipse(QPointF(9.0, 13.1), 0.95, 0.95)
    elif kind == "panel":
        # 右侧栏开合：一个方框，右边那条竖线就是「右侧栏」
        p.drawRoundedRect(QRectF(1.8, 3.4, 14.4, 11.2), 2.0, 2.0)
        p.drawLine(QPointF(10.6, 3.6), QPointF(10.6, 14.4))
    elif kind == "trash":
        p.drawLine(QPointF(3.2, 5.4), QPointF(14.8, 5.4))
        p.drawLine(QPointF(7.4, 2.9), QPointF(10.6, 2.9))
        path = QPainterPath(QPointF(5.2, 5.4))
        path.lineTo(6.2, 15.0)
        path.lineTo(11.8, 15.0)
        path.lineTo(12.8, 5.4)
        p.drawPath(path)
        p.drawLine(QPointF(7.9, 8.0), QPointF(8.2, 12.6))
        p.drawLine(QPointF(10.1, 8.0), QPointF(9.8, 12.6))
    elif kind == "drafts":
        # 草稿：一张纸 + 右下角一支笔（跟网易邮箱大师「草稿箱」一个意思）
        p.drawRoundedRect(QRectF(2.6, 2.4, 10.8, 13.2), 1.6, 1.6)
        p.drawLine(QPointF(5.2, 6.0), QPointF(10.8, 6.0))
        p.drawLine(QPointF(5.2, 8.6), QPointF(9.2, 8.6))
        p.drawLine(QPointF(10.8, 9.6), QPointF(14.4, 13.2))
        p.drawLine(QPointF(14.4, 13.2), QPointF(15.2, 15.0))
    elif kind == "sent":
        # 已发送：纸飞机
        path = QPainterPath(QPointF(2.2, 8.4))
        path.lineTo(15.4, 2.6)
        path.lineTo(10.6, 15.2)
        path.lineTo(7.8, 10.0)
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(QPointF(7.8, 10.0), QPointF(15.4, 2.6))
    elif kind == "folder":
        # 文件夹
        path = QPainterPath(QPointF(2.0, 4.6))
        path.lineTo(7.0, 4.6)
        path.lineTo(8.4, 6.2)
        path.lineTo(16.0, 6.2)
        path.lineTo(16.0, 14.6)
        path.lineTo(2.0, 14.6)
        path.closeSubpath()
        p.drawPath(path)
    elif kind == "label":
        # 标签：一枚吊牌（圆孔 + 斜角方块）
        path = QPainterPath(QPointF(3.4, 3.2))
        path.lineTo(10.4, 3.2)
        path.lineTo(14.8, 8.0)
        path.lineTo(9.6, 14.2)
        path.lineTo(3.4, 14.2)
        path.closeSubpath()
        p.drawPath(path)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(color))
        p.drawEllipse(QPointF(6.4, 6.4), 1.15, 1.15)
    elif kind == "star":
        # 星标：五角星线条
        import math as _m
        pts = []
        for i in range(10):
            ang = -_m.pi / 2.0 + i * _m.pi / 5.0
            r = 7.0 if i % 2 == 0 else 3.1
            pts.append(QPointF(9.0 + r * _m.cos(ang), 9.0 + r * _m.sin(ang)))
        path = QPainterPath(pts[0])
        for q in pts[1:]:
            path.lineTo(q)
        path.closeSubpath()
        p.drawPath(path)
    elif kind == "important":
        # 重要邮件：圆里一个感叹号
        p.drawEllipse(QPointF(9.0, 9.0), 6.6, 6.6)
        p.drawLine(QPointF(9.0, 5.4), QPointF(9.0, 9.6))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(color))
        p.drawEllipse(QPointF(9.0, 12.2), 0.95, 0.95)
    else:
        p.drawEllipse(QPointF(9.0, 9.0), 6.0, 6.0)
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
    """侧栏账户前面的展开箭头自己画：细描边 V 形（› / ⌄），圆头、抗锯齿。

    原来那版是实心三角，边上锯齿明显、块头也重；换成细线条的箭头，
    大小跟着行高走，未选中时压一点透明度，不抢账户名。
    """

    def drawPrimitive(self, element, option, painter, widget=None):  # noqa: N802
        if element == QStyle.PrimitiveElement.PE_IndicatorBranch:
            state = option.state
            if not (state & QStyle.StateFlag.State_Children):
                return
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            rect = option.rect
            selected = bool(state & QStyle.StateFlag.State_Selected)
            hover = bool(state & QStyle.StateFlag.State_MouseOver)
            color = option.palette.highlightedText().color() if selected else option.palette.text().color()
            if not selected:
                color.setAlpha(150 if hover else 118)
            width = max(1.4, min(1.8, rect.height() * 0.05))
            pen = QPen(color, width, Qt.PenStyle.SolidLine,
                       Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            s = max(3.4, min(4.4, min(rect.width(), rect.height()) * 0.16))
            cx, cy = rect.center().x() + 0.5, rect.center().y() + 0.5
            path = QPainterPath()
            if state & QStyle.StateFlag.State_Open:
                path.moveTo(cx - s, cy - s * 0.45)
                path.lineTo(cx, cy + s * 0.5)
                path.lineTo(cx + s, cy - s * 0.45)
            else:
                path.moveTo(cx - s * 0.45, cy - s)
                path.lineTo(cx + s * 0.5, cy)
                path.lineTo(cx - s * 0.45, cy + s)
            painter.drawPath(path)
            painter.restore()
            return
        super().drawPrimitive(element, option, painter, widget)


def grip_icon(color: str, size: int = 14) -> QIcon:
    """账户行尾的拖动把手：两列小圆点（⋮⋮）。"""
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    radius = max(1.0, size * 0.075)
    for dx in (size * 0.32, size * 0.64):
        for dy in (size * 0.26, size * 0.5, size * 0.74):
            painter.drawEllipse(QPointF(dx, dy), radius, radius)
    painter.end()
    return QIcon(pm)


# 账户行未读数：存在 item 的这个 role 里，由 AccountBadgeDelegate 画成名字右上角的小字
BADGE_ROLE = int(Qt.ItemDataRole.UserRole) + 7

# 侧栏三块之间那条分隔线的行高：1px 线 + 上下各 3px 留白
SEP_ROW_H = 7
# 侧栏普通行高（跟原来样式表里的 34px 一致）
SIDE_ROW_H = 34


class FlowLayout(QLayout):
    """按可用宽度自动换行的横向布局。

    读信页那一行按钮（翻译/朗读/长截图/PDF/云附件/回复/转发/星标/正文亮暗/更多）
    在窄一点的窗口里塞不进一行：塞进去 Qt 会把每个按钮压到比最小宽度还窄，
    文字被压得只看得到半截。这里让它们放不下就换到第二行，按钮本身尺寸不动。
    """

    def __init__(self, parent=None, h_spacing=6, v_spacing=4, margin=0):
        super().__init__(parent)
        self._items = []
        self._h = h_spacing
        self._v = v_spacing
        self._margin = margin
        self.setContentsMargins(margin, margin, margin, margin)

    def addItem(self, item):  # noqa: N802
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, i):  # noqa: N802
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):  # noqa: N802
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):  # noqa: N802
        return Qt.Orientation(0)

    def hasHeightForWidth(self):  # noqa: N802
        return True

    def heightForWidth(self, width):  # noqa: N802
        return self._do_layout(QRect(0, 0, width, 0), apply=False)

    def setGeometry(self, rect):  # noqa: N802
        super().setGeometry(rect)
        self._do_layout(rect, apply=True)

    def sizeHint(self):  # noqa: N802
        # 宽取所有控件一行排开的宽度，高按一行算；真正的高度由 heightForWidth 给
        w = sum(self._item_size(it).width() for it in self._visible_items())
        w += self._h * max(0, len(self._visible_items()) - 1)
        return QSize(w, self._item_size(self._visible_items()[0]).height() if self._items else 0)

    def minimumSize(self):  # noqa: N802
        size = QSize()
        for it in self._items:
            size = size.expandedTo(self._item_size(it))
        m = self.contentsMargins()
        return size + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _visible_items(self):
        return [it for it in self._items if not it.isEmpty()]

    @staticmethod
    def _item_size(item):
        s = item.sizeHint()
        return s if not s.isEmpty() else QSize(24, 24)

    def _do_layout(self, rect, apply):
        m = self.contentsMargins()
        eff = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x = eff.x()
        y = eff.y()
        line_h = 0
        limit = eff.right()
        for it in self._visible_items():
            size = self._item_size(it)
            if x + size.width() > limit and line_h > 0:
                x = eff.x()
                y = y + line_h + self._v
                line_h = 0
            if apply:
                it.setGeometry(QRect(x, y, size.width(), size.height()))
            x += size.width() + self._h
            line_h = max(line_h, size.height())
        return y + line_h + m.bottom() - rect.y()


class AccountBadgeDelegate(QStyledItemDelegate):
    """账户行的未读数不占右侧格子，画成邮箱地址右上角的小号数字。"""

    def sizeHint(self, option, index):  # noqa: N802
        """行高由这里定：普通行 34px，三块之间的分隔行只有「线 + 上下各 3px」。

        样式表里不能再写 QTreeWidget::item 的 height，否则分隔行会被一起顶成 34px。
        """
        # 行高按三列里的最大值算，而 sep 标记只存在第 0 列；不看第 0 列就会算出 34px
        data = index.siblingAtColumn(0).data(Qt.ItemDataRole.UserRole)
        if data and data[0] == "sep":
            return QSize(option.rect.width(), SEP_ROW_H)
        sz = super().sizeHint(option, index)
        return QSize(sz.width(), SIDE_ROW_H)

    def paint(self, painter, option, index):  # noqa: N802
        data = index.data(Qt.ItemDataRole.UserRole)
        if data and data[0] == "sep":
            # 侧栏三个区域之间的分隔线：一条细横线，不画文字、不参与选中
            painter.save()
            r = option.rect
            color = QColor(getattr(self.parent(), "sep_color", "") or "#d0d4dc")
            # 浅色主题的边界色太白，压暗一点才看得见
            if color.lightness() > 160:
                color = color.darker(118)
            color.setAlpha(255)
            painter.setPen(QPen(color, 1))
            y = r.center().y()
            painter.drawLine(r.left() + 16, y, r.right() - 16, y)
            painter.restore()
            return
        super().paint(painter, option, index)
        if index.column() == 1:
            self._paint_unread_pill(painter, option, index)
            return
        if index.column() != 0:
            return
        if not data or data[0] != "account":
            return
        try:
            unread = int(index.data(BADGE_ROLE) or 0)
        except (TypeError, ValueError):
            unread = 0
        text = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        if unread <= 0 or not text:
            return
        rect = option.rect
        fm = QFontMetrics(option.font)
        icon = index.data(Qt.ItemDataRole.DecorationRole)
        icon_w = 0
        if icon is not None and not icon.isNull():
            icon_w = option.decorationSize.width() + 4
        badge = str(unread)
        f = QFont(option.font)
        f.setPointSizeF(max(6.0, option.font.pointSizeF() - 2.5))
        f.setBold(True)
        x = rect.left() + 6 + icon_w + fm.horizontalAdvance(text) + 2
        w = QFontMetrics(f).horizontalAdvance(badge) + 2
        x = min(x, rect.right() - w - 1)
        color = getattr(self.parent(), "badge_color", None) or "#2f6fed"
        painter.save()
        painter.setFont(f)
        # 未读数画成红胶囊（白字），和 RS 版侧栏、托盘徽标、窗口标题、状态栏的视觉一致；
        # 以前是一小串跟主题色走的蓝字，暗色主题下几乎看不见。
        _tw = QFontMetrics(f).horizontalAdvance(badge)
        _h = min(max(14.0, rect.height() * 0.52), rect.height() - 3.0)
        box = QRectF(float(x), float(rect.top() + 2), _tw + 10.0, _h)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#e5484d"))
        painter.drawRoundedRect(box, _h / 2.0, _h / 2.0)
        painter.setPen(QColor("#ffffff"))
        painter.drawText(box, int(Qt.AlignmentFlag.AlignCenter), badge)
        painter.restore()

    def _paint_unread_pill(self, painter, option, index):
        """侧栏第二列的未读数：视图行（所有未读 / 所有邮件…）和文件夹行都画红胶囊。

        以前这里写的是「跟主题色的蓝字 + 加粗」，暗色主题下几乎看不见，
        跟账号角标、托盘徽标、窗口标题、状态栏那套红胶囊也不统一。
        """
        try:
            n = int(index.data(BADGE_ROLE) or 0)
        except (TypeError, ValueError):
            return
        if n <= 0:
            return
        head = index.siblingAtColumn(0).data(Qt.ItemDataRole.UserRole)
        if not head or head[0] not in ("view", "folder", "all_group"):
            return
        badge = "99+" if n > 99 else str(n)
        f = QFont(option.font)
        f.setPointSizeF(max(6.0, option.font.pointSizeF() - 1.5))
        f.setBold(True)
        fm = QFontMetrics(f)
        rect = option.rect
        w = float(fm.horizontalAdvance(badge) + 9)
        h = min(max(14.0, rect.height() * 0.5), rect.height() - 4.0)
        x = float(rect.right()) - w - 3.0
        if x < rect.left():          # 列太窄就贴着左沿画，宁可挤一点也不画到格子外面
            x = float(rect.left())
            w = max(w, float(rect.width()))
        box = QRectF(x, rect.top() + (rect.height() - h) / 2.0, w, h)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#e5484d"))
        painter.drawRoundedRect(box, h / 2.0, h / 2.0)
        painter.setFont(f)
        painter.setPen(QColor("#ffffff"))
        painter.drawText(box, int(Qt.AlignmentFlag.AlignCenter), badge)
        painter.restore()


class AccountTree(QTreeWidget):
    """侧栏账户树：只有长按，或按住行尾 ⋮⋮ 才能拖动排序。

    之前直接开 InternalMove，手一按就开始拖，稍一松就退化成单击、
    顺手把账户展开了，所以怎么拖都「一点就展开」。现在：
    - 名字区域：按住不动 300ms 才进入可拖状态，期间移动不算；
    - 行尾把手：按上去就能直接拖，最稳；
    - 三角区域：按下不当场展开，松手没拖动才展开 / 收起。
    """

    HOLD_MS = 300

    # 点了某个账户名：(账户 id, 点之前是否已展开)。由主窗口决定展开还是收起，
    # 因为选中逻辑可能重建整棵树，这里只传裸数据，不传 item 指针。
    account_clicked = pyqtSignal(int, bool)

    # 拖放结束，参数是拖完后的账户 id 顺序（顶层行，含被误拖进账户里的）。
    # QTreeWidget 的 InternalMove 是「先删再插」，不会发 rowsMoved，
    # 所以必须在 dropEvent 里当场把顺序算下来，晚一步树就可能被重建了。
    accounts_dropped = pyqtSignal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.badge_color = "#2f6fed"     # 未读小字的颜色，主窗口按当前主题塞进来
        self.setItemDelegate(AccountBadgeDelegate(self))
        self._press_pos = None
        self._press_branch = False
        self._press_account = None   # (账户 id, 按下这一刻是否展开)
        self._drag_ok = False
        self._hold = QTimer(self)
        self._hold.setSingleShot(True)
        self._hold.setInterval(self.HOLD_MS)
        self._hold.timeout.connect(self._arm_drag)

    def _handle_rect(self, item) -> QRect:
        rect = self.visualItemRect(item)
        width = max(18, self.columnWidth(2))
        return QRect(self.viewport().width() - width - 2, rect.top(), width + 2, rect.height())

    def _on_handle(self, pos) -> bool:
        item = self.itemAt(pos)
        if item is None or item.parent() is not None:
            return False
        if item.icon(2).isNull():
            # 只有账户行行尾画了 ⋮⋮ 把手；聚合视图行没有，别把它的数字格当把手
            return False
        return self._handle_rect(item).contains(pos)

    def _on_branch(self, pos) -> bool:
        item = self.itemAt(pos)
        if item is None or item.parent() is not None or item.childCount() == 0:
            return False
        rect = self.visualItemRect(item)
        return pos.x() < rect.left() + self.indentation() - 4

    def _arm_drag(self):
        if self._press_pos is None:
            return
        self._drag_ok = True
        self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        pos = event.position().toPoint()
        self._press_pos = pos
        self._press_branch = self._on_branch(pos)
        self._drag_ok = self._on_handle(pos)
        self._press_account = None
        if not self._press_branch and not self._drag_ok:
            # 展开状态必须在 super() 之前读：选中回调会重建整棵树，
            # 新账户行随即被展开，松手时再读就永远是「已展开」了
            item = self.itemAt(pos)
            if item is not None and item.parent() is None:
                data = item.data(0, Qt.ItemDataRole.UserRole)
                if data and data[0] == "account":
                    self._press_account = (int(data[1]), item.isExpanded())
        if self._press_branch:
            # 三角区域先别展开：等松手且没拖动，才真的展开 / 收起
            event.accept()
            return
        super().mousePressEvent(event)
        if self._drag_ok:
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
        else:
            self._hold.start()

    def mouseMoveEvent(self, event):  # noqa: N802
        if self._press_pos is not None and not self._drag_ok:
            if (event.position().toPoint() - self._press_pos).manhattanLength() > 3:
                # 还没长按就动了：这不算点击，也不再等他长按，省得误拖
                self._hold.stop()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):  # noqa: N802
        pos = event.position().toPoint()
        branch = self._press_branch
        press_pos = self._press_pos
        hit = self._press_account
        moved = press_pos is not None and (pos - press_pos).manhattanLength() > 3
        self._hold.stop()
        self._press_pos = None
        self._press_branch = False
        self._press_account = None
        self._drag_ok = False
        self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        if branch:
            if not moved:
                item = self.itemAt(pos)
                if item is not None:
                    item.setExpanded(not item.isExpanded())
            event.accept()
            return
        super().mouseReleaseEvent(event)
        if hit is not None and not moved and event.button() == Qt.MouseButton.LeftButton:
            self.account_clicked.emit(hit[0], hit[1])

    def startDrag(self, actions):  # noqa: N802
        if not self._drag_ok:
            return
        super().startDrag(actions)

    def dropEvent(self, event):  # noqa: N802
        if not self._drag_ok:
            event.ignore()
            return
        super().dropEvent(event)
        if not event.isAccepted():
            return
        order: list[int] = []
        for i in range(self.topLevelItemCount()):
            item = self.topLevelItem(i)
            data = item.data(0, Qt.ItemDataRole.UserRole)
            if data and data[0] == "account":
                order.append(int(data[1]))
            for j in range(item.childCount()):
                cdata = item.child(j).data(0, Qt.ItemDataRole.UserRole)
                if cdata and cdata[0] == "account":
                    order.append(int(cdata[1]))
        if order:
            self.accounts_dropped.emit(order)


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
    """邮件列表行：照网易邮箱大师的版式做两行。

    第一行：彩色头像 + 发件人 + 会话封数 + 曲别针 + 标题
    第二行：摘要（左）、日期（右），跨账户视图里再带上这封属于哪个邮箱
    行与行之间保留下面的细分隔线。
    """

    ROW_H = 74
    AVATAR = 34
    # 头像底色：暗色亮色都不刺眼的一组，按发件人地址哈希固定，同一个发件人永远同色
    AVATAR_COLORS = [
        "#c8102e", "#1f6feb", "#0f9d58", "#f29900", "#8e44ad", "#e2467a",
        "#12a4a4", "#5b6b7f", "#d9480f", "#2f855a", "#7c3aed", "#b7791f",
    ]

    def __init__(self, palette: dict, parent=None):
        super().__init__(parent)
        self.p = palette
        # 跨账户视图（常用收件箱、全部邮件…）里要标出这封是哪个邮箱收的
        self.show_account = False
        # 每行头像的矩形，鼠标悬停判断用（视口坐标）
        self.avatar_rects: dict[int, QRect] = {}

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return QSize(option.rect.width(), self.ROW_H)

    @classmethod
    def avatar_color(cls, seed: str) -> str:
        h = 0
        for b in (seed or "").encode("utf-8"):
            h = (h * 31 + b) % 1000003
        return cls.AVATAR_COLORS[h % len(cls.AVATAR_COLORS)]

    @classmethod
    def avatar_text(cls, name: str, addr: str) -> str:
        """中文名取第一个汉字，英文名取前两个字母。"""
        text = (name or "").strip() or (addr or "").strip() or "?"
        for ch in text:
            if "\u4e00" <= ch <= "\u9fff":
                return ch
        letters = "".join(c for c in text if c.isascii() and c.isalnum())
        return (letters[:2] or text[:1]).upper()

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
        left = r.left() + 14
        text_left = left + self.AVATAR + 11
        right = r.right() - 14

        # 未读：最左边一个蓝点；选中时蓝点换成左侧竖条，别两边都花
        if unseen and not selected:
            painter.setBrush(QColor(p["accent"]))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(r.left() + 4, r.top() + int(self.ROW_H / 2) - 3, 6, 6)
        if selected:
            painter.fillRect(QRect(r.left(), r.top(), 3, r.height()), QColor(p["accent"]))

        # 头像：彩色圆 + 首字，鼠标停上去会弹发件人名片
        sender = row.get("from_name") or row.get("from_addr") or "（未知发件人）"
        addr = row.get("from_addr") or ""
        av = QRect(left, r.top() + 13, self.AVATAR, self.AVATAR)
        self.avatar_rects[index.row()] = av
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self.avatar_color(addr or sender)))
        painter.drawEllipse(av)
        f_av = QFont(option.font)
        f_av.setPointSizeF(max(7.5, option.font.pointSizeF() * 0.82))
        f_av.setBold(True)
        painter.setFont(f_av)
        painter.setPen(QColor("#ffffff"))
        painter.drawText(av, int(Qt.AlignmentFlag.AlignCenter), self.avatar_text(sender, addr))

        base = QFont(option.font)
        f_sender = QFont(base)
        f_sender.setBold(unseen)
        f_subject = QFont(base)
        f_subject.setBold(unseen)
        f_date = QFont(base)
        f_date.setPointSizeF(max(7.0, base.pointSizeF() * 0.86))
        f_snippet = QFont(base)
        f_snippet.setPointSizeF(max(7.0, base.pointSizeF() * 0.9))

        # ---------- 第一行：发件人 + 封数 + 曲别针 + 标题
        line1 = QRect(text_left, r.top() + 13, right - text_left, 22)
        fm_sender = QFontMetrics(f_sender)
        max_sender = int(line1.width() * 0.42)
        sender_text = fm_sender.elidedText(sender, Qt.TextElideMode.ElideRight, max_sender)
        painter.setFont(f_sender)
        painter.setPen(QColor(p["text"] if unseen else p["text_mid"]))
        sender_w = min(fm_sender.horizontalAdvance(sender_text), max_sender)
        painter.drawText(QRect(line1.left(), line1.top(), sender_w, line1.height()),
                         int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), sender_text)

        cursor = line1.left() + sender_w + 8

        # 聚合行的「篇数」角标：放整行最右，跟日期同一水平线，不挤在发件人后面
        count = int(row.get("count") or 1)
        badge_text = "" if count <= 1 else ("99+" if count > 99 else str(count))
        badge_w = 0
        f_badge = QFont(base)
        f_badge.setPointSizeF(max(6.8, base.pointSizeF() * 0.78))
        if badge_text:
            fm_b = QFontMetrics(f_badge)
            badge_w = max(24, fm_b.horizontalAdvance(badge_text) + 14)

        if int(row.get("has_attachment") or 0):
            f_clip = QFont(base)
            f_clip.setPointSizeF(max(7.0, base.pointSizeF() * 0.9))
            painter.setFont(f_clip)
            painter.setPen(QColor(p["text_mid"]))
            painter.drawText(QRect(cursor, line1.top(), 18, line1.height()),
                             int(Qt.AlignmentFlag.AlignCenter), "📎")
            cursor += 22

        subject = row.get("subject") or "（无主题）"
        # 星标改成心形，画在右边日期前面（不再在主题前挂一个「★」）
        flagged = int(row.get("flagged") or 0)
        prefix = ""
        # 待办邮件在卡片上带个 ☑，一眼能看出哪些是标了待办、置顶的那几封
        if int(row.get("todo") or 0) and not int(row.get("todo_done") or 0):
            prefix = "☑ " + prefix
        # 有备注的带个 ✎（备注只在本机）
        if (row.get("note") or "").strip():
            prefix = "✎ " + prefix
        labels = [x for x in (row.get("labels") or "").split(",") if x]
        label_text = " ".join(f"#{x}" for x in labels[:2])
        text = prefix + subject + (("   " + label_text) if label_text else "")
        sub_right = line1.right()
        sub_rect = QRect(cursor, line1.top(), max(40, sub_right - cursor), line1.height())
        painter.setFont(f_subject)
        painter.setPen(QColor(p["text"] if unseen else p["text_mid"]))
        fm_sub = QFontMetrics(f_subject)
        painter.drawText(sub_rect, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                         fm_sub.elidedText(text, Qt.TextElideMode.ElideRight, sub_rect.width()))


        # ---------- 第二行：摘要（左）+ 所属邮箱（跨账户）+ 日期（右）
        date_text = fmt_date(int(row.get("date_ts") or 0))
        fm_date = QFontMetrics(f_date)
        date_w = fm_date.horizontalAdvance(date_text) + 2
        painter.setFont(f_date)
        painter.setPen(QColor(p["text_sub"]))
        painter.drawText(QRect(right - date_w, r.top() + 39, date_w, 20),
                         int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), date_text)

        # 标了星标的：日期前面一颗红心（跟读信页那颗同一个意思，颜色单独用红）
        heart_w = 0
        if flagged:
            f_heart = QFont(base)
            # 跟读信页那颗心一起放大 1.5 倍（原来是 0.95 倍正文字号）
            f_heart.setPointSizeF(max(9.0, base.pointSizeF() * 1.45))
            fm_heart = QFontMetrics(f_heart)
            heart_w = fm_heart.horizontalAdvance("♥") + 4
            painter.setFont(f_heart)
            painter.setPen(QColor(p["danger"]))
            painter.drawText(QRect(right - date_w - heart_w, r.top() + 34, heart_w, 24),
                             int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), "♥")
            heart_w += 4

        if badge_w:
            # 聚合篇数：灰底放在日期左边（跟 RS 版一致），不再压在标题行最右
            bx = right - date_w - heart_w - 8 - badge_w
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(p["border"]))
            painter.drawRoundedRect(QRectF(bx, r.top() + 41, badge_w, 16), 8, 8)
            painter.setFont(f_badge)
            painter.setPen(QColor(p["text_sub"]))
            painter.drawText(QRect(int(bx), r.top() + 41, int(badge_w), 16),
                             int(Qt.AlignmentFlag.AlignCenter), badge_text)

        snip_right = right - date_w - 10 - heart_w - (badge_w + 8 if badge_w else 0)
        email = (row.get("account_email") or "") if self.show_account else ""
        if email:
            f_mail = QFont(base)
            f_mail.setPointSizeF(max(6.8, base.pointSizeF() * 0.76))
            fm_mail = QFontMetrics(f_mail)
            email_w = min(fm_mail.horizontalAdvance(email) + 2, int(line1.width() * 0.3))
            painter.setFont(f_mail)
            painter.setPen(QColor(p["text_sub"]))
            painter.drawText(QRect(snip_right - email_w, r.top() + 39, email_w, 20),
                             int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                             fm_mail.elidedText(email, Qt.TextElideMode.ElideRight, email_w))
            snip_right -= email_w + 10

        snippet = row.get("snippet") or ""
        if snippet:
            snip_rect = QRect(text_left, r.top() + 39, max(40, snip_right - text_left), 20)
            painter.setFont(f_snippet)
            painter.setPen(QColor(p["text_sub"]))
            fm_snip = QFontMetrics(f_snippet)
            painter.drawText(snip_rect, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                             fm_snip.elidedText(snippet, Qt.TextElideMode.ElideRight, snip_rect.width()))

        painter.setPen(QPen(QColor(p["border"]), 1))
        painter.drawLine(r.left() + 14, r.bottom(), r.right() - 6, r.bottom())
        painter.restore()

    def avatar_rect(self, index: QModelIndex) -> QRect | None:
        return self.avatar_rects.get(index.row())


def _sender_card_qss(p: dict) -> str:
    return f"""
    QFrame#senderCard {{
        background: {p['panel']};
        border: 1px solid {p['border']};
        border-radius: 10px;
    }}
    QLabel#cardName {{ color: {p['text']}; font-size: 15px; font-weight: 700; background: transparent; }}
    QLabel#cardAddr {{ color: {p['text_sub']}; font-size: 12px; background: transparent; }}
    QFrame#cardLine {{ background: {p['border']}; border: none; }}
    QPushButton#cardLink {{
        background: transparent; border: none; color: {p['accent']}; font-size: 12px;
        padding: 0 2px; text-align: left;
    }}
    QPushButton#cardAction {{
        background: transparent; border: none; border-right: 1px solid {p['border']};
        color: {p['text_mid']}; font-size: 12px; padding: 7px 4px;
    }}
    QPushButton#cardAction:hover {{ color: {p['accent']}; background: {p['hover']}; }}
    QPushButton#cardAction[last="1"] {{ border-right: none; }}
    """


class SenderCard(QFrame):
    """鼠标停在头像上弹出的发件人名片（照网易邮箱大师的卡片做）。

    上面：头像 + 名字 + 地址，右边「复制 / 发邮件」；下面一排「查看往来邮件 /
    添加到通讯录 / 更多」。窗口用 Qt.ToolTip，不抢焦点、不进任务栏。
    """

    copy_requested = pyqtSignal(dict)
    mail_requested = pyqtSignal(dict)
    history_requested = pyqtSignal(dict)
    contact_requested = pyqtSignal(dict)

    def __init__(self, palette: dict, parent=None):
        super().__init__(parent, Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint)
        self.p = palette
        self.row: dict = {}
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setObjectName("senderCard")
        self.setFixedWidth(336)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 12)
        outer.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(12)
        self.avatar = QLabel()
        self.avatar.setFixedSize(46, 46)
        self.avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        top.addWidget(self.avatar)
        who = QVBoxLayout()
        who.setSpacing(3)
        self.name = QLabel()
        self.name.setObjectName("cardName")
        self.addr = QLabel()
        self.addr.setObjectName("cardAddr")
        self.addr.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        who.addWidget(self.name)
        who.addWidget(self.addr)
        top.addLayout(who, 1)
        links = QVBoxLayout()
        links.setSpacing(3)
        self.btn_copy = QPushButton("复制")
        self.btn_copy.setObjectName("cardLink")
        self.btn_copy.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mail = QPushButton("发邮件")
        self.btn_mail.setObjectName("cardLink")
        self.btn_mail.setCursor(Qt.CursorShape.PointingHandCursor)
        links.addWidget(self.btn_copy)
        links.addWidget(self.btn_mail)
        top.addLayout(links)
        outer.addLayout(top)

        line = QFrame()
        line.setObjectName("cardLine")
        line.setFixedHeight(1)
        outer.addWidget(line)

        bottom = QHBoxLayout()
        bottom.setSpacing(0)
        self.btn_history = QPushButton("查看往来邮件")
        self.btn_contact = QPushButton("添加到通讯录")
        self.btn_more = QPushButton("更多  ▸")
        self.btn_more.setProperty("last", "1")
        for b in (self.btn_history, self.btn_contact, self.btn_more):
            b.setObjectName("cardAction")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            bottom.addWidget(b, 1)
        outer.addLayout(bottom)

        self.btn_copy.clicked.connect(lambda: self.copy_requested.emit(self.row))
        self.btn_mail.clicked.connect(lambda: self.mail_requested.emit(self.row))
        self.btn_history.clicked.connect(lambda: self.history_requested.emit(self.row))
        self.btn_contact.clicked.connect(lambda: self.contact_requested.emit(self.row))
        self.btn_more.clicked.connect(self._more)
        self.apply_palette(palette)

    def apply_palette(self, palette: dict):
        self.p = palette
        self.setStyleSheet(_sender_card_qss(palette))

    def _more(self):
        menu = QMenu(self)
        menu.addAction("用这个地址搜索", lambda: self.history_requested.emit(self.row))
        menu.addAction("复制邮件地址", lambda: self.copy_requested.emit(self.row))
        menu.exec(self.btn_more.mapToGlobal(self.btn_more.rect().bottomLeft()))

    def set_row(self, row: dict):
        self.row = row or {}
        name = self.row.get("from_name") or self.row.get("from_addr") or "未知发件人"
        addr = self.row.get("from_addr") or ""
        self.name.setText(name)
        self.addr.setText(addr)
        color = MessageDelegate.avatar_color(addr or name)
        self.avatar.setStyleSheet(
            f"background: {color}; color: #ffffff; border-radius: 23px;"
            f"font-size: 17px; font-weight: 700;")
        self.avatar.setText(MessageDelegate.avatar_text(name, addr))

    def show_at(self, pos):
        """在头像正下方弹出，贴到屏幕边缘时自动翻到上方/往回收。"""
        self.adjustSize()
        w, h = self.width(), self.height()
        x, y = int(pos.x()), int(pos.y()) + 4
        screen = QGuiApplication.screenAt(pos) or QGuiApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            if x + w > area.right():
                x = max(area.left(), area.right() - w)
            if y + h > area.bottom():
                y = max(area.top(), int(pos.y()) - h - 8)
        self.move(x, y)
        self.show()
        self.raise_()


class MessageListView(QListView):
    mail_activated = pyqtSignal(dict)
    mail_selected = pyqtSignal(dict)
    avatar_hovered = pyqtSignal(dict, object)
    avatar_left = pyqtSignal()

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
        # 头像悬停：停 0.35 秒才弹名片，鼠标一离开就撤
        self._hover_timer = QTimer(self)
        self._hover_timer.setSingleShot(True)
        self._hover_timer.setInterval(350)
        self._hover_timer.timeout.connect(self._emit_avatar_hover)
        self._hover_row: int | None = None
        self.card_visible = False

    def apply_palette(self, palette: dict):
        self.p = palette
        show = bool(getattr(self.itemDelegate(), "show_account", False))
        delegate = MessageDelegate(palette, self)
        delegate.show_account = show
        self.setItemDelegate(delegate)
        self.setStyleSheet(f"QListView {{ background: {palette['panel']}; border: none; }}")
        self.update()

    def set_show_account(self, flag: bool):
        """跨账户视图里在每行发件人右边标出这封属于哪个邮箱。"""
        delegate = self.itemDelegate()
        if delegate is not None:
            delegate.show_account = bool(flag)
            self.viewport().update()

    def set_rows(self, rows: list[dict], keep_id: int | None = None):
        self.model_.set_rows(rows)
        self._hover_timer.stop()
        self._hover_row = None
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

    # ---------------------------------------------------- 头像悬停
    def _avatar_index_at(self, pos) -> QModelIndex | None:
        index = self.indexAt(pos)
        if not index.isValid():
            return None
        rect = self.itemDelegate().avatar_rect(index)
        if rect is not None and rect.contains(pos):
            return index
        return None

    def mouseMoveEvent(self, event):  # noqa: N802
        super().mouseMoveEvent(event)
        index = self._avatar_index_at(event.position().toPoint())
        if index is None:
            if self._hover_row is not None or self.card_visible:
                self._hover_timer.stop()
                self._hover_row = None
                self.card_visible = False
                self.avatar_left.emit()
            return
        if self._hover_row is not None and index.row() == self._hover_row:
            return
        self._hover_row = index.row()
        self._hover_timer.start()

    def leaveEvent(self, event):  # noqa: N802
        super().leaveEvent(event)
        self._hover_timer.stop()
        if self._hover_row is not None:
            self._hover_row = None
            self.card_visible = False
            self.avatar_left.emit()

    def _emit_avatar_hover(self):
        if self._hover_row is None:
            return
        index = self.model_.index(self._hover_row, 0)
        row = self.model_.row_at(index)
        rect = self.itemDelegate().avatar_rect(index)
        if not row or rect is None:
            return
        self.card_visible = True
        self.avatar_hovered.emit(row, self.viewport().mapToGlobal(rect.bottomLeft()))

_COLOR_DECL_RE = re.compile(r"(?i)(?<![-\w])color\s*:\s*[^;\"'}]+;?")
_BG_DECL_RE = re.compile(r"(?i)background(?:-color|-image)?\s*:\s*[^;\"'}]+;?")
_STYLE_DQ_RE = re.compile(r"\sstyle\s*=\s*\"([^\"]*)\"", re.I)
_STYLE_SQ_RE = re.compile(r"\sstyle\s*=\s*'([^']*)'", re.I)
_FONT_COLOR_RE = re.compile(r"(?i)(<font\b[^>]*?)\s+color\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)")
_BGCOLOR_RE = re.compile(r"(?i)\s+bgcolor\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)")
_STYLE_BLOCK_RE = re.compile(r"(?is)(<style\b[^>]*>)(.*?)(</style>)")
_WHITE_COLOR_RE = re.compile(
    r"(?i)(?<![-\w])color\s*:\s*(#fff{1,2}|white|rgb\(\s*255\s*,\s*255\s*,\s*255\s*\))"
)


def flatten_body_colors(html: str, palette: dict) -> str:
    """把邮件里写死的字色、底色清掉，让它跟着当前主题走。

    Qt 的富文本引擎压不住 `<font color>` 属性写法和内联 style，只靠 CSS 覆盖一定漏字，
    所以这里直接改 HTML：暗色主题删掉所有 color / background 声明与 bgcolor 属性，
    亮色主题只把「白色字」换成正文色（白字在白底上同样看不见）。
    """
    dark = palette.get("name") == "dark"
    text = palette["text"]

    def fix_css(css: str) -> str:
        if dark:
            css = _COLOR_DECL_RE.sub("", css)
            css = _BG_DECL_RE.sub("", css)
        else:
            css = _WHITE_COLOR_RE.sub("color:" + text, css)
        css = re.sub(r"\s*;(\s*;)+", ";", css)
        css = re.sub(r"\{\s*;+\s*\}", "{}", css)
        return css.strip(" ;")

    def fix_dq(m):
        body = fix_css(m.group(1))
        return f' style="{body}"' if body else ""

    def fix_sq(m):
        body = fix_css(m.group(1))
        return f" style='{body}'" if body else ""

    html = _STYLE_DQ_RE.sub(fix_dq, html)
    html = _STYLE_SQ_RE.sub(fix_sq, html)
    html = _STYLE_BLOCK_RE.sub(lambda m: m.group(1) + fix_css(m.group(2)) + m.group(3), html)
    if dark:
        html = _FONT_COLOR_RE.sub(r"\1", html)
        html = _BGCOLOR_RE.sub("", html)
    return html


_EMPTY_CELL_RE = re.compile(
    r"<(td|th)\b[^>]*>(?:\s|&nbsp;|&#160;|<br\s*/?>)*</\1\s*>", re.I)
_RAW_HEIGHT_RE = re.compile(r"(?<![-a-z])height\s*:\s*[\d.]+\s*(?:px|pt|%)?\s*;?", re.I)
_RAW_WIDTH_RE = re.compile(r"(?<![-a-z])width\s*:\s*[\d.]+\s*(?:px|pt|%)?\s*;?", re.I)
_ATTR_SIZE_RE = re.compile(r"(?<![-\w])(?:width|height)\s*=\s*[\"']?[\d.]+(?:px|%)?[\"']?", re.I)


_CELL_TAG_RE = re.compile(r"<(td|th)\b([^>]*)>", re.I)
_FULL_WIDTH_RE = re.compile(r"(?<![-a-z])width\s*:\s*100%\s*;?", re.I)
_CELL_WIDTH_ATTR_RE = re.compile(r"(?<![-\w])width\s*=\s*[\"']?100%[\"']?", re.I)
_TABLE_TAG_RE = re.compile(r"<table\b([^>]*)>", re.I)


def qt_layout_safe(html: str) -> str:
    """把邮件里的「响应式布局表」改造成 Qt 富文本框能看懂的样子。

    Qt 的 HTML 引擎不认 max-width / 媒体查询，而且表格没写宽度时会缩成很窄的一条。营销邮件
    （Foundation 网格那种）一行里塞十几个空 <td> 当间距，正文就被挤成每行两三个字，看起来
    「格式全乱」。这里做四件事：
      1. 删掉只有 &nbsp; 或空白的占位单元格，让每一行只剩真正有内容的格子；
      2. 每个 <table> 强制 width="100%"，否则 Qt 会把表缩成窄条；
      3. 去掉表格自己的固定宽度（600px 那种）；
      4. 去掉单元格上的 width:100%（这是把一行平均切成十几份、正文被压扁的元凶）与 height，
         但保留单元格自带的像素宽（图标列 60px 那种），图文并排的版式才不会散架。
    表格本身保留，所以真表格（账单、对比表）不会被拆散。
    """
    if not html:
        return html
    prev = None
    out = html
    # 占位格可能嵌套（先删内层，外层才会变成空格子），所以反复跑到稳定
    for _ in range(6):
        prev, out = out, _EMPTY_CELL_RE.sub("", out)
        if out == prev:
            break

    def clean_cell(m):
        attrs = _RAW_HEIGHT_RE.sub("", _FULL_WIDTH_RE.sub("", _CELL_WIDTH_ATTR_RE.sub("", m.group(2))))
        return "<%s%s>" % (m.group(1), attrs)

    out = _CELL_TAG_RE.sub(clean_cell, out)

    def force_width(m):
        attrs = _RAW_WIDTH_RE.sub("", _ATTR_SIZE_RE.sub("", m.group(1)))
        return f'<table{attrs} width="100%">'

    return _TABLE_TAG_RE.sub(force_width, out)


def wrap_body(html: str, palette: dict, layout_safe: bool = True) -> str:
    """给正文套一层统一排版（阅读区和「导出长截图 / PDF」共用同一套样式）。

    暗黑模式必须压掉邮件自带的深色字和白底，否则「黑字 + 深色背景」字直接看不见。
    `layout_safe` 是给 Qt 富文本引擎打的补丁（拆响应式表格）；用 Chromium 渲染正文时
    必须传 False，让邮件保持原样。
    """
    base = f"""
    <style>
      body {{ font-size: 14px; line-height: 1.6; color: {palette['text']}; }}
      img {{ max-width: 100%; }}
      table {{ max-width: 100%; }}
      blockquote {{ color: {palette['text_mid']}; border-left: 3px solid {palette['border']};
                    margin-left: 4px; padding-left: 10px; }}
      a {{ color: {palette['accent']}; }}
      pre {{ white-space: pre-wrap; }}
    </style>
    """
    if palette.get("name") == "dark":
        base += f"""
    <style>
      html, body {{ background: {palette.get('reader_bg') or palette['panel']} !important; }}
      body, div, p, span, td, th, li, dl, dt, dd, font, h1, h2, h3, h4, h5, h6,
      strong, b, em, i, u, small, label, center, section, article, header, footer, main
        {{ color: {palette['text']} !important; }}
      a, a span, a strong, a b, a em, a i, a u {{ color: {palette['accent']} !important; }}
      blockquote, blockquote *, blockquote p {{ color: {palette['text_mid']} !important; }}
      * {{ background-color: transparent !important; background-image: none !important; }}
    </style>
    """
    return base + flatten_body_colors(html if layout_safe is False else qt_layout_safe(html), palette)


class MailReader(QTextBrowser):
    """只显示，不执行脚本；远程图片默认拦截。"""

    # 正文里 km-show: / km-hide: 这类内部链接（会话视图的展开 / 收起）回给主窗口处理
    internal_link = pyqtSignal(str)

    def __init__(self, palette: dict, parent=None):
        super().__init__(parent)
        self.p = palette
        self.allow_remote = False
        # None = 跟主题；True = 强制浅色正文；False = 强制暗色正文（只在没装 WebEngine 时才走到这里）
        self.body_light = None
        self.setOpenExternalLinks(True)
        self.setOpenLinks(False)
        self.setFrameShape(QTextBrowser.Shape.NoFrame)
        self.document().setDocumentMargin(10)
        self.anchorClicked.connect(self._on_anchor)
        self.apply_palette(palette)

    def _on_anchor(self, url):
        text = url.toString() if hasattr(url, "toString") else str(url)
        if text.startswith("km-"):
            self.internal_link.emit(text)
            return
        QDesktopServices.openUrl(url)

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
                  loading: bool = False, translation: str = "", translation_lang: str = "",
                  mixed: bool = False):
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

    def body_palette(self) -> dict:
        """正文配色：默认跟主题，开了「正文亮色/暗色」就强制另一套。"""
        if self.body_light is None:
            return self.p
        from . import theme as _theme

        return _theme.resolve("light" if self.body_light else "dark", "classic")

    def _wrap(self, html: str) -> str:
        return wrap_body(html, self.body_palette())

class WindowButton(QToolButton):
    """标题栏右上角的最小化 / 最大化 / 还原 / 关闭。

    不用字符画图标：这类字符在 Windows 上会落到彩色 emoji 字体，
    画出来是蓝一块橙一块、还不吃我们给的颜色，所以干脆 QPainter 自己画。
    """

    def __init__(self, kind: str, tip: str, parent=None):
        super().__init__(parent)
        self.kind = kind          # min / max / restore / close
        self.fg = QColor("#8a94a6")
        self.bg_hover = QColor("#f2f6ff")
        self.hover = False
        self.setToolTip(tip)
        self.setFixedSize(46, 30)
        self.setAutoRaise(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setStyleSheet("QToolButton { border: 0; background: transparent; }")

    def set_colors(self, fg: str, hover_bg: str):
        self.fg = QColor(fg)
        self.bg_hover = QColor(hover_bg)
        self.update()

    def enterEvent(self, ev):
        self.hover = True
        self.update()
        super().enterEvent(ev)

    def leaveEvent(self, ev):
        self.hover = False
        self.update()
        super().leaveEvent(ev)

    def paintEvent(self, ev):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        close = self.kind == "close"
        if self.hover:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#e81123") if close else self.bg_hover)
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 6, 6)
        color = QColor("#ffffff") if (close and self.hover) else self.fg
        pen = QPen(color, 1.4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        cx = self.width() / 2.0
        cy = self.height() / 2.0
        if self.kind == "min":
            painter.drawLine(QPointF(cx - 5, cy + 0.5), QPointF(cx + 5, cy + 0.5))
        elif self.kind == "max":
            painter.drawRect(QRectF(cx - 4.5, cy - 4.5, 9, 9))
        elif self.kind == "restore":
            painter.drawRect(QRectF(cx - 4.5, cy - 3.0, 7.5, 7.5))
            painter.drawLine(QPointF(cx - 2.0, cy - 3.0), QPointF(cx - 2.0, cy - 5.0))
            painter.drawLine(QPointF(cx - 2.0, cy - 5.0), QPointF(cx + 3.0, cy - 5.0))
            painter.drawLine(QPointF(cx + 3.0, cy - 5.0), QPointF(cx + 3.0, cy - 0.5))
        else:  # close
            painter.drawLine(QPointF(cx - 4.5, cy - 4.5), QPointF(cx + 4.5, cy + 4.5))
            painter.drawLine(QPointF(cx + 4.5, cy - 4.5), QPointF(cx - 4.5, cy + 4.5))


class TitleBar(QWidget):
    """主窗口顶部那条：中间一排圆角胶囊式菜单，右边最小化 / 最大化 / 关闭。

    以前这条上是「图标 + 奇奇邮 KikiMail + 版本号」，用户要求去掉这行字，
    只留功能本身；颜色跟着主题走。Windows 的原生标题栏不认应用自己的亮/暗主题，
    所以主窗口是无边框的，拖动自己跟着鼠标挪，四边缩放交给窗口边上那几条透明抓取条。
    """

    HEIGHT = 42

    def __init__(self, window, title: str = "", subtitle: str = "", parent=None):
        super().__init__(parent)
        self.win = window
        self.p: dict = {}
        self._dragging = False
        self._drag_offset = None
        self.title = title            # 留着给「关于」之类用，已不显示
        self.subtitle = subtitle
        self.setObjectName("titlebar")
        self.setFixedHeight(self.HEIGHT)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 0, 8, 0)
        lay.setSpacing(8)

        # 菜单靠左排，右边弹簧把窗控挤到最右；整条空白都能拖动窗口
        self.menu_slot = QWidget(self)
        self.menu_slot.setObjectName("menucap")
        self.menu_slot.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.menu_lay = QHBoxLayout(self.menu_slot)
        self.menu_lay.setContentsMargins(4, 2, 4, 2)
        self.menu_lay.setSpacing(0)
        lay.addWidget(self.menu_slot, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        lay.addStretch(1)

        self.btn_min = WindowButton("min", "最小化", self)
        self.btn_max = WindowButton("max", "最大化", self)
        self.btn_close = WindowButton("close", "关闭", self)
        lay.addWidget(self.btn_min)
        lay.addWidget(self.btn_max)
        lay.addWidget(self.btn_close)

        self.btn_min.clicked.connect(self.win.showMinimized)
        self.btn_max.clicked.connect(self.win.toggle_max_restore)
        self.btn_close.clicked.connect(self.win.close)

    def set_menu(self, menu_bar):
        """把 QMenuBar 塞进中间那个胶囊里（调用后 menu_bar 由本控件接管）"""
        self.menu_lay.addWidget(menu_bar, 0, Qt.AlignmentFlag.AlignCenter)
        menu_bar.setFixedHeight(30)

    # ---- 主题 ----
    def apply_palette(self, palette: dict):
        self.p = palette
        self.setStyleSheet(
            "QWidget#titlebar { background: %(panel)s; }"
            "QToolButton { border: 0; border-radius: 6px; background: transparent;"
            " color: %(text_sub)s; font-size: 13px; }"
            "QToolButton:hover { background: %(hover)s; color: %(text)s; }"
            "QToolButton:pressed { background: %(border)s; color: %(text)s; }"
            % {
                "panel": palette["panel"],
                "border": palette["border"],
                "hover": palette["hover"],
                "text": palette["text"],
                "text_sub": palette["text_sub"],
            }
        )
        # 胶囊底：比面板亮/暗一点点，让「一排菜单」看着是一整个控件
        self.menu_slot.setStyleSheet(
            "QWidget#menucap { background: %s; border-radius: 15px; }" % palette["panel_alt"])
        for btn in (self.btn_min, self.btn_max, self.btn_close):
            btn.set_colors(palette["text_sub"], palette["hover"])

    def sync_max(self, maxed: bool):
        self.btn_max.kind = "restore" if maxed else "max"
        self.btn_max.setToolTip("向下还原" if maxed else "最大化")
        self.btn_max.update()

    # ---- 拖动 / 双击最大化 ----
    # 无边框窗口用不着 startSystemMove（本机 PyQt6 上不太稳），自己跟着鼠标挪，
    # 按下的点和窗口左上角的差记下来，移动时按全局坐标重新摆窗口。
    def mousePressEvent(self, ev):
        if ev.button() == Qt.MouseButton.LeftButton:
            gp = ev.globalPosition().toPoint()
            self.win.begin_move(gp)
            self._drag_offset = gp - self.win.geometry().topLeft()
            self._dragging = True
            self.grabMouse()
            ev.accept()
            return
        super().mousePressEvent(ev)

    def mouseMoveEvent(self, ev):
        if getattr(self, "_dragging", False):
            gp = ev.globalPosition().toPoint()
            self.win.move(gp - self._drag_offset)
            ev.accept()
            return
        super().mouseMoveEvent(ev)

    def mouseReleaseEvent(self, ev):
        if getattr(self, "_dragging", False):
            self._dragging = False
            self.releaseMouse()
            ev.accept()
            return
        super().mouseReleaseEvent(ev)

    def mouseDoubleClickEvent(self, ev):
        if ev.button() == Qt.MouseButton.LeftButton:
            self.win.toggle_max_restore()
            ev.accept()
            return
        super().mouseDoubleClickEvent(ev)
