"""应用内提示卡片。

系统的托盘气泡（QSystemTrayIcon.showMessage）用的是 Windows 通知中心那套，
字体颜色只跟系统主题走，程序里选了暗黑它照样是一块白底——所以这里自己画一张
小卡片，配色跟着应用走。
"""

from __future__ import annotations

from PyQt6.QtCore import QEasingCurve, QPropertyAnimation, Qt, QTimer
from PyQt6.QtGui import QColor, QCursor, QGuiApplication
from PyQt6.QtWidgets import (
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

MARGIN = 18
WIDTH = 360
FADE_MS = 150


class Toast(QWidget):
    """右下角浮出的一张小卡片，点一下或到时间就自己消失。"""

    def __init__(self, parent=None):
        super().__init__(
            parent,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle("")
        self.setFixedWidth(WIDTH)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, 10)

        self.card = QFrame(self)
        self.card.setObjectName("toastCard")
        outer.addWidget(self.card)

        row = QHBoxLayout(self.card)
        row.setContentsMargins(14, 12, 16, 12)
        row.setSpacing(12)

        self.bar = QFrame(self.card)
        self.bar.setObjectName("toastBar")
        self.bar.setFixedWidth(3)
        row.addWidget(self.bar)

        col = QVBoxLayout()
        col.setSpacing(3)
        self.title_label = QLabel("", self.card)
        self.title_label.setObjectName("toastTitle")
        self.body_label = QLabel("", self.card)
        self.body_label.setObjectName("toastBody")
        self.body_label.setWordWrap(True)
        col.addWidget(self.title_label)
        col.addWidget(self.body_label)
        row.addLayout(col, 1)

        self.btn_copy = QPushButton("复制", self.card)
        self.btn_copy.setObjectName("toastCopy")
        self.btn_copy.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_copy.setVisible(False)
        self.btn_copy.clicked.connect(self._copy)
        row.addWidget(self.btn_copy, 0, Qt.AlignmentFlag.AlignVCenter)
        self._action_text = ""
        self._action_done = None

        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(28)
        shadow.setOffset(0, 6)
        shadow.setColor(QColor(0, 0, 0, 120))
        self.card.setGraphicsEffect(shadow)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._fade_out)

        self._anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._anim.setDuration(FADE_MS)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.finished.connect(self._on_anim_done)
        self._hiding = False

        self._ts = 0

    # ---------------------------------------------------------------- 配色
    def apply_palette(self, p: dict):
        self._ts = 0
        self.setStyleSheet(
            f"""
            QFrame#toastCard {{
                background: {p['panel_alt']};
                border: 1px solid {p['border_strong']};
                border-radius: 12px;
            }}
            QFrame#toastBar {{
                background: {p['accent']};
                border-radius: 1px;
            }}
            QLabel#toastTitle {{
                color: {p['text']};
                font-size: 13px;
                font-weight: 700;
            }}
            QLabel#toastBody {{
                color: {p['text_mid']};
                font-size: 12px;
            }}
            QPushButton#toastCopy {{
                color: #ffffff;
                background: {p['accent']};
                border: none;
                border-radius: 7px;
                padding: 5px 12px;
                font-size: 12px;
                font-weight: 700;
            }}
            QPushButton#toastCopy:hover {{
                background: {p['accent_dark']};
            }}
            QPushButton#toastCopy:disabled {{
                background: {p['panel']};
                color: {p['text_sub']};
            }}
            """
        )

    # ---------------------------------------------------------------- 显示
    def show_message(self, title: str, body: str, ms: int = 3000,
                     copy_text: str = "", copy_label: str = "复制", on_copy=None):
        self.title_label.setText(str(title))
        self.body_label.setText(str(body))
        self.body_label.setVisible(bool(str(body).strip()))
        self._action_text = copy_text or ""
        self._action_done = on_copy
        if self._action_text:
            self.btn_copy.setEnabled(True)
            self.btn_copy.setText(f"{copy_label} {self._action_text}" if copy_label == "复制"
                                  else copy_label)
            self.btn_copy.setVisible(True)
        else:
            self.btn_copy.setVisible(False)
        self._place()
        self._timer.stop()
        self._hiding = False
        self._anim.stop()
        self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.start()
        if ms > 0:
            self._timer.start(max(800, int(ms)))

    def _copy(self):
        text = self._action_text
        if not text:
            return
        QGuiApplication.clipboard().setText(text)
        self.btn_copy.setText("已复制 ✓")
        self.btn_copy.setEnabled(False)
        if callable(self._action_done):
            try:
                self._action_done(text)
            except Exception:
                pass
        self._timer.start(1600)

    def _place(self):
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        geo = screen.availableGeometry() if screen is not None else self.geometry()
        self.adjustSize()
        x = geo.x() + geo.width() - self.width() - MARGIN
        y = geo.y() + geo.height() - self.height() - MARGIN
        self.move(max(geo.x(), x), max(geo.y(), y))

    # ---------------------------------------------------------------- 收尾
    def _fade_out(self):
        if not self.isVisible():
            return
        self._hiding = True
        self._anim.stop()
        self._anim.setStartValue(self.windowOpacity())
        self._anim.setEndValue(0.0)
        self._anim.start()

    def _on_anim_done(self):
        if self._hiding:
            self._hiding = False
            self.hide()

    def mousePressEvent(self, event):  # noqa: N802
        self._timer.stop()
        self.hide()
        super().mousePressEvent(event)


def notify(parent, palette: dict, title: str, body: str, ms: int = 3000,
           copy_text: str = "", on_copy=None) -> "Toast | None":
    """在 owner（主窗口）上挂一张提示卡片，返回卡片本身方便测试。"""
    toast = getattr(parent, "_toast", None)
    if toast is None:
        toast = Toast()
        setattr(parent, "_toast", toast)
    toast.apply_palette(palette)
    toast.show_message(title, body, ms, copy_text=copy_text, on_copy=on_copy)
    return toast
