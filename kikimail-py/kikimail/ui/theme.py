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

# 配色方案：只换强调色，底子还是那两套（明亮 / 暗黑）。
# 网易邮箱大师的「自定义皮肤」卖的就是这个——本地做起来零成本。
VARIANTS = (
    ("classic", "经典蓝", "#2f6fed"),
    ("violet", "紫罗兰", "#7c5cff"),
    ("teal", "松石绿", "#0f9d8a"),
    ("amber", "琥珀橙", "#e08b1f"),
    ("rose", "玫瑰红", "#e0447a"),
)
VARIANT_KEYS = tuple(key for key, _label, _color in VARIANTS)
VARIANT_LABELS = {key: label for key, label, _color in VARIANTS}
DEFAULT_VARIANT = "classic"


def _rgb(color: str) -> tuple[int, int, int]:
    text = (color or "").lstrip("#")
    if len(text) != 6:
        return (47, 111, 237)
    return int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)


def _hex(rgb: tuple[float, float, float]) -> str:
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(round(v)))) for v in rgb)


def mix(color_a: str, color_b: str, t: float) -> str:
    """把 a 按比例 t 混进 b（t=0 全是 b，t=1 全是 a）。"""
    ra, ga, ba = _rgb(color_a)
    rb, gb, bb = _rgb(color_b)
    t = max(0.0, min(1.0, float(t)))
    return _hex((ra * t + rb * (1 - t), ga * t + gb * (1 - t), ba * t + bb * (1 - t)))


def normalize_variant(variant: str | None) -> str:
    value = (variant or DEFAULT_VARIANT).strip().lower()
    return value if value in VARIANT_KEYS else DEFAULT_VARIANT


def variant_label(variant: str | None) -> str:
    return VARIANT_LABELS.get(normalize_variant(variant), VARIANT_LABELS[DEFAULT_VARIANT])


def apply_variant(base: dict, variant: str | None) -> dict:
    """按配色方案给一套调色板换强调色（不认识的方案原样返回）。"""
    key = normalize_variant(variant)
    palette = dict(base)
    accent = dict((k, c) for k, _l, c in VARIANTS).get(key)
    if not accent or key == DEFAULT_VARIANT:
        palette["variant"] = DEFAULT_VARIANT
        return palette
    dark = base.get("name") == "dark"
    palette["accent"] = accent
    palette["accent_dark"] = mix("#ffffff" if dark else "#000000", accent, 0.26)
    # 选中/悬停底色：往面板色里掺一点点强调色（暗黑下掺得稍多才看得出来）
    palette["accent_soft"] = mix(accent, base["panel"], 0.18 if dark else 0.14)
    palette["variant"] = key
    return palette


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


def resolve(mode: str | None, variant: str | None = None) -> dict:
    """把 light / dark / auto 解析成实际配色，再叠一层配色方案。"""
    value = normalize(mode)
    name = system_mode() if value == "auto" else value
    return apply_variant(_PALETTES.get(name, LIGHT), variant)


def mode_label(mode: str | None) -> str:
    return MODE_LABELS.get(normalize(mode), MODE_LABELS[DEFAULT_MODE])


