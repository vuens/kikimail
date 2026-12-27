"""配色与全局样式表。"""

from __future__ import annotations

LIGHT = {
    "name": "light",
    "bg": "#eef2f8",
    "panel": "#ffffff",
    "panel_alt": "#f6f8fc",
    "hover": "#f2f6ff",
    "border": "#e2e8f2",
    "border_strong": "#cfd8e6",
    "text": "#1e2430",
    "text_mid": "#59647a",
    "text_sub": "#8a94a6",
    "accent": "#2f6fed",
    "accent_dark": "#1f57c8",
    "accent_soft": "#e8f0ff",
    "star": "#f0a020",
    "danger": "#d93025",
    "ok": "#12855b",
    "reader_bg": "#ffffff",
}

DARK = {
    "name": "dark",
    "bg": "#171a21",
    "panel": "#1f232c",
    "panel_alt": "#252a34",
    "hover": "#2b313d",
    "border": "#2e3542",
    "border_strong": "#3b4352",
    "text": "#e6eaf2",
    "text_mid": "#aab4c6",
    "text_sub": "#7d879a",
    "accent": "#5b8cff",
    "accent_dark": "#7ba3ff",
    "accent_soft": "#26344f",
    "star": "#f2b544",
    "danger": "#ff6b60",
    "ok": "#3ecf8e",
    "reader_bg": "#1f232c",
}

FONT_FAMILY = "Microsoft YaHei UI"

# 三种外观风格：明亮 / 暗黑 / 跟随系统
MODES = (
    ("light", "明亮"),
    ("dark", "暗黑"),
    ("auto", "跟随系统"),
)
MODE_KEYS = tuple(key for key, _ in MODES)
MODE_LABELS = dict(MODES)
DEFAULT_MODE = "auto"

_PALETTES = {"light": LIGHT, "dark": DARK}


def _windows_dark() -> bool | None:
    """读注册表：AppsUseLightTheme=0 表示系统是深色。读不到返回 None。"""
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return int(value) == 0
    except Exception:
        return None


def _qt_dark() -> bool | None:
    """Qt 6.5+ 的 colorScheme 兜底（非 Windows 或注册表读不到时用）。"""
    try:
        from PyQt6.QtCore import Qt
        from PyQt6.QtGui import QGuiApplication

        scheme = getattr(QGuiApplication.styleHints(), "colorScheme", None)
        if scheme is None:
            return None
        return scheme() == Qt.ColorScheme.Dark
    except Exception:
        return None


def system_is_dark() -> bool:
    dark = _windows_dark()
    if dark is None:
        dark = _qt_dark()
    return bool(dark)


def system_mode() -> str:
    return "dark" if system_is_dark() else "light"


def normalize(mode: str | None) -> str:
    value = (mode or DEFAULT_MODE).strip().lower()
    return value if value in MODE_KEYS else DEFAULT_MODE


def resolve(mode: str | None) -> dict:
    """把 light / dark / auto 解析成实际配色。"""
    value = normalize(mode)
    name = system_mode() if value == "auto" else value
    return _PALETTES.get(name, LIGHT)


def mode_label(mode: str | None) -> str:
    return MODE_LABELS.get(normalize(mode), MODE_LABELS[DEFAULT_MODE])


