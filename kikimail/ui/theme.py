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
    QTreeWidget::branch {{ background: transparent; }}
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
    QTableWidget, QListWidget {{
        background: {p['panel']};
        border: 1px solid {p['border']};
        border-radius: 8px;
        gridline-color: {p['border']};
        outline: 0;
    }}
    QHeaderView::section {{
        background: {p['panel_alt']};
        border: none;
        border-bottom: 1px solid {p['border']};
        padding: 6px 8px;
        color: {p['text_mid']};
    }}
    """