def _tick_path(p: dict) -> str:
    """给「已勾选」的方框画一枚对勾，返回 QSS 能直接用的文件路径。

    QSS 一旦给 ::indicator 写了尺寸/边框，Qt 就改成自己画：勾面里不会再出现系统那种
    小黑勾（深色主题下几乎看不见），所以对勾得我们自己给一张图。图按配色画一次、
    存在程序数据目录里，不往仓库塞二进制。
    """
    from PyQt6.QtCore import QPointF, Qt as _Qt
    from PyQt6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen

    from ..config import app_home

    color = (p.get("panel") or "#ffffff").lstrip("#")
    name = f"tick-{color}.png"
    folder = app_home() / "ui"
    path = folder / name
    if path.exists():
        return str(path).replace("\\", "/")
    try:
        folder.mkdir(parents=True, exist_ok=True)
        # 用 QImage 而不是 QPixmap：没有 QApplication 的时候（自检、离屏工具）也能画
        img = QImage(32, 32, QImage.Format.Format_ARGB32)
        img.fill(QColor(0, 0, 0, 0))
        painter = QPainter(img)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(QColor(p["panel"]), 4.6)
        pen.setCapStyle(_Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(_Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        curve = QPainterPath(QPointF(8.0, 17.0))
        curve.lineTo(QPointF(13.6, 22.6))
        curve.lineTo(QPointF(24.2, 9.4))
        painter.drawPath(curve)
        painter.end()
        img.save(str(path), "PNG")
    except Exception:
        return ""
    return str(path).replace("\\", "/")


def _chevron_path(p: dict) -> str:
    """下拉箭头的图（一个朝下的小折线）。

    QToolButton 自带的 menu-indicator 在带文字的按钮上总是贴着右下角，看着是歪的；
    干脆自己画一枚细折线，用 QSS 摆到垂直居中的位置。
    """
    from PyQt6.QtCore import QPointF, Qt as _Qt
    from PyQt6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen

    from ..config import app_home

    color = (p.get("text_mid") or "#888888").lstrip("#")
    name = f"chevron-{color}.png"
    folder = app_home() / "ui"
    path = folder / name
    if path.exists():
        return str(path).replace("\\", "/")
    try:
        folder.mkdir(parents=True, exist_ok=True)
        img = QImage(24, 24, QImage.Format.Format_ARGB32)
        img.fill(QColor(0, 0, 0, 0))
        painter = QPainter(img)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(QColor(p.get("text_mid") or "#888888"), 3.0)
        pen.setCapStyle(_Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(_Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        curve = QPainterPath(QPointF(6.5, 9.5))
        curve.lineTo(QPointF(12.0, 15.0))
        curve.lineTo(QPointF(17.5, 9.5))
        painter.drawPath(curve)
        painter.end()
        img.save(str(path), "PNG")
    except Exception:
        return ""
    return str(path).replace("\\", "/")


def stylesheet(p: dict) -> str:
    tick = _tick_path(p)
    chev = _chevron_path(p)
    return f"""
    QWidget {{
        font-family: "{FONT_FAMILY}", "Segoe UI", sans-serif;
        font-size: 13px;
        color: {p['text']};
    }}
    QMainWindow, QDialog {{ background: {p['bg']}; }}
    /* 表单装进 QScrollArea 后，滚动区里的标签/复选框会退回系统默认色（深底黑字、看不清），
       这里显式给它们上主题色，并让滚动区自身透明。 */
    QScrollArea {{ background: transparent; border: none; }}
    QScrollArea > QWidget > QWidget {{ background: transparent; }}
    QLabel, QCheckBox, QRadioButton {{ color: {p['text']}; background: transparent; }}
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
    /* 行高交给 AccountBadgeDelegate：普通行 34px，三块之间的分隔行只有 7px，
       写死在这里会把分隔行也顶成 34px（上下各留 16px 白）。 */
    /* 注意：这里不能给 item 加 border-radius —— 侧栏是三列，圆角会按列各画一次，
       选中一行会变成「文字条 + 两个空圆角块」。直角的话三列连成一条完整高亮。 */
    QTreeWidget::item {{
        border-radius: 0px;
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
    /* 输入框里留出足够的内空：只给 padding 时，系统把字号放大（辅助功能里的「文本大小」、
       或高 DPI 下的字体替换）会把文字顶到上下边框上，占位提示被切掉半行。
       这里再给一个 min-height，让内空跟着字体走，不靠 padding 硬撑。 */
    QLineEdit, QComboBox, QSpinBox {{
        background: {p['panel']};
        border: 1px solid {p['border']};
        border-radius: 7px;
        padding: 5px 9px;
        min-height: 24px;
        selection-background-color: {p['accent']};
        selection-color: #ffffff;
    }}
    QPlainTextEdit, QTextEdit {{
        background: {p['panel']};
        border: 1px solid {p['border']};
        border-radius: 7px;
        padding: 5px 9px;
        selection-background-color: {p['accent']};
        selection-color: #ffffff;
    }}
    QSpinBox {{ padding-right: 8px; }}
    /* 端口这类数字直接手输就行：Qt 默认画的那对箭头在圆角框里会变成两根碎线，干脆不要 */
    QSpinBox::up-button, QSpinBox::down-button {{ width: 0; height: 0; border: none; }}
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
    /* 读信页那一排图标钮：星标、翻译、朗读、亮暗、长截图、PDF 都用图标，省地方 */
    QPushButton#iconbtn {{
        background: transparent;
        border: 1px solid transparent;
        border-radius: 7px;
        padding: 0;
        font-size: 15px;
        color: {p['text_mid']};
    }}
    QPushButton#iconbtn:hover {{ background: {p['hover']}; border-color: {p['border']}; color: {p['text']}; }}
    QPushButton#iconbtn:checked {{ background: {p['accent_soft']}; color: {p['accent']}; }}
    /* 星标那颗心：标上的用红色，没标的是空心灰 */
    QPushButton#iconbtn[heart="on"] {{ color: {p['danger']}; }}
    QLabel#h1 {{ font-size: 17px; font-weight: 700; }}
    /* 列表上方那句「收件箱 · 某某@gmail.com」：比原来的大标题小一号，别压过列表本身 */
    QLabel#listTitle {{ font-size: 14px; font-weight: 700; color: {p['text']}; }}
    QLabel#sub {{ color: {p['text_sub']}; }}
    /* 列表上方的操作条：文件夹下拉 + 分类页签 + 筛选（照网易邮箱大师的排布） */
    QWidget#listbar {{ background: transparent; }}
    QToolButton#listChip, QToolButton#catChip {{
        background: transparent;
        border: 1px solid transparent;
        border-radius: 7px;
        padding: 3px 8px;
        color: {p['text_mid']};
    }}
    QToolButton#listChip:hover, QToolButton#catChip:hover {{
        background: {p['hover']}; border-color: {p['border']};
    }}
    QToolButton#listChip {{
        background: {p['panel_alt']}; border: 1px solid {p['border']}; color: {p['text']};
        font-weight: 600;
        padding: 3px 22px 3px 9px;
    }}
    /* 箭头自己摆到垂直居中，别让 Qt 塞到右下角去 */
    QToolButton#listChip::menu-indicator {{
        image: url({chev});
        width: 10px;
        height: 10px;
        subcontrol-origin: padding;
        subcontrol-position: center right;
        right: 6px;
        top: 0px;
    }}
    QToolButton#catChip:checked {{
        background: {p['accent_soft']}; color: {p['accent']}; font-weight: 600;
    }}
    QToolButton#catAdd {{
        background: transparent; border: none; color: {p['text_sub']};
        padding: 2px 5px; border-radius: 10px;
    }}
    QToolButton#catAdd:hover {{ background: {p['hover']}; color: {p['text']}; }}
    QLabel#filterOn {{
        color: {p['accent']}; background: {p['accent_soft']};
        border-radius: 9px; padding: 1px 8px; font-size: 12px;
    }}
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
    QStatusBar {{ background: {p['panel_alt']}; border-top: 1px solid {mix(p['border'], p['panel_alt'], 0.35)}; }}
    QStatusBar QLabel {{ color: {p['text_sub']}; padding: 0 6px; }}
    QMenuBar {{ background: {p['panel']}; border-bottom: 1px solid {p['border']}; }}
    QMenuBar::item {{ padding: 5px 10px; background: transparent; }}
    QMenuBar::item:selected {{ background: {p['hover']}; }}
    /* 主窗口顶条中间那排菜单：一排圆角胶囊，容器底由 TitleBar 自己画 */
    QMenuBar#menubar {{ background: transparent; padding: 0; border: 0; }}
    QMenuBar#menubar::item {{
        padding: 4px 15px;
        margin: 0 1px;
        border-radius: 13px;
        background: transparent;
        color: {p['text_mid']};
    }}
    QMenuBar#menubar::item:selected {{ background: {p['hover']}; color: {p['text']}; }}
    QMenuBar#menubar::item:pressed {{ background: {p['hover']}; color: {p['text']}; }}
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
    QCheckBox {{ spacing: 8px; }}
    /* 复选框要一眼看出勾没勾：自画方框 + 实心强调色 + 白色对勾，
       系统那种「一根小黑勾、深色主题下看不见」的样式不再用。 */
    QCheckBox::indicator, QRadioButton::indicator {{
        width: 17px; height: 17px;
        border: 1.5px solid {p['border_strong']};
        border-radius: 4px;
        background: {p['panel']};
    }}
    QCheckBox::indicator:hover, QRadioButton::indicator:hover {{
        border-color: {p['accent']};
    }}
    QCheckBox::indicator:checked {{
        background: {p['accent']};
        border-color: {p['accent']};
        image: url({tick});
    }}
    QCheckBox::indicator:indeterminate {{
        background: {p['accent_soft']};
        border-color: {p['accent']};
    }}
    QCheckBox::indicator:disabled {{
        background: {p['bg']}; border-color: {p['border']};
    }}
    QCheckBox::indicator:checked:disabled {{
        background: {p['border_strong']}; border-color: {p['border_strong']};
        image: url({tick});
    }}
    QRadioButton {{ spacing: 8px; }}
    QRadioButton::indicator {{ border-radius: 9px; }}
    QRadioButton::indicator:checked {{
        background: {p['panel']};
        border: 5px solid {p['accent']};
    }}
    QCheckBox:disabled, QRadioButton:disabled {{ color: {p['text_sub']}; }}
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
        padding: 12px 18px;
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