def stylesheet(p: dict) -> str:
    return f"""
    QWidget {{
        font-family: "{FONT_FAMILY}", "Segoe UI", sans-serif;
        font-size: 13px;
        color: {p['text']};
    }}
    QMainWindow, QDialog {{ background: {p['bg']}; }}
    QToolTip {{
        background: {p['panel']}; color: {p['text']};
        border: 1px solid {p['border_strong']}; padding: 4px 6px;
    }}
    QTreeWidget {{
        background: {p['panel']};
        border: none;
        outline: 0;
        padding: 4px 6px 8px 6px;
    }}
    QTreeWidget::item {{
        height: 34px;
        border-radius: 8px;
        padding-left: 4px;
    }}
    QTreeWidget::item:hover {{ background: {p['hover']}; }}
    QTreeWidget::item:selected {{
        background: {p['accent_soft']};
        color: {p['accent']};
    }}
    /* 注意：这里不要写 QTreeWidget::branch 的样式。一旦给它设了任何属性，
       展开三角就交给样式表画，BigBranchStyle 里那个自己画的大三角就不生效了。 */
    QListView {{
        background: {p['panel']};
        border: none;
        outline: 0;
    }}
    QLineEdit, QComboBox, QSpinBox, QPlainTextEdit, QTextEdit {{
        background: {p['panel']};
        border: 1px solid {p['border']};
        border-radius: 7px;
        padding: 6px 9px;
        selection-background-color: {p['accent']};
        selection-color: #ffffff;
    }}
    QSpinBox {{ padding-right: 20px; }}
    QLineEdit:focus, QComboBox:focus, QSpinBox:focus,
    QPlainTextEdit:focus, QTextEdit:focus {{
        border: 1px solid {p['accent']};
    }}
    QComboBox::drop-down {{ border: none; width: 18px; }}
    QComboBox QAbstractItemView {{
        background: {p['panel']};
        border: 1px solid {p['border']};
        selection-background-color: {p['accent_soft']};
        selection-color: {p['text']};
        outline: 0;
    }}
    QPushButton {{
        background: {p['panel_alt']};
        border: 1px solid {p['border']};
        border-radius: 7px;
        padding: 6px 14px;
    }}
    QPushButton:hover {{ background: {p['hover']}; border-color: {p['border_strong']}; }}
    QPushButton:pressed {{ background: {p['accent_soft']}; }}
    QPushButton:disabled {{ color: {p['text_sub']}; }}
    QPushButton#primary {{
        background: {p['accent']};
        color: #ffffff;
        border: 1px solid {p['accent']};
        font-weight: 600;
    }}
    QPushButton#primary:hover {{ background: {p['accent_dark']}; }}
    QPushButton#ghost {{
        background: transparent;
        border: 1px solid transparent;
        padding: 5px 9px;
    }}
    QPushButton#ghost:hover {{ background: {p['hover']}; border-color: {p['border']}; }}
    QPushButton#ghost:checked {{ background: {p['accent_soft']}; color: {p['accent']}; }}
    QLabel#h1 {{ font-size: 17px; font-weight: 700; }}
    QLabel#sub {{ color: {p['text_sub']}; }}
    QLabel#section {{ color: {p['text_sub']}; font-size: 12px; font-weight: 600; }}
    QFrame#card {{
        background: {p['panel']};
        border: 1px solid {p['border']};
        border-radius: 10px;
    }}
    QFrame#hline {{ color: {p['border']}; max-height: 1px; }}
    QFrame#reader {{
        background: {p['reader_bg']};
        border-left: 1px solid {p['border']};
    }}
    QTextBrowser {{
        background: {p['reader_bg']};
        border: none;
        padding: 6px 14px;
    }}
    QSplitter::handle {{ background: {p['border']}; }}
    QSplitter::handle:horizontal {{ width: 1px; }}
    QStatusBar {{ background: {p['panel_alt']}; border-top: 1px solid {p['border']}; }}
    QStatusBar QLabel {{ color: {p['text_sub']}; padding: 0 6px; }}
    QMenuBar {{ background: {p['panel']}; border-bottom: 1px solid {p['border']}; }}
    QMenuBar::item {{ padding: 5px 10px; background: transparent; }}
    QMenuBar::item:selected {{ background: {p['hover']}; }}
    QMenu {{
        background: {p['panel']};
        border: 1px solid {p['border_strong']};
        padding: 4px;
    }}
    QMenu::item {{ padding: 6px 22px 6px 18px; border-radius: 5px; }}
    QMenu::item:selected {{ background: {p['accent_soft']}; color: {p['accent']}; }}
    QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
    QScrollBar::handle:vertical {{
        background: {p['border_strong']}; border-radius: 5px; min-height: 28px;
    }}
    QScrollBar::handle:vertical:hover {{ background: {p['text_sub']}; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
    QCheckBox {{ spacing: 6px; }}
    /* 邮箱设置那种分段 tab：做大一点、给圆角，别缩成一小块点不中 */
    QTabWidget::pane {{
        border: 1px solid {p['border']};
        border-radius: 10px;
        background: {p['panel']};
        top: -1px;
    }}
    QTabWidget::tab-bar {{ left: 2px; }}
    QTabBar {{ qproperty-drawBase: 0; }}
    QTabBar::tab {{
        background: {p['panel_alt']};
        color: {p['text_mid']};
        border: 1px solid {p['border']};
        border-bottom: none;
        border-top-left-radius: 9px;
        border-top-right-radius: 9px;
        padding: 12px 22px;
        margin-right: 6px;
        min-width: 60px;
        min-height: 22px;
        font-size: 14px;
    }}
    QTabBar::tab:hover {{ background: {p['hover']}; color: {p['text']}; }}
    QTabBar::tab:selected {{
        background: {p['panel']};
        color: {p['accent']};
        font-weight: 600;
        border-color: {p['accent']};
    }}
    QTableWidget, QListWidget {{
        background: {p['panel']};
        border: 1px solid {p['border']};
        border-radius: 8px;
        gridline-color: {p['border']};
        outline: 0;
    }}
    QListWidget::item {{ color: {p['text']}; padding: 3px 4px; border-radius: 6px; }}
    QListWidget::item:selected {{ background: {p['accent_soft']}; color: {p['text']}; }}
    QTableWidget::item {{ color: {p['text']}; }}
    QTableWidget::item:selected {{ background: {p['accent_soft']}; color: {p['text']}; }}
    QHeaderView::section {{
        background: {p['panel_alt']};
        border: none;
        border-bottom: 1px solid {p['border']};
        padding: 6px 8px;
        color: {p['text_mid']};
    }}
    """
