"""主窗口：三栏布局（聚合侧栏 / 邮件列表 / 阅读区）。"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time
from html import escape

from PyQt6.QtCore import (
    QAbstractAnimation, QEasingCurve, QEvent, QModelIndex, QPoint, QPropertyAnimation, QRect, QSize,
    Qt, QTimer, QVariantAnimation,
)
from PyQt6.QtGui import (
    QAction, QActionGroup, QColor, QFont, QFontMetrics, QGuiApplication, QKeySequence, QPalette,
)
from PyQt6.QtWidgets import (
    QAbstractItemView, QApplication, QDialog, QFileDialog, QFrame, QGraphicsOpacityEffect,
    QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QMainWindow, QMenu, QMenuBar,
    QMessageBox, QPushButton, QSizePolicy, QSplitter, QStatusBar, QSystemTrayIcon, QToolButton,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from .. import autobackup, autostart, lock, threadview, translate, tts, urlsafe, winframe, workers
from ..netmail import is_hidden_folder
from ..config import (
    DEFAULT_GROUP_MODE, GROUP_MODE_KEYS, GROUP_MODE_LABELS, ROLE_ORDER, VIEWS, app_home,
)
from ..db import group_conversations, group_senders
from ..mailparse import fmt_full_date, fmt_size
from ..version import APP_BUILD, APP_NAME, APP_NAME_CN, APP_VERSION
from . import export, theme
from .dialogs import (
    AboutDialog, AccountDialog, AccountsDialog, AttachmentsDialog, CloudFilesDialog, ComposeDialog,
    LinkCheckDialog, OAuthClientsDialog, PreferencesDialog, RecentDialog, RuleEditDialog,
    RulePacksDialog, RulesDialog, ShortcutsDialog,
)
from .widgets import (
    BADGE_ROLE, SEP_ROW_H, AccountTree, BigBranchStyle, FlowLayout, MailReader, MessageListView,
    SenderCard, TitleBar, WindowButton,
    app_icon, badge_icon, dot_icon, grip_icon, line_icon,
)
from .webreader import HAVE_WEBENGINE, WebMailReader

_IMG_RE = re.compile(r"<img[^>]+src=[\"']?https?:", re.IGNORECASE)

def _chunks(seq, size: int):
    """把 uid 列表切成小段：一次给服务器的量太大，IMAP 会自己把连接拖死。"""
    for i in range(0, len(seq), size):
        yield seq[i:i + size]


class _Splitter(QSplitter):
    """三栏分隔器：自己尺寸一变就通知主窗口按比例重排。

    QSplitter 在拉伸窗口时按「谁想变宽」来分配，列表这种带大量条目的控件
    会把多出来的宽度全吃掉，正文只剩一条缝。这里改成按上次的比例分配。
    """

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        owner = getattr(self, "_owner", None)
        if owner is not None:
            # 直接在自己 resize 里 setSizes 会被这一轮布局覆盖，等它走完再分配
            QTimer.singleShot(0, owner._rebalance_splitter)


class _Grip(QWidget):
    """无边框窗口四边 / 四角的透明抓取条：按住拖动就是缩放窗口。

    无边框窗口没有系统那圈可拖的边，只能自己算几何：按下时记住原位置和
    鼠标点，移动时按拖的距离改 window 的 geometry，最小尺寸照窗口设置来。
    """

    def __init__(self, win, edges, cursor):
        super().__init__(win)
        self.win = win
        self.edges = edges
        self.setCursor(cursor)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._press = None
        self._geo = None

    def _system_resize(self) -> bool:
        """把「拖边」交回系统（窗口有 WS_THICKFRAME 就行）：系统自己缩窗口，
        不会像 Qt 逐帧 setGeometry 那样让 WebEngine 一顿一顿重绘。"""
        if sys.platform != "win32":
            return False
        try:
            import ctypes

            E = Qt.Edge
            code = 0
            left = bool(self.edges & E.LeftEdge)
            right = bool(self.edges & E.RightEdge)
            top = bool(self.edges & E.TopEdge)
            bottom = bool(self.edges & E.BottomEdge)
            if left and top:
                code = 13  # HTTOPLEFT
            elif right and top:
                code = 14  # HTTOPRIGHT
            elif left and bottom:
                code = 16  # HTBOTTOMLEFT
            elif right and bottom:
                code = 17  # HTBOTTOMRIGHT
            elif left:
                code = 10  # HTLEFT
            elif right:
                code = 11  # HTRIGHT
            elif top:
                code = 12  # HTTOP
            elif bottom:
                code = 15  # HTBOTTOM
            if not code:
                return False
            user = ctypes.windll.user32
            user.GetWindowLongPtrW.restype = ctypes.c_void_p
            user.GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
            hwnd = ctypes.c_void_p(int(self.win.winId()))
            style = int(user.GetWindowLongPtrW(hwnd, -16) or 0)  # GWL_STYLE
            if not (style & 0x00040000):  # WS_THICKFRAME，没有就交给 Qt 那套
                return False
            user.ReleaseCapture()
            user.SendMessageW(hwnd, 0x00A1, ctypes.c_size_t(code), 0)  # WM_NCLBUTTONDOWN
            return True
        except Exception:
            return False

    def mousePressEvent(self, ev):
        if ev.button() == Qt.MouseButton.LeftButton:
            if self._system_resize():
                ev.accept()
                return
            self._press = ev.globalPosition().toPoint()
            self._geo = self.win.geometry()
            self.grabMouse()
            ev.accept()
            return
        super().mousePressEvent(ev)

    def mouseMoveEvent(self, ev):
        if self._press is None or self._geo is None:
            return
        gp = ev.globalPosition().toPoint()
        dx = gp.x() - self._press.x()
        dy = gp.y() - self._press.y()
        geo = QRect(self._geo)
        min_w = max(self.win.minimumWidth(), 560)
        min_h = max(self.win.minimumHeight(), 420)
        if self.edges & Qt.Edge.LeftEdge:
            geo.setLeft(min(geo.left() + dx, geo.right() - min_w + 1))
        elif self.edges & Qt.Edge.RightEdge:
            geo.setRight(max(geo.right() + dx, geo.left() + min_w - 1))
        if self.edges & Qt.Edge.TopEdge:
            geo.setTop(min(geo.top() + dy, geo.bottom() - min_h + 1))
        elif self.edges & Qt.Edge.BottomEdge:
            geo.setBottom(max(geo.bottom() + dy, geo.top() + min_h - 1))
        self.win.setGeometry(geo)
        ev.accept()

    def mouseReleaseEvent(self, ev):
        self._press = None
        self._geo = None
        self.releaseMouse()
        ev.accept()

# 聚合视图 → 线条图标名（line_icon 的 kind）
GLYPH_ICONS = {
    "inbox_all": "inbox",
    "unread": "unread",
    "todo": "todo",
    "flagged": "flag",
    "attach": "attach",
    "snoozed": "clock",
    "all": "all",
    "junk": "junk",
    "trash": "trash",
}

# 账户下面直接铺开的「标准文件夹」：名字照网易邮箱大师，前面配一条细线图标。
# 其余自建夹收进「我的文件夹」、标签收进「标签」，都是三级。
STD_FOLDER_LABELS = {
    "inbox": "收件箱",
    "starred": "星标邮件",
    "important": "重要邮件",
    "sent": "已发送",
    "drafts": "草稿箱",
    "archive": "存档",
    "junk": "垃圾邮件",
    "trash": "已删除",
}
STD_FOLDER_ICONS = {
    "inbox": "inbox",
    "starred": "star",
    "important": "important",
    "sent": "sent",
    "drafts": "drafts",
    "archive": "all",
    "junk": "junk",
    "trash": "trash",
}


def _hier_folders(rows: list) -> list:
    """把二级目录（服务器上的 父/子）排到它父目录后面，其余保持原有角色排序的相对顺序。"""
    pos = {r["name"]: i for i, r in enumerate(rows)}
    total = len(rows)

    def key(r):
        parts = [p for p in (r["name"] or "").split("/") if p]
        root = parts[0] if parts else ""
        # Gmail 的 [Gmail] 容器已经被跳过了，这类子项的「根」就是它自己，
        # 否则查不到父项位置会被统统排到最底下。
        if root not in pos:
            root = r["name"]
        return (pos.get(root, total), len(parts), pos.get(r["name"], total))

    return sorted(rows, key=key)


class MainWindow(QMainWindow):
    # 窗口四角圆角半径（逻辑像素；按 DPI 换算成物理像素再裁区域）
    ROUND_RADIUS = 18

    def __init__(self, store, palette: dict | None = None, mode: str | None = None):
        super().__init__()
        self.store = store
        self.mode = theme.normalize(mode or store.get_setting("theme", theme.DEFAULT_MODE))
        self.variant = theme.normalize_variant(store.get_setting("theme_variant", theme.DEFAULT_VARIANT))
        self.p = palette or theme.resolve(self.mode, self.variant)
        self.sync_paused = store.get_setting("sync_paused", "0") == "1"
        self._unread = 0
        # 聚合（会话）阅读页里当前展开的那封：0 = 默认展开最上面（最新）那封
        self._thread_expanded = 0
        self._thread_loading = 0
        # 聚合邮件的「二级列表」：非空表示中间列现在显示的是某一组的全部邮件，
        # 标题变成「XX 的所有邮件」，跟主列表一样的行、点一封看一封（照网易邮箱大师）。
        self._group_open_ids: list[int] = []
        self._group_open_title: str = ""
        self._group_open_row: dict | None = None   # 进二级列表前选中的那个聚合行（返回用）
        self._group_old_first: bool = False        # 二级列表排序：False = 新的在上
        # 程序化刷新列表（set_rows 会顺手恢复选中）时不算「用户点了聚合行」，
        # 否则回主列表、切视图之后会被自动又推进二级列表。
        self._suppress_group_open: bool = False
        self.theme_actions: dict = {}
        self.current_view: str | None = "inbox_all"
        self.current_folder_id: int | None = None
        self.current_account_id: int | None = None
        self.current_message_id: int | None = None
        self._rendered_id: int | None = None
        self.current_row: dict | None = None
        self.group_mode = self._load_group_mode()
        self.acts_group: dict = {}
        self._expanded_account: int | None = None
        self._expanded_views: set[str] = set()   # 哪些聚合视图行是展开着的（重建树后要恢复）
        self._expanded_folders: set[int] = set()  # 哪些一级文件夹下面的二级目录是展开着的
        # 账户下那两个三级分组（「我的文件夹」「标签」）哪个是展开着的，key 形如 "mf:3" / "lb:3"
        self._expanded_groups: set[str] = set()
        # 「所有邮箱」这个分组节点是展开着的吗（默认合着，点开才铺开那些跨账户的快捷视图）
        # 「所有邮箱」分组默认折叠：每次启动都是合着的，要看看里面的视图再自己点开
        self._all_group_open: bool = False

        self.focus_query: str = ""      # 单封邮件右键「聚合」后只看这一组
        self.focus_label: str = ""
        self.focus_mode: str = ""
        self._translation: str = ""     # 当前阅读区正在显示的译文（纯文本，线程视图用）
        self._translation_html: str = ""  # 原位翻译后的正文 HTML（单封阅读时直接顶替原文）
        self._translation_lang: str = ""
        self._codes: list = []
        self._speak = None              # 朗读进程 (Popen, 临时文件)
        self._speak_timer = QTimer(self)
        self._speak_timer.setInterval(400)
        self._speak_timer.timeout.connect(self._poll_speak)
        # 拖边缩放期间先别动圆角区域和分栏比例，要不每帧都在整窗重绘，拖起来一卡一卡的
        self._sizing = False
        self._last_resize = 0.0
        self._settle_timer = QTimer(self)
        self._settle_timer.setSingleShot(True)
        self._settle_timer.setInterval(280)
        self._settle_timer.timeout.connect(self._end_sizing)
        # 读信正文亮/暗：「light」= 强制白底黑字，「dark」= 强制暗色正文，None = 跟主题走
        _bodymode = store.get_setting("reader_body_mode", "")
        self.body_mode = _bodymode if _bodymode in ("light", "dark") else None
        self.tasks: set = set()
        self._key_actions: list = []   # [(QAction, 内置快捷键)]，供快捷键自定义窗口用
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(320)
        self._search_timer.timeout.connect(self.reload_messages)

        self.setWindowTitle(f"{APP_NAME_CN} {APP_NAME} {APP_VERSION}")
        self.setWindowIcon(app_icon())
        self.resize(1320, 820)
        self.setMinimumSize(1020, 640)
        # 原生标题栏吃不到应用主题（亮色界面头顶一条深色条），改成无边框 + 自绘标题栏
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        self._maxed = False           # 我们自己的最大化状态（无边框窗口要自己记）
        self._normal_geo = None       # 还原时要回去的位置和大小
        self._drag_from_max = False

        self._build_ui()
        self._build_menu()
        self._build_tray()
        self.apply_shortcuts()
        self.apply_palette(self.p)
        self._saved_window_state = self._read_window_state()
        self.reload_sidebar()
        self.reload_messages()
        self._update_counts()

        # 跟随系统：每 3 秒对一次系统深色开关，变了就换配色
        self._theme_timer = QTimer(self)
        self._theme_timer.setInterval(3000)
        self._theme_timer.timeout.connect(self._poll_system_theme)
        self._sync_theme_timer()

        self.auto_timer = QTimer(self)
        self.auto_timer.timeout.connect(self.sync_all)
        self._reset_auto_timer()

        # 稍后处理：每分钟看一次有没有到点的
        self._snooze_timer = QTimer(self)
        self._snooze_timer.setInterval(60_000)
        self._snooze_timer.timeout.connect(self._check_snooze)
        self._snooze_timer.start()

        # 定时待办：同样是每分钟看一次，到点弹应用内提醒
        self._todo_timer = QTimer(self)
        self._todo_timer.setInterval(60_000)
        self._todo_timer.timeout.connect(self._check_todo)
        self._todo_timer.start()

        if not self.store.accounts():
            # 没账户只在状态栏提示，不自动弹「添加账户」——以前自动收信的定时器
            # 每隔几分钟就调一次 sync_all，会把这个对话框反复弹出来
            QTimer.singleShot(300, self._no_account_hint)
        # 规则包：到点就在后台静默更新一次（默认每 3 天）
        QTimer.singleShot(4000, self.auto_rulepacks)
        # 大师空间（WebDAV）用量：启动后悄悄查一次，之后每 30 分钟刷一次
        self._dav_timer = QTimer(self)
        self._dav_timer.setInterval(30 * 60_000)
        self._dav_timer.timeout.connect(self.refresh_dav_usage)
        QTimer.singleShot(15_000, self.refresh_dav_usage)
        self._dav_timer.start()
        # 自动备份：每 10 分钟看一次到没到点（开机后 90 秒先看一次）
        self._autobackup_busy = False
        self._autobackup_timer = QTimer(self)
        self._autobackup_timer.setInterval(10 * 60_000)
        self._autobackup_timer.timeout.connect(self._maybe_autobackup)
        QTimer.singleShot(90_000, self._maybe_autobackup)
        self._autobackup_timer.start()
        # 应用内提示卡片（自绘，跟随配色）
        self._toast = None
        self._reader_sizes = None
        self._side_sizes = None
        # 右侧栏上次是收起状态的话，等布局走完再收
        QTimer.singleShot(0, self._restore_reader_off)
        # 左侧栏同理
        QTimer.singleShot(0, self._restore_side_off)

    # ------------------------------------------------------------ 构建
    def _build_ui(self):
        central = QWidget()
        central.setObjectName("root")
        central.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.central = central
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 顶部那条 42px 的条（含胶囊菜单）整条去掉：账户 / 设置 / 帮助 挪到侧栏
        # 左下角做成三个图标，三栏连侧栏 Logo 一起顶到窗口上沿（跟 RS 版一致）。
        self.titlebar = TitleBar(
            self, f"{APP_NAME_CN} {APP_NAME} {APP_VERSION}", APP_BUILD)
        root.addWidget(self.titlebar)
        self.titlebar.setVisible(False)

        # 菜单对象照旧建（勾选态、快捷键都还在），只是不再显示成一条菜单栏
        self.mb = QMenuBar(self.titlebar)
        self.mb.setObjectName("menubar")
        self.mb.setVisible(False)

        # 窗控 + 「开合右侧栏」做成浮层贴窗口右上角，跟原来的窗控一样高（30px）。
        # 父控件同样得是窗口本身：挂在 central 上的话，通栏拖拽带（窗口的直接子控件）
        # 会一直压在浮层上面，三个按钮的上沿点不动。
        self.floatbar = QWidget(self)
        self.floatbar.setObjectName("floatbar")
        fb = QHBoxLayout(self.floatbar)
        fb.setContentsMargins(0, 0, 0, 0)
        fb.setSpacing(2)
        self.btn_reader = QToolButton()
        self.btn_reader.setObjectName("readerToggle")
        self.btn_reader.setAutoRaise(True)
        self.btn_reader.setFixedSize(30, 30)
        self.btn_reader.setToolTip("展开 / 关闭右侧栏")
        self.btn_reader.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_reader.clicked.connect(self.toggle_reader_pane)
        fb.addWidget(self.btn_reader)
        self.btn_min = WindowButton("min", "最小化", self.floatbar)
        self.btn_max = WindowButton("max", "最大化", self.floatbar)
        self.btn_close = WindowButton("close", "关闭", self.floatbar)
        self.btn_min.clicked.connect(self.showMinimized)
        self.btn_max.clicked.connect(self.toggle_max_restore)
        self.btn_close.clicked.connect(self.close)
        for b in (self.btn_min, self.btn_max, self.btn_close):
            fb.addWidget(b)
        self.floatbar.setFixedHeight(30)
        self.floatbar.adjustSize()

        # 顶部 8px 的拖拽带：无边框窗口得留这么一条能把窗口拖着走。
        # 父控件必须是窗口本身，不能挂在 central 上——否则四边的抓取条（_Grip 是窗口的直接子控件）
        # 会盖在中央控件上面，把这条拖拽带连同双击最大化一起吃掉。
        self.dragstrip = QWidget(self)
        self.dragstrip.setObjectName("dragstrip")
        self.dragstrip.setFixedHeight(8)
        self.dragstrip.installEventFilter(self)
        self._drag_on = False

        self._build_grips()

        self.splitter = _Splitter(Qt.Orientation.Horizontal)
        self.splitter._owner = self
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(self._build_sidebar())
        self.splitter.addWidget(self._build_center())
        self.splitter.addWidget(self._build_reader())
        self.splitter.setSizes([316, 400, 526])
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 0)
        self.splitter.setStretchFactor(2, 0)
        # 拉宽窗口时按比例分配（否则列表会把宽度全吃掉，正文只剩一条缝）
        self._split_ratio = [316 / 1242, 400 / 1242, 526 / 1242]
        self._split_applying = False
        self.splitter.splitterMoved.connect(self._on_splitter_moved)
        root.addWidget(self.splitter, 1)
        self.setCentralWidget(central)

        # 这几条「标题条」都按住空白就能拖窗口：侧栏品牌区、中栏顶栏、读信区头部。
        # 只有顶部 8px 那条拖拽带太窄，用户基本都是抓着这几条去拖，之前拖不动就是这里没接上。
        for w in (self.side_head, self.center_toolbar, getattr(self, "reader_head", None)):
            if w is not None:
                w.installEventFilter(self)

        bar = QStatusBar()
        # 折叠左侧栏以后，原来侧栏底部那四颗图标挪到状态栏左边（不再浮在列表上挡字）；
        # 状态栏直接被它们撑成一条细栏，左侧只有这一排图标
        self.status_foot = QWidget()
        self._status_foot_lay = QHBoxLayout(self.status_foot)
        self._status_foot_lay.setContentsMargins(10, 0, 0, 0)
        self._status_foot_lay.setSpacing(4)
        # 同一批菜单/动作的第二套图标（只在折叠侧栏时露出来）
        self.btn_stat_acct = self._foot_btn("person", "账户", 32, 36)
        self.btn_stat_set = self._foot_btn("gear", "设置", 32, 36)
        self.btn_stat_help = self._foot_btn("help", "帮助", 32, 36)
        self.btn_stat_side = self._foot_btn("panel", "展开左侧栏", 32, 36)
        self.btn_stat_side.clicked.connect(lambda *_: self.toggle_side_pane())
        for b in (self.btn_stat_acct, self.btn_stat_set, self.btn_stat_help,
                  self.btn_stat_side):
            self._status_foot_lay.addWidget(b)
        # 别让状态栏把这一排图标拉宽：宽度就按 sizeHint 来
        self.status_foot.setSizePolicy(QSizePolicy.Policy.Maximum,
                                       QSizePolicy.Policy.Preferred)
        self.status_foot.hide()
        self.status_label = QLabel("就绪")
        self.count_label = QLabel("")
        self.dav_label = QLabel("")
        self.dav_label.setVisible(False)
        self.dav_label.setToolTip("自己的 WebDAV（大师空间）用量，每 30 分钟自动刷新一次")
        bar.addWidget(self.status_foot)
        # 状态文字原来在左下角，跟「左下角那四颗图标」抢位置，挪到右下角
        bar.addPermanentWidget(self.status_label)
        bar.addPermanentWidget(self.dav_label)
        bar.addPermanentWidget(self.count_label)
        # 下栏比原来高一截（1.5 倍），图标也跟着放大，看着才不空
        bar.setFixedHeight(40)
        self.setStatusBar(bar)

    def _foot_btn(self, kind: str, tip: str, size: int = 30,
                  fixed_width: int | None = None) -> QToolButton:
        """侧栏左下角那几个图标按钮（账户 / 设置 / 帮助 / 侧栏开合）。

        传了 fixed_width 的是状态栏那套：宽高都锁死，免得把状态栏拉宽。
        """
        b = QToolButton()
        b.setObjectName("sidefoot")
        b.setToolTip(tip)
        b.setAutoRaise(True)
        b.setFixedHeight(size)
        if fixed_width:
            b.setFixedWidth(fixed_width)
            b.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        else:
            b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b._icon_kind = kind
        return b

    def _build_sidebar(self) -> QWidget:
        panel = QWidget()
        panel.setObjectName("sidebar")
        panel.setMinimumWidth(212)
        panel.setMaximumWidth(340)
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(10, 12, 8, 10)
        lay.setSpacing(8)

        # 侧栏头部：只留 logo + 应用名，版本号那行删掉（版本号不再显示在界面上）；
        # 应用名跟 logo 一样高、上下居中对齐
        self.side_lay = lay
        self.side_head = QWidget()
        head = QHBoxLayout(self.side_head)
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(8)
        self.side_logo = QLabel()
        self.side_logo.setPixmap(app_icon(28).pixmap(28, 28))
        self.side_logo.setFixedSize(28, 28)
        head.addWidget(self.side_logo, 0, Qt.AlignmentFlag.AlignVCenter)
        self.side_title = QLabel(APP_NAME)
        f = QFont(self.side_title.font())
        self._brand_pt = f.pointSizeF()
        f.setPointSizeF(f.pointSizeF() + 3)
        f.setBold(True)
        self.side_title.setFont(f)
        self.side_title.setFixedHeight(28)
        self.side_title.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        head.addWidget(self.side_title, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(self.side_head)

        self.btn_compose_side = QPushButton("＋  写邮件")
        self.btn_compose_side.setObjectName("primary")
        self.btn_compose_side.setMinimumHeight(34)
        self.btn_compose_side.clicked.connect(self.compose)
        lay.addWidget(self.btn_compose_side)

        self.tree = AccountTree()
        self.tree.setColumnCount(3)
        self.tree.setHeaderHidden(True)
        self.tree.setStyle(BigBranchStyle(self.tree.style()))  # 展开箭头自己画，细线条
        self.tree.setIndentation(22)
        self.tree.setRootIsDecorated(True)
        self.tree.setAnimated(True)
        # 不能开 uniformRowHeights：三块之间的分隔行只有 7px，普通行 34px，必须各行各算
        self.tree.setUniformRowHeights(False)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)   # ★ + 未读红胶囊
        self.tree.setColumnWidth(1, 34)
        self.tree.header().setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)   # 行尾 ⋮⋮
        self.tree.setColumnWidth(2, 16)
        self.tree.badge_color = self.p["accent"]   # 名字右上角的未读小字跟着主题色走
        self.tree.sep_color = self.p["border"]     # 侧栏三块之间的分隔线
        self.tree.currentItemChanged.connect(self._on_tree_select)
        # 手风琴：展开一个账户就把别的收起来
        self.tree.itemExpanded.connect(self._on_tree_expanded)
        self.tree.itemCollapsed.connect(self._on_tree_collapsed)
        # 再点一次已展开的账户名＝合住
        self.tree.account_clicked.connect(self._on_account_clicked)
        # 一级文件夹：单击打开邮件列表，双击才展开/收起二级目录
        self.tree.itemDoubleClicked.connect(self._on_tree_double_clicked)
        # 右键菜单 + 账户拖动排序（长按或按住 ⋮⋮ 才拖，见 AccountTree）
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._sidebar_menu)
        self.tree.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.tree.setDragEnabled(True)
        self.tree.setDropIndicatorShown(True)
        # InternalMove 是「先删再插」，不会发 rowsMoved，所以听 AccountTree 自己的拖放信号
        self.tree.accounts_dropped.connect(self._on_accounts_dragged)
        lay.addWidget(self.tree, 1)

        # 侧栏左下角：账户 / 设置 / 帮助 三个图标（原来顶部那条菜单挪下来的），
        # 菜单往上弹；「＋ 账户」并进账户菜单的「添加账户…」
        # 第四颗是收起左侧栏，跟右上角那颗「右侧栏开合」对称
        # 图标区上方加一条细分隔线，把它跟上面的账号列表隔开
        foot_sep = QFrame()
        foot_sep.setFrameShape(QFrame.Shape.HLine)
        foot_sep.setObjectName("hline")
        lay.addWidget(foot_sep)
        bottom = QHBoxLayout()
        bottom.setSpacing(4)
        self.btn_foot_acct = self._foot_btn("person", "账户")
        self.btn_foot_set = self._foot_btn("gear", "设置")
        self.btn_foot_help = self._foot_btn("help", "帮助")
        self.btn_foot_side = self._foot_btn("panel", "收起左侧栏")
        self.btn_foot_side.clicked.connect(lambda *_: self.toggle_side_pane())
        for b in (self.btn_foot_acct, self.btn_foot_set, self.btn_foot_help,
                  self.btn_foot_side):
            bottom.addWidget(b, 1)
        lay.addLayout(bottom)
        return panel

    def _build_center(self) -> QWidget:
        panel = QWidget()
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        bar = QWidget()
        bar.setObjectName("toolbar")
        self.center_toolbar = bar
        bar_lay = QHBoxLayout(bar)
        bar_lay.setContentsMargins(12, 10, 12, 8)
        bar_lay.setSpacing(8)
        self.center_bar_lay = bar_lay

        # 折叠左侧栏时，品牌（logo + 应用名）挪到「收取」前面：搜索框是 stretch，
        # 会自动跟着变短。展开时这块整体隐藏。
        self.brand_mini = QWidget()
        bml = QHBoxLayout(self.brand_mini)
        bml.setContentsMargins(0, 0, 2, 0)
        bml.setSpacing(6)
        self.brand_mini_logo = QLabel()
        self.brand_mini_logo.setPixmap(app_icon(22).pixmap(22, 22))
        self.brand_mini_logo.setFixedSize(22, 22)
        bml.addWidget(self.brand_mini_logo, 0, Qt.AlignmentFlag.AlignVCenter)
        self.brand_mini_title = QLabel(APP_NAME)
        mf = QFont(self.brand_mini_title.font())
        mf.setPointSizeF(max(9.0, getattr(self, "_brand_pt", 9.0) + 0.5))
        mf.setBold(True)
        self.brand_mini_title.setFont(mf)
        self.brand_mini_title.setFixedHeight(22)
        self.brand_mini_title.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        bml.addWidget(self.brand_mini_title, 0, Qt.AlignmentFlag.AlignVCenter)
        self.brand_mini.hide()
        bar_lay.addWidget(self.brand_mini)

        # 顶栏三样（收取 / 搜索框 / 聚合）统一 32 高：跟右上角那四颗窗控的中线对齐成一条线，
        # 不然按钮 30、搜索框 36，看着一行两样高。搜索框的 QSS padding 上下改成 0，
        # 32 高里文字照样垂直居中，也不会被切掉上沿。
        self.btn_refresh = QPushButton("⟳ 收取")
        self.btn_refresh.setFixedHeight(32)
        self.btn_refresh.clicked.connect(self.sync_all)
        self.btn_toggle_conv = QPushButton("聚合：" + GROUP_MODE_LABELS[self.group_mode].replace("不聚合", "关"))
        self.btn_toggle_conv.setCheckable(False)
        self.btn_toggle_conv.setObjectName("ghost")
        self.btn_toggle_conv.setFixedHeight(32)
        self.btn_toggle_conv.setToolTip("列表聚合方式（点一下切换）：" + " → ".join(
            GROUP_MODE_LABELS[k] for k in GROUP_MODE_KEYS))
        self.btn_toggle_conv.clicked.connect(self.cycle_group_mode)
        self.search = QLineEdit()
        self.search.setFixedHeight(32)
        self.search.setStyleSheet("QLineEdit { padding-top: 0; padding-bottom: 0; }")
        self.search.setPlaceholderText("搜索：from:张工  subject:环网  has:attachment  is:unread（回车立即搜）")
        self.search.setClearButtonEnabled(True)
        self.search.setToolTip(
            "支持语法：\n"
            "from:某人或地址   to:某人\n"
            "subject:关键词（可加引号）\n"
            "has:attachment   is:unread / is:starred / is:snoozed\n"
            "label:标签   其余词按主题/发件人/摘要模糊匹配"
        )
        self.search.textChanged.connect(lambda *_: self._search_timer.start())
        self.search.returnPressed.connect(self.reload_messages)
        bar_lay.addWidget(self.btn_refresh)
        bar_lay.addWidget(self.search, 1)
        bar_lay.addWidget(self.btn_toggle_conv)
        lay.addWidget(bar)

        self.list_title = QLabel("聚合收件箱")
        self.list_title.setObjectName("listTitle")
        title_box = QWidget()
        tlay = QHBoxLayout(title_box)
        tlay.setContentsMargins(16, 4, 16, 2)
        tlay.setSpacing(6)
        # 进了聚合二级列表才出现：← 返回上一级
        self.btn_back = QToolButton()
        self.btn_back.setObjectName("catAdd")
        self.btn_back.setText("←")
        self.btn_back.setAutoRaise(True)
        self.btn_back.setToolTip("返回上一级列表")
        self.btn_back.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_back.clicked.connect(lambda *_: self.close_group())
        self.btn_back.hide()
        tlay.addWidget(self.btn_back)
        tlay.addWidget(self.list_title)
        tlay.addStretch(1)
        self.list_sub = QLabel("")
        self.list_sub.setObjectName("sub")
        tlay.addWidget(self.list_sub)
        # 二级列表专属：排序（新→旧 / 旧→新）与「⋯」菜单
        self.btn_group_order = QToolButton()
        self.btn_group_order.setObjectName("catAdd")
        self.btn_group_order.setAutoRaise(True)
        self.btn_group_order.setText("旧到新")
        self.btn_group_order.setToolTip("切换这一组的排序：新的在上 / 旧的在上")
        self.btn_group_order.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_group_order.clicked.connect(lambda *_: self._toggle_group_order())
        self.btn_group_order.hide()
        tlay.addWidget(self.btn_group_order)
        self.btn_group_more = QToolButton()
        self.btn_group_more.setObjectName("catAdd")
        self.btn_group_more.setAutoRaise(True)
        self.btn_group_more.setText("⋯")
        self.btn_group_more.setToolTip("这一组的批量操作")
        self.btn_group_more.setCursor(Qt.CursorShape.PointingHandCursor)
        # 菜单不挂在按钮上：InstantPopup 会额外画一个 menu-indicator 箭头，把 ⋯ 挤歪
        self.group_more_menu = QMenu(self.btn_group_more)
        self.btn_group_more.clicked.connect(lambda *_: self._popup_group_more())
        self.btn_group_more.hide()
        tlay.addWidget(self.btn_group_more)
        lay.addWidget(title_box)

        # ---- 列表操作条（照网易邮箱大师：左边文件夹下拉 + 分类页签，右边未读与全标已读）
        self.listbar = QWidget()
        self.listbar.setObjectName("listbar")
        lbar = QHBoxLayout(self.listbar)
        lbar.setContentsMargins(14, 2, 14, 4)
        lbar.setSpacing(3)

        self.btn_folder = QToolButton()
        self.btn_folder.setObjectName("listChip")
        self.btn_folder.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.btn_folder.setCursor(Qt.CursorShape.PointingHandCursor)
        self.folder_menu = QMenu(self.btn_folder)
        self.btn_folder.setMenu(self.folder_menu)
        self.folder_menu.aboutToShow.connect(self._fill_folder_menu)
        lbar.addWidget(self.btn_folder)

        self.cat_box = QWidget()
        self.cat_lay = QHBoxLayout(self.cat_box)
        self.cat_lay.setContentsMargins(6, 0, 0, 0)
        self.cat_lay.setSpacing(2)
        lbar.addWidget(self.cat_box)

        self.btn_cat_add = QToolButton()
        self.btn_cat_add.setObjectName("catAdd")
        self.btn_cat_add.setText("＋")
        self.btn_cat_add.setToolTip("新建分类（就是一个标签，只在本机）")
        self.btn_cat_add.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cat_add.clicked.connect(self._new_category)
        lbar.addWidget(self.btn_cat_add)

        self.btn_cat_rule = QToolButton()
        self.btn_cat_rule.setObjectName("catAdd")
        self.btn_cat_rule.setText("⚙")
        self.btn_cat_rule.setToolTip("设置自动分类规则…")
        self.btn_cat_rule.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cat_rule.clicked.connect(lambda *_: RulesDialog(self.store, self).exec())
        lbar.addWidget(self.btn_cat_rule)
        lbar.addStretch(1)

        # 筛选下拉：和文件夹、分类同一排（照图 5，不单占一行）
        self.btn_filter = QToolButton()
        self.btn_filter.setObjectName("listChip")
        self.btn_filter.setText("筛选")
        self.btn_filter.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.btn_filter.setCursor(Qt.CursorShape.PointingHandCursor)
        self.filter_menu = QMenu(self.btn_filter)
        self.btn_filter.setMenu(self.filter_menu)
        self.filter_acts: dict[str, QAction] = {}
        for key, label, tip in (
            ("unread", "仅未读", "只看还没读过的"),
            ("flagged", "仅红旗", "只看标了星标的"),
            ("attach", "含附件", "只看带附件的"),
            ("tome", "@我", "只看收件人里带上这个邮箱自己的"),
        ):
            act = self.filter_menu.addAction(label)
            act.setCheckable(True)
            act.setToolTip(tip)
            act.toggled.connect(lambda *_: self._apply_filters())
            self.filter_acts[key] = act
        self.filter_menu.addSeparator()
        self.filter_menu.addAction("清空筛选", self._clear_filters)
        lbar.addWidget(self.btn_filter)
        self.filter_badge = QLabel("")
        self.filter_badge.setObjectName("filterOn")
        self.filter_badge.hide()
        lbar.addWidget(self.filter_badge)

        self.unread_label = QLabel("")
        self.unread_label.setObjectName("sub")
        lbar.addWidget(self.unread_label)
        self.btn_all_read = QPushButton("全标已读")
        self.btn_all_read.setObjectName("ghost")
        self.btn_all_read.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_all_read.clicked.connect(lambda *_: self._bulk_seen(
            folder_id=self.current_folder_id, account_id=self.current_account_id, view=self.current_view))
        lbar.addWidget(self.btn_all_read)
        lay.addWidget(self.listbar)
        self.listbar.installEventFilter(self)

        self.category_label: str = ""
        self.filters: dict[str, bool] = {}
        self._cat_buttons: dict[str, QToolButton] = {}
        self._refresh_category_tabs()

        frame = QFrame()
        frame.setObjectName("listcard")
        flay = QVBoxLayout(frame)
        flay.setContentsMargins(0, 0, 0, 0)
        self.list = MessageListView(self.p)
        self.list.mail_selected.connect(self.on_mail_selected)
        self.list.mail_activated.connect(self.on_mail_selected)
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._mail_context_menu)
        self.list.avatar_hovered.connect(self._on_avatar_hovered)
        self.list.avatar_left.connect(self._on_avatar_left)
        flay.addWidget(self.list)
        lay.addWidget(frame, 1)
        return panel

    def _build_reader(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("reader")
        panel.setMinimumWidth(360)
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        head = QWidget()
        head_lay = QVBoxLayout(head)
        head_lay.setContentsMargins(18, 14, 16, 10)
        head_lay.setSpacing(6)

        # 标题和来信信息要给右上角的窗控浮层让位，但下面那排按钮要用满整栏宽度，
        # 所以留白只加在标题块上，不动整个头部
        headtop = QWidget()
        headtop_lay = QVBoxLayout(headtop)
        headtop_lay.setContentsMargins(0, 0, 174, 0)
        headtop_lay.setSpacing(6)
        self._reader_headtop_lay = headtop_lay

        top = QHBoxLayout()
        self.subject_label = QLabel("选择一封邮件")
        self.subject_label.setWordWrap(True)
        f = QFont(self.subject_label.font())
        f.setPointSizeF(f.pointSizeF() + 3)
        f.setBold(True)
        self.subject_label.setFont(f)
        top.addWidget(self.subject_label, 1)
        headtop_lay.addLayout(top)

        self.meta_label = QLabel("")
        self.meta_label.setObjectName("sub")
        self.meta_label.setWordWrap(True)
        headtop_lay.addWidget(self.meta_label)
        head_lay.addWidget(headtop)

        # 两行，顺序不变：上面是「回复 / 转发 / 标为已读 / 稍后处理▾ / 待办▾ / 备注… / 其他▾」，
        # 下面是图标钮（星标 / 翻译 / 朗读 / 亮暗阅读 / 长截图 / PDF）。
        # 两行都用 FlowLayout：阅读区被侧栏和列表挤窄（实测 1180 宽窗口只剩 400px 左右）时
        # 按钮换到下一行，而不是被 Qt 压成「已…」「稍…」这种半截字。
        self.acts_box = QWidget()
        self.acts_box.setStyleSheet("QPushButton#ghost { padding: 3px 8px; }")
        acts_v = QVBoxLayout(self.acts_box)
        acts_v.setContentsMargins(0, 0, 0, 0)
        acts_v.setSpacing(4)
        row1 = FlowLayout(h_spacing=4, v_spacing=4)
        row2 = FlowLayout(h_spacing=4, v_spacing=4)
        acts_v.addLayout(row1)
        acts_v.addLayout(row2)
        self.acts_row1 = row1
        self.acts_row2 = row2
        actions1, actions2 = row1, row2
        self.btn_images = QPushButton("显示图片")
        self.btn_images.setObjectName("ghost")
        self.btn_images.clicked.connect(self.show_images)
        self.btn_images.hide()

        def icon_btn(text: str, tip: str) -> QPushButton:
            """读信页那一排只用图标：方方正正一个格，省出横向空间（说明全在 tooltip 里）"""
            b = QPushButton(text)
            b.setObjectName("iconbtn")
            b.setFixedSize(30, 30)
            b.setToolTip(tip)
            return b

        self.btn_reply = QPushButton("回复")
        self.btn_reply.setObjectName("ghost")
        self.btn_reply.setToolTip("回复发件人（Ctrl+R）")
        self.btn_reply.clicked.connect(lambda: self.reply(False))
        self.btn_forward = QPushButton("转发")
        self.btn_forward.setObjectName("ghost")
        self.btn_forward.setToolTip("把这封转发给别人（Ctrl+Shift+F）")
        self.btn_forward.clicked.connect(self.forward)
        self.btn_markread = QPushButton("标为已读")
        self.btn_markread.setObjectName("ghost")
        self.btn_markread.setToolTip("标为已读，并把这个状态同步到服务器（Ctrl+U 是标为未读）")
        self.btn_markread.clicked.connect(self.mark_current_read)
        self.btn_snooze = QPushButton("稍后处理 ▾")
        self.btn_snooze.setObjectName("ghost")
        self.btn_snooze.setToolTip("推到 1 小时后 / 3 小时后 / 明天上午 / 下周一，期间只在侧栏「稍后处理」里出现")
        self.btn_snooze.clicked.connect(lambda: self._show_snooze_menu(self.btn_snooze))
        self.btn_todo = QPushButton("待办 ▾")
        self.btn_todo.setObjectName("ghost")
        self.btn_todo.setToolTip("标成待办（可置顶、可定时间），做完标完成")
        self.btn_todo.clicked.connect(lambda: self._show_todo_menu(self.btn_todo))
        self.btn_note = QPushButton("备注…")
        self.btn_note.setObjectName("ghost")
        self.btn_note.setToolTip("给这封写一条只存在本机的备注，可以带待办附件")
        self.btn_note.clicked.connect(self.edit_note_current)
        self.btn_other = QPushButton("其他 ▾")
        self.btn_other.setObjectName("ghost")
        self.btn_other.setToolTip("标为未读、归档、删除、解压附件、检测链接")
        self.btn_other.clicked.connect(lambda: self._show_reader_other(self.btn_other))
        # 星标 / 翻译 / 朗读 / 亮暗阅读 / 长截图 / PDF：图标钮
        self.btn_star = icon_btn("♡", "加星标（标成红心） / 取消")
        # 心形比其他图标钮大一号（1.5 倍），一眼能看出这封有没有标
        self.btn_star.setStyleSheet("font-size:22px; padding-bottom:3px;")
        self.btn_star.clicked.connect(self.toggle_star)
        self.btn_translate = icon_btn("译", "把正文译成中文（正文是中文就译成英文）：译文直接盖在原文的位置上，"
                                            "版式不动、只换字，再点一次切回原文")
        self.btn_translate.setCheckable(True)
        self.btn_translate.clicked.connect(self.translate_current)
        self.btn_speak = icon_btn("🔊", "用系统语音把本封读出来（正文 + 主题 + 发件人）；再点一次停止")
        self.btn_speak.setStyleSheet("font-size:13px;")
        self.btn_speak.clicked.connect(self.toggle_speak)
        self.btn_body = icon_btn("☀", "只改读信区的正文配色：暗色界面里也能把邮件看成白底黑字（或反过来），"
                                     "整个软件的亮暗主题不变")
        self.btn_body.clicked.connect(self.toggle_body_light)
        self.btn_shot = icon_btn("▤", "把整封邮件（含正文全文）存成一张长图 PNG")
        self.btn_shot.clicked.connect(self.save_long_screenshot)
        self.btn_pdf = icon_btn("PDF", "把这封邮件导出成 PDF（暗色主题下也按白底排版）")
        self.btn_pdf.setStyleSheet("font-size:10px; font-weight:600;")
        self.btn_pdf.clicked.connect(self.export_current_pdf)
        # 只有带附件的邮件才出现：一次把附件全传到自己的 WebDAV，链接自动进剪贴板
        self.btn_cloud = QPushButton("云附件")
        self.btn_cloud.setObjectName("ghost")
        self.btn_cloud.setToolTip("把这封邮件的附件全传到你的 WebDAV，传完把链接复制好")
        self.btn_cloud.clicked.connect(self.upload_all_cloud)
        self.btn_cloud.hide()
        # 第一行：7 枚文字钮（顺序按用户定的来）
        for b in (self.btn_reply, self.btn_forward, self.btn_markread, self.btn_snooze,
                  self.btn_todo, self.btn_note, self.btn_other):
            actions1.addWidget(b)
        # 第二行：图标钮，带附件时多一枚「云附件」，图片被挡时多一枚「显示图片」
        for b in (self.btn_star, self.btn_translate, self.btn_speak, self.btn_body,
                  self.btn_shot, self.btn_pdf, self.btn_cloud, self.btn_images):
            actions2.addWidget(b)
        head_lay.addWidget(self.acts_box)

        # 备注条：有备注就显示内容（点一下就能改），没有就显示「＋ 添加备注」
        self.note_btn = QPushButton("＋ 添加备注")
        self.note_btn.setObjectName("ghost")
        self.note_btn.setStyleSheet("text-align:left; padding:5px 8px;")
        self.note_btn.setToolTip("备注只存在本机数据库里，不会写到服务器，也不会改这封邮件")
        self.note_btn.clicked.connect(self.edit_note_current)
        head_lay.addWidget(self.note_btn)

        self.attach_box = QWidget()
        self.attach_lay = QHBoxLayout(self.attach_box)
        self.attach_lay.setContentsMargins(0, 0, 0, 0)
        self.attach_lay.setSpacing(6)
        head_lay.addWidget(self.attach_box)
        self.attach_box.hide()

        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setObjectName("sep")
        head_lay.addWidget(sep)
        lay.addWidget(head)
        # 读信区这一条也是「标题条」：按住空白能拖窗口
        self.reader_head = head

        # 正文优先用 Chromium 排版（邮件原样显示）；没装 WebEngine 才退回 QTextBrowser
        self.reader = WebMailReader(self.p) if HAVE_WEBENGINE else MailReader(self.p)
        self.reader.internal_link.connect(self._on_thread_link)
        # 正文强制亮色/暗色：None 表示跟主题（默认就是跟主题）
        self.reader.body_light = (None if self.body_mode is None else self.body_mode == "light")
        lay.addWidget(self.reader, 1)

        quick = QWidget()
        quick_lay = QHBoxLayout(quick)
        quick_lay.setContentsMargins(14, 8, 14, 10)
        quick_lay.setSpacing(8)
        self.quick_edit = QLineEdit()
        self.quick_edit.setPlaceholderText("快速回复发件人，回车直接发送（不带引用）")
        self.quick_edit.returnPressed.connect(self.quick_reply)
        self.btn_quick = QPushButton("发送")
        self.btn_quick.setObjectName("primary")
        self.btn_quick.clicked.connect(self.quick_reply)
        quick_lay.addWidget(self.quick_edit, 1)
        quick_lay.addWidget(self.btn_quick)
        lay.addWidget(quick)

        self._set_reader_enabled(False)
        self.reader_panel = panel
        self._reader_head_lay = head_lay
        return panel

    # ---------- 无边框窗口：自己管缩放、最大化、拖动 ----------
    GRIP = 6

    def _build_grips(self):
        E = Qt.Edge
        C = Qt.CursorShape
        self._grips = [
            _Grip(self, E.LeftEdge, C.SizeHorCursor),
            _Grip(self, E.RightEdge, C.SizeHorCursor),
            _Grip(self, E.TopEdge, C.SizeVerCursor),
            _Grip(self, E.BottomEdge, C.SizeVerCursor),
            _Grip(self, E.LeftEdge | E.TopEdge, C.SizeFDiagCursor),
            _Grip(self, E.RightEdge | E.BottomEdge, C.SizeFDiagCursor),
            _Grip(self, E.RightEdge | E.TopEdge, C.SizeBDiagCursor),
            _Grip(self, E.LeftEdge | E.BottomEdge, C.SizeBDiagCursor),
        ]
        for grip in self._grips:
            grip.hide()

    def _recheck_native_frame(self):
        """复核原生外挂是否挂在当前 HWND 上（挂上了四边才能拖）。"""
        now = winframe.ensure(self)
        if now != getattr(self, "_native_frame", False):
            self._native_frame = now
            self._place_grips()

    def _place_grips(self, skip_round: bool = False):
        if not hasattr(self, "_grips"):
            return
        maxed = self.isMaximized() or self._maxed
        # 拖边缩放的过程中不重设圆角区域：SetWindowRgn 一次要几十毫秒，
        # 每来一个 resize 都设一遍就拖不动了；松手后一次性补上
        if not skip_round:
            self._round_soon()
        # 原生外挂（kiframe.dll）**真的**挂在当前窗口上时，四边缩放由系统负责，
        # 抓取条就别挡路了；装没装上要实时问，不能用缓存的布尔值
        native = winframe.installed(self)
        self._native_frame = native
        for grip in self._grips:
            grip.setVisible(not maxed and not native)
        if maxed or native:
            return
        w, h, t, c = self.width(), self.height(), self.GRIP, 12
        left, right, top, bottom = self._grips[0], self._grips[1], self._grips[2], self._grips[3]
        lt, rb, rt, lb = self._grips[4], self._grips[5], self._grips[6], self._grips[7]
        left.setGeometry(0, c, t, max(0, h - 2 * c))
        right.setGeometry(w - t, c, t, max(0, h - 2 * c))
        top.setGeometry(c, 0, max(0, w - 2 * c), t)
        bottom.setGeometry(c, h - t, max(0, w - 2 * c), t)
        lt.setGeometry(0, 0, c, c)
        rt.setGeometry(w - c, 0, c, c)
        lb.setGeometry(0, h - c, c, c)
        rb.setGeometry(w - c, h - c, c, c)
        for grip in self._grips:
            grip.raise_()
        # 浮层和拖拽带必须压在抓取条上面，否则顶部那 8px 会被上边框抓取条吃掉
        if hasattr(self, "dragstrip"):
            self.dragstrip.raise_()
        if hasattr(self, "floatbar"):
            self.floatbar.raise_()

    def toggle_max_restore(self):
        if self.isMaximized() or self._maxed:
            geo = self._normal_geo
            self._maxed = False
            self.showNormal()
            if geo is not None:
                self.setGeometry(geo)
        else:
            self._normal_geo = self.geometry()
            self._maxed = True
            self.showMaximized()
        maxed = self.isMaximized() or self._maxed
        winframe.set_maximized(self, maxed)
        self._sync_winbtn(maxed)
        self._place_grips()

    def begin_move(self, global_pos):
        """标题栏按下时先收拾状态：最大化的话，把窗口还原到光标底下再拖。"""
        if not (self.isMaximized() or self._maxed):
            self._drag_from_max = False
            return
        geo = self.geometry()
        ratio = 0.5
        if geo.width() > 0:
            ratio = min(0.85, max(0.15, (global_pos.x() - geo.x()) / geo.width()))
        normal = self._normal_geo or geo
        self._maxed = False
        self._drag_from_max = True
        self.showNormal()
        width, height = normal.width(), normal.height()
        self.setGeometry(int(global_pos.x() - width * ratio),
                         int(global_pos.y() - TitleBar.HEIGHT / 2), width, height)
        self._sync_winbtn(False)
        self._place_grips()

    def showEvent(self, ev):
        super().showEvent(ev)
        if not getattr(self, "_framed", False):
            self._framed = True
            # 挂上 Win32 外挂：拖边缩放、贴边分屏、系统阴影都回来了；
            # 装不上就退回 Qt 自己那套边角抓取条，界面照常能用
            self._native_frame = winframe.install(self)
            self._place_grips()
            # HWND 在显示过程中还会被 Qt 换一次，DLL 记住的是旧的那个：隔几拍复核，
            # 没挂上就重挂，并顺手决定这一轮到底要不要显示 Qt 抓取条
            for delay in (0, 80, 300, 800):
                QTimer.singleShot(delay, self._recheck_native_frame)
            # 无边框窗口在 Win11 上是直角，让 DWM 按大圆角裁一下（Win10 会忽略，无副作用）
            self._apply_round_corners()
            # 记住的窗口大小 / 位置 / 最大化，等外挂装好再摆（否则会被重新摆一次）
            self._apply_window_state()

    def _apply_round_corners(self):
        """把窗口四角裁成大圆角（Windows 上无边框窗口是 WS_POPUP，DWM 不给圆角，
        只能自己设窗口区域）；最大化时把区域清掉，否则任务栏那边会少一块。
        尺寸变了要重设，所以走 :meth:`_round_soon` 做个 40ms 防抖。"""
        if sys.platform != "win32":
            return
        try:
            import ctypes

            from ctypes import wintypes

            gdi, user = ctypes.windll.gdi32, ctypes.windll.user32
            hwnd = ctypes.c_void_p(int(self.winId()))
            gdi.CreateRoundRectRgn.restype = ctypes.c_void_p
            if self.isMaximized() or self._maxed:
                user.SetWindowRgn(hwnd, None, True)
                return
            ratio = float(self.devicePixelRatioF() or 1.0)
            w = max(1, int(round(self.width() * ratio)))
            h = max(1, int(round(self.height() * ratio)))
            radius = max(4, int(round(self.ROUND_RADIUS * ratio)))
            rgn = gdi.CreateRoundRectRgn(0, 0, w + 1, h + 1, radius, radius)
            if rgn:
                user.SetWindowRgn(hwnd, ctypes.c_void_p(rgn), True)
        except Exception:
            pass

    def _round_soon(self):
        """尺寸还在变的时候别每次都重建区域，等它停下来再设一次。"""
        if not hasattr(self, "_round_timer"):
            self._round_timer = QTimer(self)
            self._round_timer.setSingleShot(True)
            self._round_timer.setInterval(40)
            self._round_timer.timeout.connect(self._apply_round_corners)
        self._round_timer.start()

    # ------------------------------------------------------------ 窗口状态记忆
    def remember_window_state(self) -> bool:
        return self.store.get_setting("remember_window", "1") == "1"

    def _read_window_state(self):
        """读上次关窗时记下的位置；没勾「窗口记忆」就当没有。"""
        if not self.remember_window_state():
            return None
        raw = self.store.get_setting("window_geo", "")
        try:
            geo = json.loads(raw) if raw else None
        except ValueError:
            geo = None
        if not (isinstance(geo, list) and len(geo) == 4):
            geo = None
        elif not all(isinstance(v, (int, float)) for v in geo):
            geo = None
        return {
            "geo": [int(v) for v in geo] if geo else None,
            "max": self.store.get_setting("window_max", "0") == "1",
        }

    def _apply_window_state(self):
        state = getattr(self, "_saved_window_state", None)
        if not state:
            return
        geo = state.get("geo")
        if geo:
            rect = QRect(geo[0], geo[1], max(geo[2], 1020), max(geo[3], 640))
            if self._rect_on_screen(rect):
                self.setGeometry(rect)
        if state.get("max"):
            self._normal_geo = self.geometry()
            self._maxed = True
            self.showMaximized()
            winframe.set_maximized(self, True)
            self._sync_winbtn(True)
            self._place_grips()

    @staticmethod
    def _rect_on_screen(rect: QRect) -> bool:
        """上次那块屏幕还在不在：拔了副屏、改了分辨率就退回默认位置。"""
        for screen in QGuiApplication.screens():
            avail = screen.availableGeometry()
            if avail.intersects(rect) and rect.width() >= 600 and rect.height() >= 400:
                return True
        return False

    def _save_window_state(self):
        if not self.remember_window_state():
            return
        maxed = self.isMaximized() or self._maxed
        geo = self.geometry()
        if maxed and self._normal_geo is not None:
            geo = self._normal_geo
        self.store.set_setting("window_geo",
                               json.dumps([geo.x(), geo.y(), geo.width(), geo.height()]))
        self.store.set_setting("window_max", "1" if maxed else "0")

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        now = time.monotonic()
        gap = now - getattr(self, "_last_resize", 0.0)
        self._last_resize = now
        # 连续几十毫秒一次的变化，说明用户正拖着边框/角在缩放。
        # 这一段只跳过最贵的两件事——重设圆角区域（SetWindowRgn）和分栏重排，
        # 其它控件照常跟着窗口走，界面在拖动过程中就实时变，松手只补一次收尾。
        # （以前这里把正文区 WebEngine 先藏起来，结果拖动时那块内容就是不动，
        #  松开鼠标才突然变——已去掉，别再藏。）
        if gap < 0.35 and self.isVisible():
            self._sizing = True
            self._settle_timer.start()
            self._place_grips(skip_round=True)
            self._place_floatbar()
            return
        self._sizing = False
        self._place_grips()
        self._place_floatbar()
        # 布局要等这一轮 resize 走完才定下来，延到下一拍再分配
        QTimer.singleShot(0, self._rebalance_splitter)

    # ------------------------------------------------------------ 拖边缩放
    def _end_sizing(self):
        """松手（280ms 没有新尺寸）后补一次收尾：圆角区域、抓取条、分栏比例。"""
        if not self._sizing:
            return
        self._sizing = False
        self._place_grips()
        self._place_floatbar()
        self._round_soon()
        self._rebalance_splitter()

    def _sync_winbtn(self, maxed: bool):
        """浮层里那颗最大化按钮跟着窗口状态换图标。"""
        if hasattr(self, "btn_max"):
            self.btn_max.kind = "restore" if maxed else "max"
            self.btn_max.setToolTip("向下还原" if maxed else "最大化")
            self.btn_max.update()

    def _place_floatbar(self):
        """窗控浮层贴右上角；顶部 8px 拖拽带通栏。

        抬的顺序不能反：拖拽带通栏 8px，浮层高 30，谁最后 raise 谁在上。
        浮层必须压在拖拽带上，否则三个窗控按钮的上半截点不动。

        y 不取 0 而取 11：列表列顶栏的内容是 10px 上边距 + 32 高的按钮/搜索框，
        中线落在 26px；浮层高 30，top=11 时中线也是 26——两个容器各自独立布局，
        只能靠这个偏移量让两边看起来在同一行、且上下绝对居中。
        """
        if not getattr(self, "floatbar", None):
            return
        self.floatbar.adjustSize()
        self.floatbar.move(max(0, self.width() - self.floatbar.width() - 8), 11)
        if getattr(self, "dragstrip", None):
            self.dragstrip.setGeometry(0, 0, self.width(), 8)
            self.dragstrip.raise_()
        self.floatbar.raise_()

    # ------------------------------------------------------------ 右侧栏开合
    def _animate_split(self, target, done=None):
        """三栏宽度从当前值平滑滑到目标值；滑完再回调（收起/展开左右栏用）。"""
        sp = getattr(self, "splitter", None)
        if sp is None:
            if done is not None:
                done()
            return
        start = sp.sizes()
        target = [max(0, int(v)) for v in target]
        if len(start) != len(target):
            sp.setSizes(target)
            if done is not None:
                done()
            return
        old = getattr(self, "_split_anim", None)
        if old is not None:
            try:
                old.stop()
            except RuntimeError:
                pass
        anim = QVariantAnimation(self)
        anim.setDuration(200)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        # 滑动期间的中间尺寸别写回 _split_ratio，不然用户下次拖窗就乱跳
        self._split_applying = True

        def _step(v):
            t = float(v)
            sp.setSizes([int(round(a + (b - a) * t))
                         for a, b in zip(start, target)])

        def _finish():
            self._split_applying = False
            if done is not None:
                done()

        anim.valueChanged.connect(_step)
        anim.finished.connect(_finish)
        self._split_anim = anim
        anim.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)

    def _shrink_pane(self, panel, keep_min: int, done=None):
        """把某一栏横向收到 0 再隐藏。

        不能用 _animate_split：QSplitter.setSizes 会被栏里控件的最小宽夹住（侧栏夹在
        124、读信栏夹在 340），收一半就卡住、动画结束那一下整块跳没。这里改成给这一栏
        下固定宽（setFixedWidth 同时压 min 和 max），内容跟着被裁掉，才是真的滑收。
        """
        start = int(panel.width())
        if start <= 2:
            if done is not None:
                done()
            return
        old = getattr(self, "_pane_anim", None)
        if old is not None:
            try:
                old.stop()
            except RuntimeError:
                pass
        panel.setFixedWidth(start)

        def _step(v):
            panel.setFixedWidth(max(0, int(round(float(v)))))

        def _finish():
            panel.setMinimumWidth(keep_min)
            panel.setMaximumWidth(16777215)
            if done is not None:
                done()

        anim = QVariantAnimation(self)
        anim.setDuration(220)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.setStartValue(float(start))
        anim.setEndValue(0.0)
        anim.valueChanged.connect(_step)
        anim.finished.connect(_finish)
        self._pane_anim = anim
        anim.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)

    def _restore_split_proportion(self, saved):
        """滑完以后按折叠前记下的三栏比例把宽度重新分一次。

        只给动画终点值不够：QSplitter 会把自己算不平的余量塞给第一个能撑开的栏，
        而且折叠期间那一栏的宽度是 0，比例也会被带偏。_rebalance_splitter 会按
        比例分、按各栏 min/max 夹、余量给正文栏，正是这里需要的。
        """
        if not saved:
            return
        self._split_ratio = list(saved)
        self._rebalance_splitter()

    def toggle_reader_pane(self):
        """收起 / 展开右侧读信栏（跟 RS 版右上角那颗同一个作用）。"""
        panel = self.splitter.widget(2)
        show = not panel.isVisible()
        sizes = self.splitter.sizes()
        if show:
            # 先把宽度收在 0 再滑出来，否则它一显形就整块弹回来
            panel.setMinimumWidth(0)
            panel.setVisible(True)
            base = self.splitter.sizes()
            self.splitter.setSizes([base[0], base[1], 0])
            # 目标宽度按当前可用宽度算，直接套折叠前的绝对像素会把别的栏压到最小宽
            avail = self.splitter.width() - 2 * self.splitter.handleWidth()
            rw = (getattr(self, "_reader_sizes", None) or [0, 0, 423])[2] or 423
            rw = max(360, min(rw, avail - base[0] - 300))
            target = [base[0], avail - base[0] - rw, rw]

            def _reader_done():
                panel.setMinimumWidth(360)
                self._restore_split_proportion(getattr(self, "_reader_ratio", None))

            self._animate_split(target, _reader_done)
        else:
            if sizes[2] > 0:
                self._reader_sizes = sizes
                self._reader_ratio = list(getattr(self, "_split_ratio", []))
            target = list(sizes)
            target[2] = 0

            def _reader_hide():
                panel.setVisible(False)
                panel.setMinimumWidth(360)

            self._shrink_pane(panel, 360, _reader_hide)
        self.store.set_setting("reader_off", "0" if show else "1")
        self._sync_reader_toggle(off=not show)

    def _sync_reader_toggle(self, off=None):
        if off is None:
            off = not self.splitter.widget(2).isVisible()
        if hasattr(self, "btn_reader"):
            self.btn_reader.setToolTip("展开右侧栏" if off else "关闭右侧栏")
        # 收起后列表吃满右边：顶栏给窗控浮层留出位置，不然「聚合」按钮被压住
        lay = getattr(self, "center_toolbar", None)
        if lay is not None:
            lay.layout().setContentsMargins(12, 10, 190 if off else 12, 8)
        # 阅读区标题块右上角被窗控浮层盖着，留白常开
        top_lay = getattr(self, "_reader_headtop_lay", None)
        if top_lay is not None:
            top_lay.setContentsMargins(0, 0, 174, 0)
        head = getattr(self, "_reader_head_lay", None)
        if head is not None:
            head.setContentsMargins(18, 14, 16, 10)

    def _restore_reader_off(self):
        if self.store.get_setting("reader_off", "0") != "1":
            self._sync_reader_toggle()
            return
        panel = self.splitter.widget(2)
        self._reader_sizes = self.splitter.sizes()
        panel.setVisible(False)
        self._sync_reader_toggle()

    # ------------------------------------------------------------ 左侧栏开合
    def toggle_side_pane(self):
        """收起 / 展开左侧账户栏（跟右上角那颗「右侧栏开合」同一套做法）。"""
        panel = self.splitter.widget(0)
        show = not panel.isVisible()
        sizes = self.splitter.sizes()
        if show:
            if getattr(self, "_side_sizes", None):
                target = list(self._side_sizes)
            else:
                target = [238, max(300, sizes[1] - 238), sizes[2]]
            panel.setMinimumWidth(0)
            panel.setVisible(True)
            base = self.splitter.sizes()
            self.splitter.setSizes([0, base[1], base[2]])
            # 收起期间 _split_ratio 的第 1 项可能被挤成 0，展开时一并还原
            if getattr(self, "_side_ratio", None):
                self._split_ratio = list(self._side_ratio)

            def _side_done():
                # 滑完再放开最小宽，并按折叠前记下的三栏比例摆回去：
                # 只靠动画终点值的话，QSplitter 会把余量塞给侧栏，展开后比原来宽
                panel.setMinimumWidth(212)
                self._restore_split_proportion(getattr(self, "_side_ratio", None))

            self._animate_split(target, _side_done)
        else:
            if sizes[0] > 0:
                self._side_sizes = sizes
                self._side_ratio = list(getattr(self, "_split_ratio", []))
            target = list(sizes)
            target[0] = 0

            def _side_hide():
                panel.setVisible(False)
                panel.setMinimumWidth(212)

            self._shrink_pane(panel, 212, _side_hide)
        self.store.set_setting("side_off", "0" if show else "1")
        self._sync_side_toggle(off=not show)

    def _sync_side_toggle(self, off=None):
        if off is None:
            off = not self.splitter.widget(0).isVisible()
        for b in (getattr(self, "btn_foot_side", None),
                  getattr(self, "btn_stat_side", None)):
            if b is not None:
                b.setToolTip("展开左侧栏" if off else "收起左侧栏")
        # 折叠后：品牌挪到中栏「收取」前、四颗图标挪到状态栏左边（两套控件，只切显隐）
        bm = getattr(self, "brand_mini", None)
        if bm is not None:
            bm.setVisible(off)
        sf = getattr(self, "status_foot", None)
        if sf is not None:
            sf.setVisible(off)

    def _restore_side_off(self):
        if self.store.get_setting("side_off", "0") != "1":
            self._sync_side_toggle()
            return
        panel = self.splitter.widget(0)
        self._side_sizes = self.splitter.sizes()
        self._side_ratio = list(getattr(self, "_split_ratio", []))
        panel.setVisible(False)
        self._sync_side_toggle()

    def _on_splitter_moved(self, pos, index):
        if self._split_applying:
            return
        sizes = self.splitter.sizes()
        total = sum(sizes) or 1
        self._split_ratio = [s / total for s in sizes]

    def _rebalance_splitter(self):
        """窗口宽度变化后，侧栏/列表/正文按用户上次的比例重新分配。"""
        sp = getattr(self, "splitter", None)
        if sp is None or getattr(self, "_split_applying", False):
            return
        avail = sp.width() - (sp.count() - 1) * sp.handleWidth()
        if avail <= 0:
            return
        ratios = getattr(self, "_split_ratio", None)
        if not ratios:
            return
        sizes = [int(avail * r) for r in ratios]
        # 按各栏自身的上下限夹一下，多退少补给正文栏
        for i in range(sp.count()):
            w = sp.widget(i)
            sizes[i] = max(w.minimumWidth(), min(w.maximumWidth(), sizes[i]))
        left = avail - sum(sizes)
        if left > 0:
            room = sp.widget(2).maximumWidth() - sizes[2]
            sizes[2] += min(left, max(0, room))
            left = avail - sum(sizes)
            if left > 0:
                sizes[1] += left
        elif left < 0:
            sizes[2] += left
        sizes[2] += avail - sum(sizes)
        if all(abs(a - b) <= 3 for a, b in zip(sp.sizes(), sizes)):
            return
        self._split_applying = True
        try:
            sp.setSizes(sizes)
        finally:
            self._split_applying = False

    def changeEvent(self, ev):
        super().changeEvent(ev)
        if ev.type() == QEvent.Type.WindowStateChange and hasattr(self, "titlebar"):
            maxed = self.isMaximized() or self._maxed
            winframe.set_maximized(self, maxed)
            self._sync_winbtn(maxed)
            self._place_grips()

    def _build_menu(self):
        bar = self.mb
        # 顶部只留 账户 / 设置 / 帮助 三项：
        # 原「文件」→「账户」；原「邮件」整段删掉（功能都在右键菜单和工具条上）；
        # 原「规则」「工具」「视图」并成「设置」。
        m_acct = bar.addMenu("账户")
        m_acct.addAction(self._action("添加账户…", self.add_account))
        m_acct.addAction(self._action("查看账户设置…", self.edit_account))
        m_acct.addAction(self._action("授权登录设置…", self.oauth_clients))
        m_acct.addSeparator()
        m_acct.addAction(self._action("收取全部邮件", self.sync_all, "F5"))
        m_acct.addSeparator()
        act_boot = self._action("开机自动启动", self.toggle_autostart)
        act_boot.setCheckable(True)
        act_boot.setChecked(autostart.enabled())
        self.act_autostart = act_boot
        m_acct.addAction(act_boot)

        m_set = bar.addMenu("设置")
        m_set.addAction(self._action("系统设置…", self.show_preferences, "Ctrl+,"))
        m_set.addSeparator()
        m_set.addAction(self._action("管理过滤规则…", self.manage_rules))
        m_set.addAction(self._action("规则包…", self.manage_rulepacks))
        m_set.addAction(self._action("立即收取并应用", self.sync_all))
        m_set.addSeparator()
        m_set.addAction(self._action("附件中心…", self.show_attachments, "Ctrl+Shift+A"))
        m_set.addAction(self._action("最近查看的邮件…", self.show_recent))
        m_set.addAction(self._action("云附件空间…", self.show_cloud))
        m_set.addAction(self._action("链接安全检查…", self.check_links_current))
        m_set.addAction(self._action("恢复隐藏的文件夹…", self.unhide_folders))
        m_set.addAction(self._action("把本地删除同步到服务器…", self.push_local_deletes))
        m_set.addAction(self._action("立即锁定", self.lock_now, "Ctrl+L"))

        m_group = m_set.addMenu("聚合方式")
        group_kinds = QActionGroup(self)
        group_kinds.setExclusive(True)
        for key in GROUP_MODE_KEYS:
            act = self._action(GROUP_MODE_LABELS[key], lambda *_, k=key: self.set_group_mode(k))
            act.setCheckable(True)
            act.setChecked(self.group_mode == key)
            group_kinds.addAction(act)
            m_group.addAction(act)
            self.acts_group[key] = act
        self.act_conv = self.acts_group.get("thread")
        m_set.addMenu(self._build_theme_menu(m_set))
        m_set.addSeparator()
        m_set.addAction(self._action("刷新列表", self.reload_messages, "F9"))
        act_pause = self._action("暂停自动收信", self.toggle_sync_paused)
        act_pause.setCheckable(True)
        act_pause.setChecked(self.store.get_setting("sync_paused", "0") == "1")
        self.act_pause = act_pause
        m_set.addAction(act_pause)
        m_set.addSeparator()
        m_set.addAction(self._action("退出", self.close, "Ctrl+Q"))

        m_help = bar.addMenu("帮助")
        m_help.addAction(self._action("快捷键与搜索语法…", self.show_shortcuts, "F1"))
        m_help.addAction(self._action(f"关于 {APP_NAME}…", self.show_about))

        # 原「邮件」菜单整段删了，但那些快捷键要留着：
        # 动作只要用 self.addAction 挂到窗口上，不进菜单也能按键触发。
        for act in (
            self._action("写邮件", self.compose, "Ctrl+N"),
            self._action("回复", lambda: self.reply(False), "Ctrl+R"),
            self._action("回复全部", lambda: self.reply(True), "Ctrl+Shift+R"),
            self._action("转发", self.forward, "Ctrl+Shift+F"),
            self._action("标为未读", self.mark_unread, "Ctrl+U"),
            self._action("添加/取消星标", self.toggle_star, "S"),
            self._action("归档", self.archive_current, "E"),
            self._action("删除", self.delete_current, "Del"),
            self._action("下一封", lambda: self.jump_mail(1), "J"),
            self._action("上一封", lambda: self.jump_mail(-1), "K"),
            self._action("快速回复发送", self.quick_reply, "Ctrl+Enter"),
        ):
            self.addAction(act)

        # 三份菜单挂到侧栏左下角那三个图标上；菜单栏本体已隐藏，
        # 里面的快捷键得靠 _keep_menu_shortcuts 挂回窗口才能按
        self.m_acct, self.m_set, self.m_help = m_acct, m_set, m_help
        self._hook_sidefoot()
        for menu in (m_acct, m_set, m_help):
            self._keep_menu_shortcuts(menu)

    def _hook_sidefoot(self):
        """把账户 / 设置 / 帮助 三份菜单挂到侧栏底部那三个图标上（往上弹）。

        折叠侧栏时露出的状态栏那一套小号图标共用同一批菜单。
        """
        for name, menu in (("btn_foot_acct", self.m_acct), ("btn_foot_set", self.m_set),
                           ("btn_foot_help", self.m_help),
                           ("btn_stat_acct", self.m_acct), ("btn_stat_set", self.m_set),
                           ("btn_stat_help", self.m_help)):
            btn = getattr(self, name, None)
            if btn is None:
                continue
            btn.clicked.connect(lambda *_, b=btn, m=menu: self._popup_menu(b, m))

    def _popup_menu(self, btn, menu):
        # 图标在窗口最下面，菜单得往上弹，往下弹会被屏幕下沿切掉
        menu.setMinimumWidth(214)
        pos = btn.mapToGlobal(QPoint(0, 0))
        menu.exec(QPoint(pos.x(), pos.y() - menu.sizeHint().height() - 4))

    def _keep_menu_shortcuts(self, menu):
        """菜单栏藏起来以后，菜单里那些快捷键还得能按：动作挂到窗口上即可。"""
        for act in menu.actions():
            if act.menu() is not None:
                self._keep_menu_shortcuts(act.menu())
            elif not act.isSeparator() and act.shortcut():
                self.addAction(act)

    def _action(self, text: str, slot, shortcut: str | None = None) -> QAction:
        # 必须挂到窗口上：无父的 QAction 会被 Python 回收，菜单项凭空消失
        act = QAction(text, self)
        act.triggered.connect(lambda *_: slot())
        if shortcut:
            act.setShortcut(shortcut)
            # 记下来，偏好设置 / 快捷键窗口里能改，改完写库
            self._key_actions.append((act, shortcut))
        return act

    def apply_shortcuts(self):
        """把库里的自定义快捷键套回每个 QAction（没改过的用内置默认）。"""
        for act, default in self._key_actions:
            key = self.store.get_setting(f"keymap.{act.text()}", default)
            key = (key or "").strip()
            # 空串 = 用户在快捷键窗口里清掉了自定义，回内置默认
            if not key or key == default:
                act.setShortcut(default)
            else:
                act.setShortcut(QKeySequence(key))

    def _build_tray(self):
        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(badge_icon(0), self)
        self.tray.setToolTip(f"{APP_NAME} {APP_VERSION}")
        menu = QMenu()
        menu.addAction(self._action("显示主界面", self._show_from_tray))
        menu.addAction(self._action("写邮件", self.compose))
        menu.addAction(self._action("收取全部", self.sync_all))
        # 提示音 / 勿扰：托盘上就能直接开关，不用每次钻设置页
        self.act_sound = self._action("新邮件提示音", self.toggle_notify_sound)
        self.act_sound.setCheckable(True)
        self.act_sound.setChecked(self.store.get_setting("notify_sound", "1") == "1")
        menu.addAction(self.act_sound)
        self.act_dnd = self._action("勿扰模式", self.toggle_dnd)
        self.act_dnd.setCheckable(True)
        self.act_dnd.setChecked(self.store.get_setting("dnd", "0") == "1")
        self.act_dnd.setToolTip("打开后不弹新邮件提示、也不响提示音")
        menu.addAction(self.act_dnd)
        menu.addAction(self._action("当前邮件标为已读", self.mark_current_read))
        menu.addAction(self._action("附件中心…", self.show_attachments))
        menu.addAction(self._action("立即锁定", self.lock_now))
        menu.addSeparator()
        appearance = QMenu("外观风格", menu)
        for key, _label in theme.MODES:
            act = self.theme_actions.get(key)
            if act is not None:
                appearance.addAction(act)
        vappearance = QMenu("配色方案", appearance)
        for key, _label, _color in theme.VARIANTS:
            act = getattr(self, "variant_actions", {}).get(key)
            if act is not None:
                vappearance.addAction(act)
        appearance.addMenu(vappearance)
        menu.addMenu(appearance)
        if getattr(self, "act_pause", None) is not None:
            menu.addAction(self.act_pause)
        if getattr(self, "act_autostart", None) is not None:
            menu.addAction(self.act_autostart)
        menu.addSeparator()
        menu.addAction(self._action("系统设置…", self.show_preferences))
        menu.addAction(self._action("快捷键说明…", self.show_shortcuts))
        menu.addSeparator()
        menu.addAction(self._action("退出", self._quit))
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._tray_activated)
        self.tray.show()
        self._update_tray_badge()

    # ------------------------------------------------------------ 主题
    def _build_theme_menu(self, parent) -> QMenu:
        menu = QMenu("外观风格", parent)
        group = QActionGroup(self)
        group.setExclusive(True)
        self.theme_group = group
        self.theme_actions = {}
        for key, label in theme.MODES:
            act = QAction(label, self)
            act.setCheckable(True)
            act.setChecked(key == self.mode)
            act.triggered.connect(lambda *_, k=key: self.set_theme_mode(k))
            group.addAction(act)
            menu.addAction(act)
            self.theme_actions[key] = act
        menu.addSeparator()
        # 配色方案：只换强调色（网易那位「自定义皮肤」卖的就是这个，本地零成本）
        vmenu = QMenu("配色方案", menu)
        vgroup = QActionGroup(self)
        vgroup.setExclusive(True)
        self.variant_group = vgroup
        self.variant_actions = {}
        for key, label, _color in theme.VARIANTS:
            act = QAction(label, self)
            act.setCheckable(True)
            act.setChecked(key == self.variant)
            act.triggered.connect(lambda *_, k=key: self.set_theme_variant(k))
            vgroup.addAction(act)
            vmenu.addAction(act)
            self.variant_actions[key] = act
        menu.addMenu(vmenu)
        return menu

    def apply_palette(self, palette: dict):
        self.p = palette
        self.setStyleSheet(theme.stylesheet(palette))
        # 输入框的占位提示默认是 50% 透明度的灰，暗色主题下几乎看不见；
        # 调成主题里的次级文字色，既看得清又不抢正式内容
        app = QApplication.instance()
        if app is not None:
            pal = app.palette()
            pal.setColor(QPalette.ColorRole.PlaceholderText, QColor(palette["text_mid"]))
            app.setPalette(pal)
        self.titlebar.apply_palette(palette)
        if hasattr(self, "btn_reader"):
            self.btn_reader.setIcon(line_icon("panel", palette["text_sub"], 17))
            self.btn_reader.setStyleSheet(
                "QToolButton { border: 0; border-radius: 6px; background: transparent; }"
                "QToolButton:hover { background: %s; }" % palette["hover"])
            for b in (self.btn_min, self.btn_max, self.btn_close):
                b.set_colors(palette["text_sub"], palette["hover"])
        for btn, kind in (("btn_foot_acct", "person"), ("btn_foot_set", "gear"),
                          ("btn_foot_help", "help"), ("btn_foot_side", "panel"),
                          ("btn_stat_acct", "person"), ("btn_stat_set", "gear"),
                          ("btn_stat_help", "help"), ("btn_stat_side", "panel")):
            b = getattr(self, btn, None)
            if b is not None:
                b.setIcon(line_icon(kind, palette["text_sub"],
                                    18 if btn.startswith("btn_foot") else 20))
                b.setStyleSheet(
                    "QToolButton { border: 0; border-radius: 8px; background: transparent; }"
                    "QToolButton:hover { background: %s; }" % palette["hover"])
        # 无边框窗口没有系统阴影，给最外层画一圈 1px 边，跟桌面分得开
        self.central.setStyleSheet(
            "QWidget#root { background: %s; border: 1px solid %s; }"
            % (palette["panel"], palette["border"]))
        self.list.apply_palette(palette)
        if getattr(self, "_card", None) is not None:
            self._card.apply_palette(palette)
        self.reader.apply_palette(palette)
        if getattr(self, "btn_body", None) is not None:
            self.reader.body_light = (None if self.body_mode is None
                                      else self.body_mode == "light")
            self._update_body_btn()
        if hasattr(self, "tree"):
            self.tree.badge_color = palette["accent"]
            self.tree.sep_color = palette["border"]
            self.tree.viewport().update()
        self.status_label.setStyleSheet(f"color:{palette['text_sub']}")
        self.count_label.setStyleSheet(f"color:{palette['text_sub']}")
        self.dav_label.setStyleSheet(f"color:{palette['text_sub']}")
        # 正文里的颜色是内联写死的（灰色详情卡、折叠行、译文面板），
        # 只换样式表不重渲染的话，切到暗黑会变成黑字黑底——这里补一次重渲染。
        if self._rendered_id and self.current_row:
            self._rerender_reader()

    def set_theme_mode(self, mode: str, persist: bool = True):
        """切换外观风格：light / dark / auto（跟随系统）。"""
        self.mode = theme.normalize(mode)
        if persist:
            self.store.set_setting("theme", self.mode)
        act = self.theme_actions.get(self.mode)
        if act is not None and not act.isChecked():
            act.setChecked(True)
        self.apply_palette(theme.resolve(self.mode, self.variant))
        self.reload_sidebar()
        self._sync_theme_timer()
        self.status_label.setText(
            f"外观风格：{theme.mode_label(self.mode)} · {theme.variant_label(self.variant)}")

    def set_theme_variant(self, variant: str, persist: bool = True):
        """切换配色方案（经典蓝 / 紫罗兰 / 松石绿 / 琥珀橙 / 玫瑰红）。"""
        self.variant = theme.normalize_variant(variant)
        if persist:
            self.store.set_setting("theme_variant", self.variant)
        act = getattr(self, "variant_actions", {}).get(self.variant)
        if act is not None and not act.isChecked():
            act.setChecked(True)
        self.apply_palette(theme.resolve(self.mode, self.variant))
        self.reload_sidebar()
        self.status_label.setText(
            f"外观风格：{theme.mode_label(self.mode)} · {theme.variant_label(self.variant)}")

    def _sync_theme_timer(self):
        if self.mode == "auto":
            if not self._theme_timer.isActive():
                self._theme_timer.start()
        else:
            self._theme_timer.stop()

    def _poll_system_theme(self):
        """跟随系统：系统切换深浅色后自动跟着换。"""
        if self.mode != "auto":
            self._theme_timer.stop()
            return
        want = theme.system_mode()
        if self.p.get("name") != want:
            self.apply_palette(theme.resolve("auto", self.variant))
            self.reload_sidebar()

    def toggle_theme(self):
        """兼容旧入口：在明亮/暗黑之间来回切。"""
        self.set_theme_mode("light" if self.p.get("name") == "dark" else "dark")

    # ------------------------------------------------------------ 开机自启
    def toggle_autostart(self):
        want = self.act_autostart.isChecked()
        ok, message = autostart.apply(want)
        if not ok:
            self.act_autostart.setChecked(not want)
        self.act_autostart.setChecked(autostart.enabled())
        self.set_status(message)
        if not ok and self.tray is not None:
            self.notify(APP_NAME, message, 4000)

    # ------------------------------------------------------------ 聚合方式
    def _load_group_mode(self) -> str:
        mode = (self.store.get_setting("mail_group", "") or "").strip()
        if mode in GROUP_MODE_KEYS:
            return mode
        # 老版本只有开/关「会话聚合」，迁移过来
        return DEFAULT_GROUP_MODE if self.store.get_setting("conversation_mode", "1") == "1" else "none"

    @property
    def conversation_mode(self) -> bool:
        return self.group_mode == "thread"

    def _apply_group(self, rows: list[dict]) -> list[dict]:
        if self.group_mode == "thread":
            return group_conversations(rows)
        if self.group_mode == "sender":
            return group_senders(rows)
        return rows

    def set_group_mode(self, mode: str):
        if mode not in GROUP_MODE_KEYS:
            mode = DEFAULT_GROUP_MODE
        self.group_mode = mode
        self.store.set_setting("mail_group", mode)
        self.store.set_setting("conversation_mode", "0" if mode == "none" else "1")
        btn = getattr(self, "btn_toggle_conv", None)
        if btn is not None:
            btn.setText("聚合：" + GROUP_MODE_LABELS[mode].replace("不聚合", "关"))
            btn.setToolTip("列表聚合方式（点一下切换）：" + " → ".join(
                GROUP_MODE_LABELS[k] for k in GROUP_MODE_KEYS))
        for key, act in self.acts_group.items():
            act.setChecked(key == mode)
        self.reload_messages()

    def cycle_group_mode(self):
        order = list(GROUP_MODE_KEYS)
        index = order.index(self.group_mode) if self.group_mode in order else 0
        self.set_group_mode(order[(index + 1) % len(order)])
        self.set_status("列表聚合：" + GROUP_MODE_LABELS[self.group_mode])

    def _sidebar_sep(self) -> QTreeWidgetItem:
        """侧栏三块（常用 / 所有 / 各邮箱）之间的分隔行：一条细横线，不占点击。"""
        sep = QTreeWidgetItem(["", ""])
        sep.setData(0, Qt.ItemDataRole.UserRole, ("sep", 0))
        sep.setFlags(Qt.ItemFlag.NoItemFlags)
        sep.setSizeHint(0, QSize(0, SEP_ROW_H))
        self.tree.addTopLevelItem(sep)
        self.tree.setFirstColumnSpanned(self.tree.indexOfTopLevelItem(sep), QModelIndex(), True)
        return sep

    # ------------------------------------------------------------ 侧栏
    def reload_sidebar(self):
        self.tree.blockSignals(True)
        self.tree.clear()
        stats = self.store.folder_stats()
        accounts = self.store.accounts()

        # 「快捷视图」那行标题去掉了：侧栏直接从「常用收件箱」开始，省一行也少一层缩进
        pinned_ids = set(self.store.pinned_account_ids())
        group: QTreeWidgetItem | None = None
        for key, label, glyph in VIEWS:
            # 聚合视图只显示未读数：没有未读就不显示数字（跟网易邮箱大师一致）。
            # 「待办」例外——待办里的邮件可能早就读过了，所以显示条数，不显示未读。
            if key == "todo":
                count = self.store.count_messages("todo")
            else:
                count = self.store.count_unread(key)
            # 展开后子项显示的是「这个邮箱里这个视图一共有多少封」（含已读），
            # 光看未读常常全是空白，展开就没意义了
            by_acc = self.store.view_count_by_account(key, unread_only=False)
            # 除「常用收件箱」，其余跨账户视图都收进「所有邮箱」节点里，默认合着，
            # 点开才铺开——侧栏不会一打开就顶着一长串「所有……」。
            grouped = key != "inbox_all"
            if grouped and group is None:
                # 常用那一块（常用收件箱）和「所有邮箱」那一块之间来一条分隔线
                self._sidebar_sep()
                group = QTreeWidgetItem(["所有邮箱", ""])
                group.setIcon(0, line_icon("all", self.p["text_sub"], 18))
                group.setData(0, Qt.ItemDataRole.UserRole, ("all_group", 0))
                # 只当分组标题：点名字不切视图，点左边箭头展开/合住
                group.setFlags(Qt.ItemFlag.ItemIsEnabled)
                group.setSizeHint(0, QSize(0, 34))
                group.setToolTip(0, "跨账户的快捷视图都在这里面：点左边箭头展开")
                gf = QFont(self.tree.font())
                gf.setBold(True)
                group.setFont(0, gf)
                self.tree.addTopLevelItem(group)
            # 图标换成单色细线（跟网易邮箱大师的「快捷视图」一个风格），不再用 emoji
            # 顶层那个「常用收件箱」不再自己加缩进：它跟「所有邮箱」是同级，前导空格会让
            # 两行文字一前一后错开（用户指出的对齐问题）
            item = QTreeWidgetItem([label, ""])
            # 展开着的视图行不挂数字：点开箭头后各邮箱各几封在下面每行写着，
            # 一级行再挂一个总数就是重复（用户口径：展开后一级菜单不再显示数字）
            if count and str(key) not in self._expanded_views:
                item.setData(1, BADGE_ROLE, int(count))
            item.setIcon(0, line_icon(GLYPH_ICONS.get(key, ""), self.p["text_sub"], 18))
            item.setData(0, Qt.ItemDataRole.UserRole, ("view", key))
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsDragEnabled & ~Qt.ItemFlag.ItemIsDropEnabled)
            if key == "inbox_all":
                if pinned_ids:
                    names = [a["email"] for a in accounts if int(a["id"]) in pinned_ids]
                    item.setToolTip(0, "只显示常用邮箱的收件箱：" + "、".join(names)
                                    + "\n（账户右键 → 设为常用）")
                else:
                    item.setToolTip(0, "还没有把邮箱设为常用，这里先显示所有邮箱的收件箱；"
                                       "右键账户 → 设为常用，之后只显示常用的那几个")
            if key == "todo":
                item.setToolTip(0, f"待办一共 {count} 条（含已读；数字是条数不是未读数）\n"
                                   "邮件右键 → 待办 → 标为待办 / 标为定时待办；待办邮件在列表里置顶")
            elif key != "inbox_all":
                item.setToolTip(0, f"{label}　各邮箱合计 {sum(by_acc.values())} 封\n"
                                   "点左边的箭头展开，能看到每个邮箱各有多少封")
            self._style_count(item, count)
            item.setSizeHint(0, QSize(0, 34))
            if grouped:
                group.addChild(item)
            else:
                self.tree.addTopLevelItem(item)
            # 「常用收件箱」不展开；其余每个视图都能点开看各账户的细分
            if key != "inbox_all":
                for acc in accounts:
                    n = int(by_acc.get(int(acc["id"]), 0) or 0)
                    sub = QTreeWidgetItem([acc["email"], str(n) if n else ""])
                    sub.setData(0, Qt.ItemDataRole.UserRole, ("view_acc", f"{key}|{acc['id']}"))
                    sub.setFlags(sub.flags() & ~Qt.ItemFlag.ItemIsDragEnabled
                                 & ~Qt.ItemFlag.ItemIsDropEnabled)
                    sub.setIcon(0, dot_icon(acc["color"] or self.p["accent"], 10))
                    sub.setToolTip(0, f"{acc['email']}\n只在这个邮箱里看「{label}」，共 {n} 封")
                    if n:
                        # 子项数字是「这个邮箱里一共有多少封」，用灰字跟主行的未读蓝字区分开
                        sub.setForeground(1, QColor(self.p["text_sub"]))
                    item.addChild(sub)
                    if (self.current_view == key and self.current_folder_id is None
                            and self.current_account_id == int(acc["id"])):
                        self.tree.setCurrentItem(sub)
                if key in self._expanded_views:
                    item.setExpanded(True)
            if self.current_view == key and self.current_folder_id is None and self.current_account_id is None:
                self.tree.setCurrentItem(item)

        if group is not None:
            # 当前看的是「所有……」里的某一项时，得把分组打开，不然看不见选中项
            keep_open = self._all_group_open or (
                self.current_view not in (None, "inbox_all") and self.current_folder_id is None)
            group.setExpanded(bool(keep_open))
            if keep_open:
                self._all_group_open = True
            # 一级行「所有邮箱」也挂未读总数（口径同托盘 / 标题）；展开后交给下面的
            # 各视图行和账户角标去显示，这一行不留数字
            group.setData(1, BADGE_ROLE, 0 if group.isExpanded() else int(self.store.unread_total()))

        # 「所有邮箱」那一块和各邮箱之间再来一条分隔线
        if group is not None and accounts:
            self._sidebar_sep()

        for acc in accounts:
            color = acc["color"] or self.p["accent"]
            acc_unread = self.store.account_unread(acc["id"])
            star = "★" if int(acc["pinned"] or 0) else ""
            # 未读数画在邮箱地址右上角（小字角标），行尾那一格只放常用 ★ 和拖动把手
            top = QTreeWidgetItem([acc["email"], star])
            top.setData(0, BADGE_ROLE, acc_unread)
            top.setIcon(0, dot_icon(color))
            tip = f"{acc['email']}　收件箱未读 {acc_unread} 封" if acc_unread else acc["email"]
            if star:
                tip += "\n常用邮箱：收件箱已并入「常用收件箱」"
            top.setToolTip(0, tip)
            if star:
                top.setForeground(1, QColor(self.p["accent"]))
                top.setToolTip(1, "常用邮箱：收件箱已并入「常用收件箱」，右键可取消")
            top.setData(0, Qt.ItemDataRole.UserRole, ("account", acc["id"]))
            # 只允许在顶层拖动排序，别让账户被拖进另一个账户里
            top.setFlags((top.flags() | Qt.ItemFlag.ItemIsDragEnabled)
                         & ~Qt.ItemFlag.ItemIsDropEnabled)
            top.setIcon(2, grip_icon(self.p["text_sub"]))
            top.setToolTip(2, "按住这里上下拖动，调整邮箱顺序")
            self._style_count(top, 0)
            tf = QFont(top.font(0))
            tf.setBold(True)
            top.setFont(0, tf)
            self.tree.addTopLevelItem(top)
            rows = self.store.folders(acc["id"])
            hidden = self._hidden_folders()
            if hidden:
                rows = [r for r in rows if int(r["id"]) not in hidden]
            # Gmail 的「购物」这类分类标签不显示（用户不要）
            rows = [r for r in rows if not is_hidden_folder(r["name"])]
            rows = sorted(rows, key=lambda r: ROLE_ORDER.index(r["role"]) if r["role"] in ROLE_ORDER else 99)
            rows = _hier_folders(rows)
            inside = False
            # 二级：标准夹（收件箱 / 草稿箱 / 已发送 / 已删除 / 垃圾邮件…）直接一行，
            # 名字照网易邮箱大师，前面配一条细线图标
            std_rows = [r for r in rows if r["role"] in STD_FOLDER_LABELS]
            rest_rows = [r for r in rows if r["role"] not in STD_FOLDER_LABELS]
            # Gmail 里「标签」和「文件夹」在服务器上是同一个东西，LIST 会把标签也列成文件夹：
            # 同名的已经在下面「标签」分组里了，这里不再重复一遍
            names = self.store.label_list(acc["id"])
            _lset = set(names)
            if _lset:
                rest_rows = [r for r in rest_rows
                             if (r["display"] or r["name"] or "").split("/")[-1].strip() not in _lset]
            for folder in std_rows:
                unread, _total = stats.get(folder["id"], (0, 0))
                label = STD_FOLDER_LABELS[folder["role"]]
                item = QTreeWidgetItem([label, ""])
                item.setIcon(0, line_icon(STD_FOLDER_ICONS.get(folder["role"], ""),
                                          self.p["text_sub"], 18))
                if unread:
                    item.setData(1, BADGE_ROLE, int(unread))
                item.setToolTip(0, f"{label}\n（服务器路径：{folder['name']}）")
                item.setData(0, Qt.ItemDataRole.UserRole, ("folder", folder["id"]))
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsDragEnabled
                              & ~Qt.ItemFlag.ItemIsDropEnabled)
                self._style_count(item, unread)
                top.addChild(item)
                if self.current_folder_id == folder["id"]:
                    self.tree.setCurrentItem(item)
                    inside = True

            # 三级：「我的文件夹」装自建夹（服务器上的父/子照样挂成层），
            # 「标签」装这个邮箱用过的标签，两个分组都可折叠
            by_name = {}
            # 两个分组行一律显示（三级菜单的形状固定下来，新加的邮箱也是这个样子）；
            # 空的时候展开会看到一行灰字提示，不像「点了没反应」
            grp = QTreeWidgetItem(["我的文件夹", ""])
            grp.setIcon(0, line_icon("folder", self.p["text_sub"], 18))
            grp.setData(0, Qt.ItemDataRole.UserRole, ("folders_group", acc["id"]))
            grp.setFlags(Qt.ItemFlag.ItemIsEnabled)
            grp.setSizeHint(0, QSize(0, 34))
            grp.setToolTip(0, "服务器上的自建文件夹都在这里面：点左边箭头展开")
            top.addChild(grp)
            if not rest_rows:
                hint = QTreeWidgetItem(["还没有自建文件夹", ""])
                hint.setFlags(Qt.ItemFlag.NoItemFlags)
                hint.setForeground(0, QColor(self.p["text_sub"]))
                grp.addChild(hint)
            for folder in rest_rows:
                parts_ = [p for p in (folder["name"] or "").split("/") if p]
                depth = max(len(parts_) - 1, 0)
                unread, _total = stats.get(folder["id"], (0, 0))
                label = folder["display"] or folder["name"]
                parent_item = by_name.get("/".join(parts_[:-1])) if depth > 0 else None
                if parent_item is not None:
                    # 已经缩进在父目录里面了，标题只写自己那一级，别再重复「父 / 子」
                    label = label.split("/")[-1].strip() or label
                elif depth > 0:
                    # 父目录是标准夹（已放到二级）或没显示出来：只写自己那一段，
                    # 不然会出现「已删除 / Mailspring/Snoozed」这种半截路径
                    label = parts_[-1].strip() or label
                item = QTreeWidgetItem([label, ""])
                if unread:
                    item.setData(1, BADGE_ROLE, int(unread))
                item.setIcon(0, line_icon("folder", self.p["text_sub"], 16))
                item.setToolTip(0, f"{label}\n（服务器路径：{folder['name']}）")
                item.setData(0, Qt.ItemDataRole.UserRole, ("folder", folder["id"]))
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsDragEnabled
                              & ~Qt.ItemFlag.ItemIsDropEnabled)
                self._style_count(item, unread)
                by_name[folder["name"]] = item
                (parent_item or grp).addChild(item)
                if self.current_folder_id == folder["id"]:
                    self.tree.setCurrentItem(item)
                    inside = True
                    grp.setExpanded(True)
                    self._expanded_groups.add(f"mf:{acc['id']}")
                    anc = parent_item
                    while anc is not None:
                        anc.setExpanded(True)
                        anc_data = anc.data(0, Qt.ItemDataRole.UserRole)
                        if anc_data and anc_data[0] == "folder":
                            self._expanded_folders.add(int(anc_data[1]))
                        anc = anc.parent()
            if rest_rows and grp.childCount():
                grp.setExpanded(f"mf:{acc['id']}" in self._expanded_groups)

            names = self.store.label_list(acc["id"])
            lb = QTreeWidgetItem(["标签", ""])
            lb.setIcon(0, line_icon("label", self.p["text_sub"], 18))
            lb.setData(0, Qt.ItemDataRole.UserRole, ("labels_group", acc["id"]))
            lb.setFlags(Qt.ItemFlag.ItemIsEnabled)
            lb.setSizeHint(0, QSize(0, 34))
            lb.setToolTip(0, "这个邮箱里用过的标签：点左边箭头展开，点标签只看带它的邮件")
            top.addChild(lb)
            if not names:
                hint = QTreeWidgetItem(["还没有标签", ""])
                hint.setFlags(Qt.ItemFlag.NoItemFlags)
                hint.setForeground(0, QColor(self.p["text_sub"]))
                lb.addChild(hint)
            for name in names:
                it = QTreeWidgetItem([name, ""])
                it.setIcon(0, line_icon("label", self.p["text_sub"], 16))
                it.setForeground(0, QColor(self.p["text_sub"]))
                it.setData(0, Qt.ItemDataRole.UserRole, ("label", f"{acc['id']}|{name}"))
                it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsDragEnabled
                            & ~Qt.ItemFlag.ItemIsDropEnabled)
                it.setToolTip(0, f"只显示带「{name}」标签的邮件")
                lb.addChild(it)
                if (self.current_view == f"label:{name}"
                        and int(self.current_account_id or 0) == int(acc["id"])):
                    self.tree.setCurrentItem(it)
                    inside = True
                    lb.setExpanded(True)
                    self._expanded_groups.add(f"lb:{acc['id']}")
            lb.setExpanded(f"lb:{acc['id']}" in self._expanded_groups)
            # 手风琴式：同时只展开一个账户（当前选中的那个）。
            # _expanded_account 为 0 表示「用户手动全收起」，此时不再按选中项强行展开。
            top.setExpanded(self._expanded_account == acc["id"]
                            or (inside and self._expanded_account is None))
            # 展开着的账户行不挂未读角标：细数由下面各文件夹行显示
            if top.isExpanded():
                top.setData(0, BADGE_ROLE, 0)

        # 第一次打开时默认只展开第一个账户，别让列表拉成一长条；
        # 正开着「所有邮箱」那一组时就不抢着展开账户了
        if (accounts and self._expanded_account is None and self.current_folder_id is None
                and not self._all_group_open):
            self._expanded_account = accounts[0]["id"]
            for i in range(self.tree.topLevelItemCount()):
                top = self.tree.topLevelItem(i)
                data = top.data(0, Qt.ItemDataRole.UserRole)
                if data and data[0] == "account" and data[1] == accounts[0]["id"]:
                    top.setExpanded(True)
                    break

        self.tree.blockSignals(False)
        # 行尾那一格统一居中：★、未读数字、★ 2 都摆在这一格的正中间
        center = int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter)
        for i in range(self.tree.topLevelItemCount()):
            node = self.tree.topLevelItem(i)
            node.setTextAlignment(1, center)
            queue = [node.child(j) for j in range(node.childCount())]
            while queue:
                child = queue.pop()
                child.setTextAlignment(1, center)
                queue.extend(child.child(k) for k in range(child.childCount()))
        self._refresh_account_highlight()

    def _style_count(self, item: QTreeWidgetItem, count: int):
        # 数字交给 AccountBadgeDelegate 画成红胶囊了，这里只管对齐；
        # 不再把字染成主题色（暗色主题下跟背景糊在一起，也跟 RS 版不一致）
        item.setTextAlignment(1, int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter))

    def _on_tree_select(self, current: QTreeWidgetItem | None, _previous):
        if current is None:
            return
        data = current.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        # 换了文件夹/账户/视图，之前右键点的聚合筛选自动失效
        self.focus_query = ""
        self.focus_label = ""
        kind, value = data
        if kind == "all_group":
            # 「所有邮箱」只是分组标题，点它不切视图
            return
        if kind in ("folders_group", "labels_group"):
            # 账户下的「我的文件夹」「标签」只是分组标题，点它不切视图
            return
        if kind == "label":
            # 侧栏账户下的标签行：只看这个邮箱里带这个标签的邮件。
            # 标签走 search 语法的老路会跟「分类」页签重复，这里直接用视图条件
            acc_id, _, name = str(value).partition("|")
            self.category_label = ""
            self.current_view = f"label:{name}"
            self.current_folder_id = None
            self.current_account_id = int(acc_id)
            self._expanded_account = int(acc_id)
            self.collapse_other_accounts(int(acc_id), keep_open=True)
            self._expanded_groups.add(f"lb:{acc_id}")
            self.reload_messages()
            return
        if kind == "view":
            self.current_view = value
            self.current_folder_id = None
            self.current_account_id = None
        elif kind == "view_acc":
            # 展开后的「某个邮箱 + 某个聚合视图」：同一视图只看这一个账户
            view_key, acc_id = str(value).split("|", 1)
            self.current_view = view_key
            self.current_folder_id = None
            self.current_account_id = int(acc_id)
            self._expanded_account = int(acc_id)
            self.collapse_other_accounts(int(acc_id), keep_open=True)
        elif kind == "folder":
            self.current_folder_id = value
            self.current_view = None
            self.current_account_id = None
            folder = self.store.folder(value)
            if folder is not None:
                self.current_account_id = None
                # 选中的文件夹所在的账户保持展开
                self._expanded_account = folder["account_id"]
                self.collapse_other_accounts(folder["account_id"], keep_open=True)
        elif kind == "account":
            self.current_account_id = None if self.current_account_id == value else value
            self._expanded_account = self.current_account_id
            # 这里不能重建整棵树：一重建，展开/收起就是瞬间跳变，没有展开动画
            self._refresh_account_highlight()
        self.current_message_id = None
        self._rendered_id = None
        self.reload_messages()

    def _refresh_account_highlight(self):
        """只给当前账户名加下划线，绝不重建树（重建会把展开动画弄没）。"""
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            data = item.data(0, Qt.ItemDataRole.UserRole)
            if not data or data[0] != "account":
                continue
            f = QFont(item.font(0))
            f.setUnderline(bool(self.current_account_id) and data[1] == self.current_account_id)
            item.setFont(0, f)

    def collapse_other_accounts(self, account_id, keep_open: bool = False):
        """只留一个账户展开：展开 account_id，其余全部收起。"""
        self.tree.blockSignals(True)
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            data = item.data(0, Qt.ItemDataRole.UserRole)
            if not data or data[0] != "account":
                continue
            want = keep_open and data[1] == account_id
            if item.isExpanded() != want:
                item.setExpanded(want)
            # 信号被挡住了，角标得在这里手动跟着走：展开的那行撤掉，收起的挂回来
            item.setData(0, BADGE_ROLE,
                         0 if want else int(self.store.account_unread(int(data[1]))))
        self.tree.blockSignals(False)
        self._expanded_account = account_id if keep_open else None

    def _all_group_item(self) -> "QTreeWidgetItem | None":
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            data = item.data(0, Qt.ItemDataRole.UserRole)
            if data and data[0] == "all_group":
                return item
        return None

    def _find_folder_item(self, folder_id: int):
        """在侧栏里找某个文件夹那一行（不重建树，只沿现有节点找）。"""
        stack = [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]
        while stack:
            item = stack.pop()
            if item is None:
                continue
            data = item.data(0, Qt.ItemDataRole.UserRole)
            if data and data[0] == "folder" and int(data[1]) == int(folder_id):
                return item
            stack.extend(item.child(i) for i in range(item.childCount()))
        return None

    def open_account_inbox(self, account_id: int):
        """展开某个邮箱时，右侧直接切到这个邮箱的收件箱。"""
        row = self.store.folder_by_role(int(account_id), "inbox")
        if row is None:
            return
        fid = int(row["id"])
        if self.current_view is None and self.current_folder_id == fid:
            return
        self.focus_query = ""
        self.focus_label = ""
        self.current_view = None
        self.current_folder_id = fid
        self.current_account_id = None
        self.current_message_id = None
        self._rendered_id = None
        item = self._find_folder_item(fid)
        if item is not None:
            self.tree.blockSignals(True)
            self.tree.setCurrentItem(item)
            self.tree.blockSignals(False)
        self.reload_messages()

    def _on_tree_expanded(self, item: QTreeWidgetItem):
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if data and data[0] == "all_group":
            # 看汇总时把各账户都收起来，侧栏只留这一组
            self._all_group_open = True
            self.store.set_setting("sidebar_all_group", "1")
            self.collapse_other_accounts(0, keep_open=False)
            self._expanded_account = 0
            # 展开后这一行不再挂未读总数（数字看下面各视图 / 各邮箱）
            item.setData(1, BADGE_ROLE, 0)
        elif data and data[0] == "account":
            self._expanded_account = data[1]
            # 展开某个账户时把「所有邮箱」合上，避免两坨同时铺开
            if self._all_group_open:
                self._all_group_open = False
                self.store.set_setting("sidebar_all_group", "0")
                grp = self._all_group_item()
                if grp is not None:
                    self.tree.blockSignals(True)
                    grp.setExpanded(False)
                    self.tree.blockSignals(False)
                    # 合上后「所有邮箱」这行把未读总数挂回来（信号被挡，手动补）
                    grp.setData(1, BADGE_ROLE, int(self.store.unread_total()))
            self.collapse_other_accounts(data[1], keep_open=True)
            # 点开某个邮箱的箭头，右侧顺手切到它的收件箱
            self.open_account_inbox(int(data[1]))
            # 展开的账户行撤掉角标（各文件夹行里就写着各自几封）
            item.setData(0, BADGE_ROLE, 0)
        elif data and data[0] == "view":
            self._expanded_views.add(str(data[1]))
            # 展开的视图行撤掉总数（下面各邮箱行有细分数字）
            item.setData(1, BADGE_ROLE, 0)
        elif data and data[0] == "folder":
            self._expanded_folders.add(int(data[1]))
        elif data and data[0] == "folders_group":
            self._expanded_groups.add(f"mf:{data[1]}")
        elif data and data[0] == "labels_group":
            self._expanded_groups.add(f"lb:{data[1]}")

    def _on_tree_collapsed(self, item: QTreeWidgetItem):
        """手动把当前账户合上后，别让下次刷新又替它展开。"""
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if data and data[0] == "all_group":
            self._all_group_open = False
            self.store.set_setting("sidebar_all_group", "0")
            # 合上后一级行把未读总数挂回来
            item.setData(1, BADGE_ROLE, int(self.store.unread_total()))
        elif data and data[0] == "account" and self._expanded_account == data[1]:
            self._expanded_account = 0
            item.setData(0, BADGE_ROLE, int(self.store.account_unread(int(data[1]))))
        elif data and data[0] == "view":
            self._expanded_views.discard(str(data[1]))
            item.setData(1, BADGE_ROLE, int(self.store.count_unread(str(data[1]))))
        elif data and data[0] == "folder":
            self._expanded_folders.discard(int(data[1]))

    def _on_tree_double_clicked(self, item: QTreeWidgetItem, _column: int = 0):
        """双击一级文件夹标题：展开/收起它里面的二级目录（单击只打开这个文件夹）。"""
        if item is None:
            return
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data or data[0] != "folder" or item.childCount() == 0:
            return
        want = not item.isExpanded()
        self._side_slide_swap(lambda: item.setExpanded(want), opening=want)
        if want:
            self._expanded_folders.add(int(data[1]))
        else:
            self._expanded_folders.discard(int(data[1]))

    def _on_account_clicked(self, account_id: int, was_expanded: bool):
        """账户名单击是两态开关：点开着的就合住，点合着的就展开（其余照旧收起）。"""
        def apply():
            if was_expanded:
                self.collapse_other_accounts(None, keep_open=False)
                self._expanded_account = 0      # 0＝明确全收起，reload 时不自动展开
            else:
                self._expanded_account = account_id
                self.collapse_other_accounts(account_id, keep_open=True)
        self._side_slide_swap(apply, opening=not was_expanded)

    # ------------------------------------------------------------ 侧栏右键菜单
    def _sidebar_menu(self, pos):
        item = self.tree.itemAt(pos)
        if item is None:
            return
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        kind, value = data
        menu = QMenu(self)
        if kind == "account":
            self._account_menu(menu, int(value))
        elif kind == "folder":
            self._folder_menu(menu, int(value))
        elif kind == "view":
            self._view_menu(menu, str(value))
        elif kind == "view_acc":
            view_key, acc_id = str(value).split("|", 1)
            self._view_menu(menu, view_key, int(acc_id))
        elif kind == "folders_group":
            self._folders_group_menu(menu, int(value))
        elif kind == "labels_group":
            self._labels_group_menu(menu, int(value))
        elif kind == "label":
            acc_id, name = str(value).split("|", 1)
            self._label_menu(menu, int(acc_id), name)
        if menu.actions():
            menu.exec(self.tree.viewport().mapToGlobal(pos))

    def _folders_group_menu(self, menu: QMenu, account_id: int):
        menu.addAction(self._action("新建文件夹…", lambda *_: self._new_folder(account_id)))

    def _labels_group_menu(self, menu: QMenu, account_id: int):
        # 注意：PyQt6 的 menu.addAction(QAction) 返回 None，得先拿 action 再加进去
        act = self._action("给当前邮件新建标签…", self._new_label_for_current)
        act.setEnabled(self.current_row is not None)
        menu.addAction(act)
        menu.addAction(self._action("把本地这个邮箱的标签同步到服务器",
                                    lambda *_: self._sync_acc_labels(account_id)))

    def _label_menu(self, menu: QMenu, account_id: int, name: str):
        menu.addAction(self._action(f"只看「{name}」的邮件",
                                    lambda *_: self._open_account_label(account_id, name)))
        menu.addSeparator()
        menu.addAction(self._action("把这个标签的邮件全标已读",
                                    lambda *_: self._bulk_seen(view=f"label:{name}",
                                                               account_id=account_id)))
        menu.addAction(self._action("把这个标签的邮件移动到…",
                                    lambda *_: self._move_label_mail(account_id, name)))
        menu.addAction(self._action("把这个标签的邮件移到「已删除」…",
                                    lambda *_: self._bulk_clear(
                                        label=f"「{name}」标签下的邮件",
                                        view=f"label:{name}", account_id=account_id)))
        menu.addSeparator()
        menu.addAction(self._action("标签改名…（本地+服务器）", lambda *_: self._rename_label(name)))
        menu.addAction(self._action("删除这个标签…（本地+服务器）", lambda *_: self._delete_label(name)))

    def _open_account_label(self, account_id: int, name: str):
        self.current_view = f"label:{name}"
        self.current_folder_id = None
        self.current_account_id = int(account_id)
        self.reload_sidebar()
        self.reload_messages()

    def _rename_label(self, name: str):
        new, ok = QInputDialog.getText(self, "标签改名", f"「{name}」改成：", text=name)
        new = (new or "").strip()
        if not ok or not new or new == name:
            return
        task = workers.submit(workers.push_label_rename, self.store, name, new)
        self._track(task)
        self.set_status(f"正在把「{name}」改成「{new}」…")

        def done(_res):
            self.store.rename_label(name, new)
            if str(self.current_view) == f"label:{name}":
                self.current_view = f"label:{new}"
            self.store.refresh_counts()
            self.reload_sidebar()
            self.reload_messages_quiet()
            self.set_status(f"已改名为「{new}」（服务器同步完成）")
        task.signals.done.connect(done)
        task.signals.failed.connect(lambda m: self.set_status("改名失败：" + str(m)))

    def _delete_label(self, name: str):
        n = len(self.store.scope_ids(view=f"label:{name}"))
        if QMessageBox.question(self, "删除标签",
                                f"删除标签「{name}」？\n"
                                f"只去掉这个标签，共 {n} 封邮件本身不动（服务器上也会摘掉）。"
                                ) != QMessageBox.StandardButton.Yes:
            return
        task = workers.submit(workers.push_label_drop, self.store, name)
        self._track(task)
        self.set_status(f"正在从服务器摘掉「{name}」…")

        def done(_res):
            self.store.delete_label(name)
            if str(self.current_view) == f"label:{name}":
                self._select_view("inbox_all")
            self.store.refresh_counts()
            self.reload_sidebar()
            self.reload_messages_quiet()
            self.set_status(f"已删除标签「{name}」")
        task.signals.done.connect(done)
        task.signals.failed.connect(lambda m: self.set_status("删除标签失败：" + str(m)))

    def _sync_acc_labels(self, account_id: int):
        """把这个账户在本地用过的标签整体推到服务器（一次性，慢慢来）。"""
        store = self.store
        rows = store.conn().execute(
            "SELECT DISTINCT m.labels AS labels FROM messages m WHERE m.account_id=? AND "
            "COALESCE(m.labels,'')<>'' AND m.uid>0", (int(account_id),)).fetchall()
        names: list[str] = []
        for row in rows:
            for name in store.split_labels(row["labels"]):
                if name not in names:
                    names.append(name)
        if not names:
            self.set_status("这个邮箱还没有标签")
            return
        ids = [r["id"] for r in store.conn().execute(
            "SELECT m.id AS id FROM messages m WHERE m.account_id=? AND "
            "COALESCE(m.labels,'')<>'' AND m.uid>0", (int(account_id),)).fetchall()]
        task = workers.submit(workers.push_labels_for_messages, store, ids, add=names)
        self._track(task)
        self.set_status(f"正在把 {len(names)} 个标签推到服务器（{len(ids)} 封）…")
        task.signals.done.connect(lambda info: self.set_status(
            f"标签同步完成：{info.get('pushed', 0)} 封" if info.get("pushed")
            else "这台服务器不接受标签同步，标签只留在本机"))
        task.signals.failed.connect(lambda m: self.set_status("标签同步失败：" + str(m)))

    def _move_label_mail(self, account_id: int, name: str):
        rows = self.store.scope_ids(view=f"label:{name}", account_id=int(account_id))
        if not rows:
            self.set_status("这个标签下没有邮件")
            return
        folders = [f for f in self.store.folders(int(account_id))]
        if not folders:
            return
        labels = [f["display"] or f["name"] for f in folders]
        choice, ok = QInputDialog.getItem(self, "移动标签邮件",
                                          f"把「{name}」下 {len(rows)} 封移到：", labels, 0, False)
        if not ok:
            return
        target = folders[labels.index(choice)]
        task = workers.submit(workers.bulk_move, self.store, [r[0] for r in rows],
                              int(target["id"]))
        self._track(task)
        self.set_status(f"正在移到「{choice}」…")
        task.signals.done.connect(lambda res: (self.store.refresh_counts(),
                                              self.reload_sidebar(),
                                              self.reload_messages(),
                                              self.set_status(f"已移动 {res.get('moved', 0)} 封")))
        task.signals.failed.connect(lambda m: self.set_status("移动失败：" + str(m)))

    def _account_menu(self, menu: QMenu, account_id: int):
        acc = self.store.account(account_id)
        if acc is None:
            return
        menu.addAction(self._action("收新邮件", lambda *_: self.sync_account(account_id)))
        menu.addAction(self._action("收取历史邮件", lambda *_: self._sync_history(account_id)))
        menu.addAction(self._action("把本地删除同步到服务器…",
                                    lambda *_: self.push_local_deletes(account_id)))
        menu.addSeparator()
        pin = self._action("设为常用（收件箱进「常用收件箱」）",
                           lambda *_: self._toggle_account_pinned(account_id))
        pin.setCheckable(True)
        pin.setChecked(bool(acc["pinned"]))
        menu.addAction(pin)
        menu.addSeparator()
        menu.addAction(self._action("复制邮箱地址", lambda *_: self._copy_text(acc["email"])))
        menu.addAction(self._action("修改备注名…", lambda *_: self._rename_account(account_id)))
        menu.addSeparator()
        up = self._action("上移", lambda *_: self._move_account(account_id, -1))
        down = self._action("下移", lambda *_: self._move_account(account_id, 1))
        menu.addAction(up)
        menu.addAction(down)
        hint = menu.addAction("（也可以直接拖动邮箱名排序）")
        hint.setEnabled(False)
        menu.addSeparator()
        menu.addAction(self._action("新建文件夹…", lambda *_: self._new_folder(account_id)))
        menu.addAction(self._action("邮件批量删除…", lambda *_: self._bulk_clear(account_id=account_id,
                                                                         label=f"账户 {acc['email']} 的全部本地邮件")))
        menu.addSeparator()
        menu.addAction(self._action("这个邮箱的设置…", lambda *_: self.edit_account(account_id)))
        menu.addAction(self._action("删除这个账户…", lambda *_: self._delete_account(account_id)))

    def _folder_menu(self, menu: QMenu, folder_id: int):
        folder = self.store.folder(folder_id)
        if folder is None:
            return
        menu.addAction(self._action("全标已读", lambda *_: self._bulk_seen(folder_id=folder_id)))
        muted = folder_id in self.store.muted_folders()
        act_notify = self._action("新邮件提醒", lambda *_: self._toggle_folder_mute(folder_id))
        act_notify.setCheckable(True)
        act_notify.setChecked(not muted)
        menu.addSeparator()
        menu.addAction(self._action("新建文件夹…", lambda *_: self._new_folder(folder["account_id"])))
        menu.addAction(self._action("在这个文件夹下新建子文件夹…",
                                    lambda *_: self._new_folder(folder["account_id"],
                                                                parent=folder["name"])))
        menu.addSeparator()
        menu.addAction(act_notify)
        menu.addAction(self._action("邮件批量删除…", lambda *_: self._bulk_clear(
            folder_id=folder_id, label=f"「{folder['display'] or folder['name']}」里的邮件")))
        if folder["role"] in ("junk", "trash"):
            menu.addAction(self._action("全部清空…", lambda *_: self._bulk_clear(
                folder_id=folder_id, label=f"「{folder['display']}」全部邮件", purge=True)))
        menu.addSeparator()
        menu.addAction(self._action("设置自动分类规则…", lambda *_: RulesDialog(self.store, self).exec()))
        menu.addAction(self._action("执行自动分类规则", lambda *_: self._run_rules(folder_id=folder_id)))
        # 只给「非主系统文件夹」删的机会：收件箱 / 已删除 / 已发送 / 草稿 / 垃圾邮件删了会坏收信。
        # 服务器上的子文件夹（比如 Deleted/Mailspring、已删除/Mailspring/Snoozed）名字里带 /，
        # 它们角色虽然也是 trash，但只是别人的客户端留下的空壳，允许删。
        role = (folder["role"] or "").strip()
        name = (folder["name"] or "")
        sub = "/" in name
        if not role or role == "custom" or sub:
            menu.addSeparator()
            menu.addAction(self._action("给这个文件夹改个名…", lambda *_: self._rename_folder(folder_id)))
            menu.addAction(self._action("删除这个文件夹…", lambda *_: self._delete_folder(folder_id)))
        if sub or not role or role == "custom":
            menu.addAction(self._action("只在本机隐藏（不动服务器）",
                                        lambda *_: self._hide_folder(folder_id)))

    def _view_menu(self, menu: QMenu, view: str, account_id: int | None = None):
        label = next((lab for key, lab, _g in VIEWS if key == view), view)
        acc = self.store.account(account_id) if account_id else None
        who = f"「{acc['email']}」的" if acc else f"「{label}」里的"
        menu.addAction(self._action("全标已读", lambda *_: self._bulk_seen(
            view=view, account_id=account_id)))
        if view in ("junk", "trash"):
            menu.addAction(self._action("全部清空…", lambda *_: self._bulk_clear(
                view=view, account_id=account_id, label=who + "全部邮件", purge=True)))
        menu.addSeparator()
        if account_id:
            menu.addAction(self._action(f"看所有邮箱的「{label}」", lambda *_: self._select_view(view)))
        else:
            sub = menu.addMenu("只看某个邮箱")
            by_acc = self.store.view_count_by_account(view, unread_only=False)
            for a in self.store.accounts():
                n = int(by_acc.get(int(a["id"]), 0) or 0)
                act = sub.addAction(f"{a['email']}" + (f"（{n}）" if n else ""))
                act.setIcon(dot_icon(a["color"] or self.p["accent"], 10))
                act.triggered.connect(lambda _checked=False, key=view, aid=int(a["id"]):
                                      self._select_view_account(key, aid))
            if view != "inbox_all":
                menu.addAction(self._action("展开 / 收起各邮箱", lambda *_: self._toggle_view_expanded(view)))
        menu.addSeparator()
        menu.addAction(self._action("新建文件夹…", lambda *_: self._new_folder(account_id)))
        if account_id is None:
            menu.addAction(self._action("执行自动分类规则", lambda *_: self._run_rules(view=view)))

    def _select_view(self, view: str):
        """回到「所有邮箱」范围的某个聚合视图。"""
        self.current_view = view
        self.current_folder_id = None
        self.current_account_id = None
        self.reload_sidebar()
        self.reload_messages()

    def _select_view_account(self, view: str, account_id: int):
        """同一聚合视图只看某一个邮箱（等于点开了那一行下面的子项）。"""
        self.current_view = view
        self.current_folder_id = None
        self.current_account_id = int(account_id)
        self._expanded_views.add(view)
        self.reload_sidebar()
        self.reload_messages()

    def _toggle_view_expanded(self, view: str):
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            data = item.data(0, Qt.ItemDataRole.UserRole)
            if data and data[0] == "view" and data[1] == view:
                want = not item.isExpanded()
                self._side_slide_swap(lambda: item.setExpanded(want), opening=want)
                return

    # ------------------------------------------------------------ 侧栏动作
    def _copy_text(self, text: str):
        from PyQt6.QtGui import QGuiApplication

        QGuiApplication.clipboard().setText(text or "")
        self.set_status(f"已复制：{text}")

    def _toggle_account_pinned(self, account_id: int):
        acc = self.store.account(account_id)
        if acc is None:
            return
        # 设 / 取消常用只动 ★ 和「常用收件箱」，不该顺手把别的邮箱展开。
        # 重建侧栏前先记住现在展开着的是谁，重建完原样恢复。
        opened = set()
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            data = item.data(0, Qt.ItemDataRole.UserRole)
            if data and data[0] == "account" and item.isExpanded():
                opened.add(int(data[1]))
        on = self.store.toggle_account_pinned(account_id)
        self.reload_sidebar()
        self.tree.blockSignals(True)
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            data = item.data(0, Qt.ItemDataRole.UserRole)
            if data and data[0] == "account":
                item.setExpanded(int(data[1]) in opened)
        self.tree.blockSignals(False)
        # 刚才全合着就还是全合着，别让刷新按「第一个账户」又替用户展开一个
        self._expanded_account = next(iter(opened)) if opened else 0
        self.reload_messages()
        if on:
            self.set_status(f"已把 {acc['email']} 设为常用，「常用收件箱」里会有它的收件箱")
        else:
            self.set_status(f"已取消 {acc['email']} 的常用")

    def _sync_history(self, account_id: int):
        acc = self.store.account(account_id)
        if acc is None:
            return
        task = workers.submit(workers.sync_account, self.store, account_id, 0)
        self._track(task)
        self._new_total = 0
        self._codes = []
        self.set_status(f"正在补收 {acc['email']} 的全部历史邮件（服务器上有多少收多少）…")
        task.signals.progress.connect(self.set_status)
        task.signals.done.connect(self._on_sync_done)
        task.signals.failed.connect(lambda m, e=acc["email"]: self._on_sync_fail(e, m))

    def _rename_account(self, account_id: int):
        acc = self.store.account(account_id)
        if acc is None:
            return
        name, ok = QInputDialog.getText(self, "修改备注名", "显示名称（留空则用邮箱地址）：",
                                        text=acc["display_name"] or "")
        if not ok:
            return
        self.store.rename_account(account_id, name.strip() or acc["email"])
        self.reload_sidebar()
        self.set_status("备注名已更新")

    def _move_account(self, account_id: int, delta: int):
        ids = [int(a["id"]) for a in self.store.accounts()]
        if account_id not in ids:
            return
        index = ids.index(account_id)
        target = max(0, min(len(ids) - 1, index + delta))
        if target == index:
            return
        ids.insert(target, ids.pop(index))
        self.store.reorder_accounts(ids)
        self.reload_sidebar()
        self.set_status("邮箱顺序已调整")

    def _on_accounts_dragged(self, order=None):
        """拖动后把顺序写回数据库。

        顺序是 AccountTree 在 dropEvent 里当场算好传进来的，不能等读树：
        此刻 Qt 还在处理这次拖放，且选中项变化可能已经触发过重建。
        写库仍延后到事件循环空一下，避免在拖放事件里重构视图。
        """
        ids = [int(x) for x in (order or [])]
        QTimer.singleShot(0, lambda: self._persist_account_order(ids))

    def _persist_account_order(self, order=None):
        ids: list[int] = [int(x) for x in (order or [])]
        if not ids:
            # 兜底：没拿到顺序时按树上现状读一遍
            for i in range(self.tree.topLevelItemCount()):
                item = self.tree.topLevelItem(i)
                data = item.data(0, Qt.ItemDataRole.UserRole)
                if data and data[0] == "account":
                    ids.append(int(data[1]))
                for j in range(item.childCount()):
                    cdata = item.child(j).data(0, Qt.ItemDataRole.UserRole)
                    if cdata and cdata[0] == "account":
                        ids.append(int(cdata[1]))
        ids = list(dict.fromkeys(ids))
        for acc in self.store.accounts():
            if int(acc["id"]) not in ids:
                ids.append(int(acc["id"]))
        if ids:
            self.store.reorder_accounts(ids)
        self.reload_sidebar()

    def _new_folder(self, account_id: int | None, parent: str = ""):
        accounts = self.store.accounts()
        if not accounts:
            self._no_account_hint()
            return
        if account_id is None:
            account = accounts[0] if len(accounts) == 1 else None
            if account is None:
                labels = [f"{a['email']}" for a in accounts]
                choice, ok = QInputDialog.getItem(self, "新建文件夹", "在哪个账户下新建：", labels, 0, False)
                if not ok:
                    return
                account = accounts[labels.index(choice)]
            account_id = int(account["id"])
        name, ok = QInputDialog.getText(
            self, "新建文件夹",
            "文件夹名（建二级目录用 / 分隔，例如 存档/Paypal）：",
            text=f"{parent}/" if parent else "")
        name = (name or "").strip().strip("/")
        if not ok or not name:
            return
        task = workers.submit(workers.create_folder, self.store, account_id, name)
        self._track(task)
        self.set_status(f"正在新建文件夹「{name}」…")
        task.signals.done.connect(lambda r: (self.reload_sidebar(),
                                             self.set_status(f"已新建「{r.get('display') or name}」")))
        task.signals.failed.connect(lambda m: self.set_status("新建文件夹失败：" + m))

    def _rename_folder(self, folder_id: int):
        folder = self.store.folder(folder_id)
        if folder is None:
            return
        leaf = (folder["display"] or folder["name"] or "").split("/")[-1].strip()
        name, ok = QInputDialog.getText(self, "文件夹改名", "新名字：", text=leaf)
        name = (name or "").strip()
        if not ok or not name or name == leaf:
            return
        task = workers.submit(workers.rename_folder, self.store, int(folder_id), name)
        self._track(task)
        self.set_status(f"正在把文件夹改名为「{name}」…")
        task.signals.done.connect(lambda r: (self.reload_sidebar(),
                                             self.reload_messages_quiet(),
                                             self.set_status(f"已改名「{r.get('display') or name}」")))
        task.signals.failed.connect(lambda m: self.set_status("文件夹改名失败：" + m))

    def _hidden_folders(self) -> set:
        raw = self.store.get_setting("hidden_folders", "") or ""
        return {int(x) for x in raw.split(",") if x.strip().lstrip("-").isdigit()}

    def _hide_folder(self, folder_id: int, hide: bool = True):
        folder = self.store.folder(folder_id)
        ids = self._hidden_folders()
        if hide:
            ids.add(int(folder_id))
        else:
            ids.discard(int(folder_id))
        self.store.set_setting("hidden_folders", ",".join(str(i) for i in sorted(ids)))
        self.reload_sidebar()
        if hide and folder is not None:
            self.set_status(f"「{folder['display'] or folder['name']}」已从侧栏隐藏（邮件还在，工具菜单可恢复）")
        else:
            self.set_status("已恢复到侧栏")

    def unhide_folders(self):
        ids = self._hidden_folders()
        if not ids:
            QMessageBox.information(self, "恢复隐藏的文件夹", "现在没有被隐藏的文件夹。")
            return
        labels = []
        for fid in sorted(ids):
            folder = self.store.folder(fid)
            if folder is None:
                continue
            labels.append(f"{folder['display'] or folder['name']}（{folder['account_id']} 号账户）")
        text = "当前隐藏了：\n\n" + "\n".join("· " + x for x in labels) + "\n\n要全部恢复显示吗？"
        if QMessageBox.question(self, "恢复隐藏的文件夹", text,
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.Yes) != QMessageBox.StandardButton.Yes:
            return
        self.store.set_setting("hidden_folders", "")
        self.reload_sidebar()
        self.set_status("已恢复全部隐藏的文件夹")

    def _delete_folder(self, folder_id: int):
        folder = self.store.folder(folder_id)
        if folder is None:
            return
        label = folder["display"] or folder["name"]
        is_sub = "/" in (folder["name"] or "")
        count = int(dict(self.store.conn().execute(
            "SELECT COUNT(*) AS n FROM messages WHERE folder_id=?", (int(folder_id),)).fetchone())["n"])
        extra = ("· 这是服务器上的子文件夹（多半是别的邮件客户端留下的空壳，比如 Mailspring）\n"
                 if is_sub else "")
        answer = QMessageBox.question(
            self, "删除文件夹",
            f"删除文件夹「{label}」？\n\n"
            f"{extra}"
            f"· 服务器上这个文件夹会一起删掉（IMAP DELETE），里面的邮件也跟着没\n"
            f"· 本地这 {count} 封记录会从列表里清掉\n\n"
            f"要是只想眼不见心不烦、又不想动服务器，改用「只在本机隐藏」。\n"
            f"系统主文件夹（收件箱、已删除、已发送、草稿、垃圾邮件）不会出现在这个菜单里。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        task = workers.submit(workers.delete_folder, self.store, int(folder_id))
        self._track(task)
        self.set_status(f"正在删除文件夹「{label}」…")
        task.signals.done.connect(lambda r: self._after_folder_deleted(label, r))
        task.signals.failed.connect(lambda m: QMessageBox.warning(self, "删除文件夹失败", m))

    def _after_folder_deleted(self, label: str, result: dict | None = None):
        result = result or {}
        self.current_folder_id = None
        self.reload_sidebar()
        self.reload_messages()
        if result.get("hidden"):
            # 服务器不让删（Trash 子目录常见），已经改成只在本机隐藏
            self.set_status(f"服务器不让删「{label}」，已改成本机隐藏（工具 → 恢复隐藏的文件夹可找回）")
        else:
            self.set_status(f"已删除文件夹「{label}」")

    def _toggle_folder_mute(self, folder_id: int):
        muted = folder_id in self.store.muted_folders()
        self.store.set_folder_muted(folder_id, not muted)
        self.set_status("已关闭这个文件夹的新邮件提醒" if not muted else "已开启这个文件夹的新邮件提醒")

    def _bulk_seen(self, **scope):
        rows = self.store.scope_ids(**scope)
        by_folder: dict[int, list[int]] = {}
        for _mid, fid, uid in rows:
            if uid > 0:
                by_folder.setdefault(fid, []).append(uid)
        n = self.store.mark_all_read(**scope)
        for fid, uids in by_folder.items():
            self._track(workers.submit(workers.bulk_seen, self.store, fid, uids))
        self.store.refresh_counts()
        self.reload_sidebar()
        self.reload_messages_quiet()
        self.set_status(f"已把 {n} 封标为已读")

    def _bulk_clear(self, label: str, purge: bool = False, **scope):
        rows = self.store.scope_ids(**scope)
        if not rows:
            self.set_status("这里没有邮件")
            return
        question = f"确定删除{label}？共 {len(rows)} 封。" + (
            "\n（本地和服务器都会彻底删掉）" if purge else "\n（本地和服务器一起移到「已删除」）")
        if QMessageBox.question(self, "邮件批量删除", question) != QMessageBox.StandardButton.Yes:
            return
        by_folder: dict[int, list[int]] = {}
        # 同一封邮件在本地可能不止一条记录，一起处理，免得删了一半还剩一半
        targets: dict[int, tuple[int, int]] = {}
        for mid, _fid, _uid in rows:
            for sid in self.store.sibling_ids(mid):
                rec = self.store.message(sid)
                if rec is not None:
                    targets[sid] = (int(rec["folder_id"]), int(rec["uid"] or 0))
        for sid, (fid, uid) in targets.items():
            if uid > 0:
                by_folder.setdefault(fid, []).append(uid)
        # 本地先动，服务器随后跟上（失败会在下次收信时自动补做）
        for mid, (fid, _uid) in targets.items():
            folder = self.store.folder(fid)
            if folder is None:
                continue
            acc_trash = self.store.folder_by_role(int(folder["account_id"]), "trash")
            if purge or acc_trash is None or int(acc_trash["id"]) == fid:
                self.store.delete_message(mid)
            else:
                self.store.move_message(mid, acc_trash["id"])
        for fid, uids in by_folder.items():
            folder = self.store.folder(fid)
            if folder is None:
                continue
            if purge:
                for uid in uids:
                    self.store.add_deleted_uid(int(folder["account_id"]), folder["name"], uid)
                self._track(workers.submit(workers.bulk_purge, self.store, fid, uids))
            else:
                self._track(workers.submit(workers.bulk_trash, self.store, fid, uids))
        self.store.refresh_counts()
        self.current_row = None
        self.current_message_id = None
        self._rendered_id = None
        self.reload_sidebar()
        self.reload_messages()
        self._update_tray_badge()
        self.set_status(f"已删除 {len(rows)} 封（本地与服务器同步）")

    def _run_rules(self, **scope):
        task = workers.submit(workers.rules_on_scope, self.store,
                              scope.get("folder_id"), scope.get("account_id"), scope.get("view"))
        self._track(task)
        self.set_status("正在按规则整理…")

        def done(res):
            self.store.refresh_counts()
            self.reload_sidebar()
            self.reload_messages_quiet()
            self.set_status(f"规则整理完成：扫了 {res.get('scanned', 0)} 封，命中 {res.get('matched', 0)} 封，搬走 {res.get('moved', 0)} 封")

        task.signals.done.connect(done)
        task.signals.failed.connect(lambda m: self.set_status("整理失败：" + m))

    def _delete_account(self, account_id: int):
        acc = self.store.account(account_id)
        if acc is None:
            return
        if QMessageBox.question(self, "删除账户",
                                f"确定删除 {acc['email']}？\n本地邮件缓存会一起清空，服务器上的邮件不受影响。"
                                ) != QMessageBox.StandardButton.Yes:
            return
        self.store.delete_account(account_id)
        if self.current_account_id == account_id:
            self.current_account_id = None
        self._expanded_account = None
        self.reload_sidebar()
        self.reload_messages()
        self.set_status("账户已删除")

    # ------------------------------------------------------------ 列表
    def _search_text(self) -> str:
        """搜索框内容 + 操作条上的分类/筛选 + 单封邮件右键选定的聚合条件，全部叠加。"""
        parts = [
            self.search.text().strip(),
            (self.focus_query or "").strip(),
            self._filter_syntax(),
        ]
        return " ".join(p for p in parts if p)

    # ------------------------------------------------------------ 列表操作条
    def _filter_syntax(self) -> str:
        """把「筛选」菜单和「分类」页签翻译成搜索语法，交给数据库那层统一筛。"""
        parts: list[str] = []
        if self.filters.get("unread"):
            parts.append("is:unread")
        if self.filters.get("flagged"):
            parts.append("is:starred")
        if self.filters.get("attach"):
            parts.append("has:attachment")
        if self.filters.get("tome"):
            parts.append("at:me")
        if self.category_label:
            parts.append(f'label:"{self.category_label}"')
        return " ".join(parts)

    def _apply_filters(self):
        self.filters = {k: a.isChecked() for k, a in self.filter_acts.items()}
        n = sum(1 for v in self.filters.values() if v)
        if n:
            self.filter_badge.setText(f"{n} 项筛选")
            self.filter_badge.show()
        else:
            self.filter_badge.hide()
        self.reload_messages()

    def _clear_filters(self):
        for a in self.filter_acts.values():
            a.blockSignals(True)
            a.setChecked(False)
            a.blockSignals(False)
        self.filters = {}
        self.filter_badge.hide()
        self.reload_messages()

    def _set_category(self, name: str):
        self.category_label = name or ""
        for label, btn in self._cat_buttons.items():
            btn.blockSignals(True)
            btn.setChecked((label or "") == self.category_label)
            btn.blockSignals(False)
        more = getattr(self, "_cat_more", None)
        if more is not None:
            rest = getattr(self, "_cat_rest", [])
            for act in more.menu().actions():
                act.setChecked(act.text() == self.category_label)
            # 选的是收进「更多」里的标签，就让这枚按钮直接显示它，免得看不出筛的是啥
            more.setText(self.category_label if self.category_label in rest
                         else f"更多 {len(rest)}")
        self.reload_messages()

    def _new_category(self):
        text, ok = QInputDialog.getText(self, "新建分类", "分类名（就是一个标签，只在本机）：")
        text = (text or "").strip()
        if not ok or not text:
            return
        # 有选中的邮件就顺手打上这个标签，没选中就只是加个页签
        row = self.list.current_row()
        if row:
            labels = [x for x in (row.get("labels") or "").split(",") if x]
            if text not in labels:
                labels.append(text)
                self._apply_labels(row, labels)
        self._refresh_category_tabs()
        self._set_category(text)

    def _refresh_category_tabs(self):
        """页签：全部 + 库里用过的标签。

        不砍数量——先按当前宽度能摆几个就摆几个，摆不下的收进「更多」下拉，
        窗口拉宽了下拉里的又会自己回到行上。
        """
        self._cat_all = ["", *self.store.label_list()]
        self._cat_sig_width = self.listbar.width()
        self._rebuild_cat_tabs()

    def _chip_width(self, name: str) -> int:
        btn = self._cat_buttons.get(name)
        if btn is not None:
            return btn.sizeHint().width() + 2
        # 还没建过的标签先量一下：用字体度量 + QSS 里的左右内边距
        fm = QFontMetrics(self.font())
        return fm.horizontalAdvance(name or "全部") + 22

    def _cat_budget(self) -> int:
        """分类那一排能用多宽：整条减去左边的文件夹、＋/⚙、右边的筛选与未读。"""
        lbar = self.listbar.layout()
        fixed = 0
        for w in (self.btn_folder, self.btn_cat_add, self.btn_cat_rule,
                  self.btn_filter, self.filter_badge, self.unread_label, self.btn_all_read):
            if w is None or w.isHidden():
                continue
            fixed += w.sizeHint().width() + lbar.spacing()
        box = self.listbar.contentsMargins()
        total = self.listbar.width() - fixed - box.left() - box.right()
        return max(120, total - 10)

    def _rebuild_cat_tabs(self):
        while self.cat_lay.count():
            item = self.cat_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._cat_buttons = {}
        self._cat_more = None
        self._cat_rest = []
        names = getattr(self, "_cat_all", ["", *self.store.label_list()])
        budget = self._cat_budget()
        over = []
        used = 0
        for name in names:
            if over:
                over.append(name)
                continue
            w = self._chip_width(name)
            # 还要给「更多」留个位置
            reserve = 74 if len(names) > len(self._cat_buttons) + 1 else 0
            if used + w + reserve > budget and name != "":
                over.append(name)
                continue
            used += w
            btn = QToolButton()
            btn.setObjectName("catChip")
            btn.setText(name or "全部")
            btn.setCheckable(True)
            btn.setChecked((name or "") == self.category_label)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, n=name: self._set_category(n))
            self.cat_lay.addWidget(btn)
            self._cat_buttons[name] = btn
            used = max(used, self._cat_buttons[name].sizeHint().width() + 2)
        if over:
            more = QToolButton()
            more.setObjectName("listChip")
            more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            more.setCursor(Qt.CursorShape.PointingHandCursor)
            menu = QMenu(more)
            for name in over:
                act = menu.addAction(name)
                act.setCheckable(True)
                act.setChecked(name == self.category_label)
                act.triggered.connect(lambda _=False, n=name: self._set_category(n))
            more.setMenu(menu)
            more.setText(self.category_label if self.category_label in over
                         else f"更多 {len(over)}")
            self.cat_lay.addWidget(more)
            self._cat_more = more
            self._cat_rest = over

    def eventFilter(self, obj, ev):  # noqa: N802
        """两件事：顶上那几条「标题条」按住能拖窗口；分类页签按宽度重摆。

        注意这里只能有一份 eventFilter —— 同一个类里后面的定义会把前面的整个盖掉，
        盖掉以后顶部拖动带就彻底不响应了（表现为「标题栏拖不动窗口」）。
        """
        # 顶部 8px 拖拽带 + 侧栏品牌区 / 中栏顶栏 / 读信区头部：按住挪窗口，双击最大化
        if obj is getattr(self, "dragstrip", None) or obj in (
                getattr(self, "side_head", None),
                getattr(self, "center_toolbar", None),
                getattr(self, "reader_head", None)):
            t = ev.type()
            if t == QEvent.Type.MouseButtonPress and ev.button() == Qt.MouseButton.LeftButton:
                gp = ev.globalPosition().toPoint()
                self.begin_move(gp)
                self._drag_off = gp - self.geometry().topLeft()
                self._drag_on = True
                return True
            if t == QEvent.Type.MouseMove and getattr(self, "_drag_on", False):
                self.move(ev.globalPosition().toPoint() - self._drag_off)
                return True
            if t == QEvent.Type.MouseButtonRelease and getattr(self, "_drag_on", False):
                self._drag_on = False
                return True
            if t == QEvent.Type.MouseButtonDblClick and ev.button() == Qt.MouseButton.LeftButton:
                self.toggle_max_restore()
                return True
        if obj is getattr(self, "listbar", None) and ev.type() == QEvent.Type.Resize:
            if getattr(self, "_cat_busy", False):
                return super().eventFilter(obj, ev)
            self._cat_busy = True
            QTimer.singleShot(0, self._rebalance_cat_tabs)
        return super().eventFilter(obj, ev)

    def _rebalance_cat_tabs(self):
        try:
            names = getattr(self, "_cat_all", None)
            if names is None:
                return
            budget = self._cat_budget()
            if abs(budget - getattr(self, "_cat_last_budget", -1)) < 12:
                return
            self._cat_last_budget = budget
            self._rebuild_cat_tabs()
        finally:
            self._cat_busy = False

    def _fill_folder_menu(self):
        """文件夹下拉：当前邮箱的各个文件夹（没选中邮箱时给「所有邮件」这类汇总视图）。"""
        self.folder_menu.clear()
        if self.current_account_id or self.current_folder_id:
            acc_id = self.current_account_id
            if acc_id is None and self.current_folder_id:
                folder = self.store.folder(self.current_folder_id)
                acc_id = folder["account_id"] if folder else None
            rows = self.store.folders(int(acc_id)) if acc_id else []
            order = {r: i for i, r in enumerate(ROLE_ORDER)}
            rows = sorted(rows, key=lambda r: (order.get(r["role"], 99), r["display"] or r["name"]))
            for row in rows:
                if is_hidden_folder(row["name"]):
                    continue
                name = row["display"] or row["name"]
                act = self.folder_menu.addAction(name)
                act.setCheckable(True)
                act.setChecked(int(row["id"]) == int(self.current_folder_id or 0))
                act.triggered.connect(lambda _=False, fid=int(row["id"]): self.open_folder(fid))
        else:
            for key, label, _fn in VIEWS:
                act = self.folder_menu.addAction(label)
                act.setCheckable(True)
                act.setChecked(key == self.current_view)
                act.triggered.connect(lambda _=False, k=key: self._select_view(k))

    def open_folder(self, folder_id: int):
        """从下拉里直接切文件夹（侧栏跟着选中）。"""
        self.focus_query = ""
        self.focus_label = ""
        self.current_view = None
        self.current_account_id = None
        self.current_folder_id = int(folder_id)
        self.current_message_id = None
        self._rendered_id = None
        item = self._find_folder_item(int(folder_id))
        if item is not None:
            self.tree.blockSignals(True)
            self.tree.setCurrentItem(item)
            self.tree.blockSignals(False)
        self.reload_messages()

    def _folder_button_text(self) -> str:
        """按钮只写文件夹名，箭头交给 QSS 的 menu-indicator 画（文字里的 ▾ 会歪）。"""
        if self.current_folder_id:
            folder = self.store.folder(self.current_folder_id)
            if folder is not None:
                name = folder["display"] or folder["name"]
                return name
        if self.current_view and str(self.current_view).startswith("label:"):
            # 侧栏「标签」行：按钮上写「标签 · 订阅」
            return "标签 · " + str(self.current_view)[len("label:"):]
        for key, label, _fn in VIEWS:
            if key == self.current_view:
                return label
        return "文件夹"

    def _scope_title(self) -> str:
        base = self._scope_title_base()
        if self.focus_label:
            return f"{base} · 聚合：{self.focus_label}"
        return base

    def _scope_title_base(self) -> str:
        if self.current_folder_id:
            folder = self.store.folder(self.current_folder_id)
            if folder is not None:
                acc = self.store.account(folder["account_id"])
                return f"{folder['display'] or folder['name']}" + (f" · {acc['email']}" if acc else "")
        if self.current_account_id:
            acc = self.store.account(self.current_account_id)
            if acc is not None:
                if self.current_view and str(self.current_view).startswith("label:"):
                    return f"标签 · {str(self.current_view)[len('label:'):]} · {acc['email']}"
                base = {k: label for k, label, _ in VIEWS}.get(self.current_view or "", "邮件")
                return f"{base} · {acc['email']}"
        if self.current_view and str(self.current_view).startswith("label:"):
            return "标签 · " + str(self.current_view)[len("label:"):]
        for key, label, _ in VIEWS:
            if key == self.current_view:
                return label
        return "邮件"

    # ------------------------------------------------------------ 聚合二级列表
    # 网易邮箱大师「体验聚合新方案」：聚合邮件作为二级列表展示，保持与主列表一样的
    # 使用体验。点聚合行 → 中间列换成这一组的全部邮件（同样两行、同样的头像和摘要），
    # 标题变成「XX 的所有邮件」，右侧只显示被点的那一封；← 回主列表。
    def _group_title_for(self, row: dict) -> str:
        """按会话聚合用主题，按发件人聚合用发件人名（跟网易那条标题一致）。"""
        if self.group_mode == "thread":
            subject = (row.get("subject") or "").strip()
            for pre in ("Re:", "RE:", "re:", "回复:", "答复:", "Fwd:", "FW:", "转发:"):
                while subject.startswith(pre):
                    subject = subject[len(pre):].strip()
            if subject:
                return f"{subject} 的所有邮件"
        name = (row.get("from_name") or "").strip() or (row.get("from_addr") or "").strip()
        return f"{name} 的所有邮件" if name else "这一组的所有邮件"

    def in_group_list(self) -> bool:
        return bool(self._group_open_ids)

    def _set_list_rows(self, rows: list[dict], keep_id: int | None = None):
        """刷列表并恢复选中，这段期间的选中变化不算「用户点了聚合行」。"""
        self._suppress_group_open = True
        try:
            self.list.set_rows(rows, keep_id=keep_id)
        finally:
            self._suppress_group_open = False

    def _side_slide_swap(self, fn, opening: bool = True):
        """侧栏展开/收起时做一次纵向过渡。

        QTreeWidget 自带的展开动画只有 100ms 上下，肉眼几乎就是一跳（实测展开后
        20ms 就到位）。这里换成自己的做法：先把侧栏当前样子抓成快照盖住，执行真正
        的收起/展开，再让快照顺着纵向滑走并淡出，新内容从快照底下露出来。快照层
        透明鼠标穿透，所以动画期间的点击照样落在树上。
        """
        tree = self.tree
        vp = tree.viewport()
        try:
            shot = vp.grab()
        except Exception:
            fn()
            return
        overlay = QLabel(vp)
        overlay.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        overlay.setStyleSheet("background: transparent;")
        overlay.setPixmap(shot)
        overlay.setGeometry(0, 0, vp.width(), vp.height())
        overlay.show()
        overlay.raise_()

        effect = QGraphicsOpacityEffect(overlay)
        overlay.setGraphicsEffect(effect)
        fn()                                    # 真正的展开/收起
        overlay.setGeometry(0, 0, vp.width(), vp.height())

        fade = QPropertyAnimation(effect, b"opacity", self)
        fade.setDuration(200)
        fade.setStartValue(1.0)
        fade.setEndValue(0.0)
        fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        slide = QPropertyAnimation(overlay, b"pos", self)
        slide.setDuration(200)
        slide.setStartValue(QPoint(0, 0))
        # 展开时快照往上滑走（像旧内容被顶上去），收起时往下滑走
        slide.setEndValue(QPoint(0, -18 if opening else 18))
        slide.setEasingCurve(QEasingCurve.Type.OutCubic)
        fade.finished.connect(overlay.deleteLater)
        fade.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)
        slide.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)

    def _list_slide_swap(self, fn, forward: bool = True):
        """列表换内容（主列表 ⇄ 聚合二级列表）时做一次过渡：

        旧列表先抓成快照盖着，切换完快照朝左滑走淡出；新列表再抓一张从右边滑进来
        淡入，「点开聚合行 → 二级列表弹出」这个过程才看得见。两张快照都是
        透明鼠标穿透的临时层，动画一结束就删，不影响选中行、滚动条和点击。
        """
        view = self.list
        vp = view.viewport()
        try:
            shot = vp.grab()
        except Exception:
            fn()
            return
        overlay = QLabel(vp)
        overlay.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        overlay.setStyleSheet("background: transparent;")
        overlay.setPixmap(shot)
        overlay.setGeometry(0, 0, vp.width(), vp.height())
        overlay.show()
        overlay.raise_()

        effect = QGraphicsOpacityEffect(overlay)
        overlay.setGraphicsEffect(effect)
        fn()                                    # 真正的数据切换
        overlay.setGeometry(0, 0, vp.width(), vp.height())

        # 新内容也抓一张，从反方向滑进来
        fresh = QLabel(vp)
        fresh.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        fresh.setStyleSheet("background: transparent;")
        try:
            fresh.setPixmap(vp.grab())
        except Exception:
            fresh.deleteLater()
            fresh = None
        if fresh is not None:
            fresh.setGeometry(0, 0, vp.width(), vp.height())
            fresh.show()
            fresh.raise_()
            fresh_effect = QGraphicsOpacityEffect(fresh)
            fresh.setGraphicsEffect(fresh_effect)

        dur = 220
        fade = QPropertyAnimation(effect, b"opacity", self)
        fade.setDuration(dur)
        fade.setStartValue(1.0)
        fade.setEndValue(0.0)
        fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        slide = QPropertyAnimation(overlay, b"pos", self)
        slide.setDuration(dur)
        slide.setStartValue(QPoint(0, 0))
        slide.setEndValue(QPoint(-30 if forward else 30, 0))
        slide.setEasingCurve(QEasingCurve.Type.OutCubic)
        fade.finished.connect(overlay.deleteLater)
        fade.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)
        slide.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)

        if fresh is not None:
            fin = QPropertyAnimation(fresh_effect, b"opacity", self)
            fin.setDuration(dur)
            fin.setStartValue(0.0)
            fin.setEndValue(1.0)
            fin.setEasingCurve(QEasingCurve.Type.OutCubic)
            run = QPropertyAnimation(fresh, b"pos", self)
            run.setDuration(dur)
            run.setStartValue(QPoint(30 if forward else -30, 0))
            run.setEndValue(QPoint(0, 0))
            run.setEasingCurve(QEasingCurve.Type.OutCubic)
            fin.finished.connect(fresh.deleteLater)
            fin.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)
            run.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)

    def open_group(self, row: dict, select_id: int | None = None) -> bool:
        """点聚合行：进二级列表。返回 True 表示已经接管这次点击。"""
        ids = [int(x) for x in (row.get("ids") or [row.get("id")])]
        if len(ids) < 2:
            return False
        self._group_open_ids = ids
        self._group_open_row = dict(row)
        self._group_open_title = self._group_title_for(row)
        self._group_old_first = False
        self.btn_back.show()
        self.btn_group_order.show()
        self.btn_group_more.show()
        self.listbar.hide()
        self._list_slide_swap(lambda: self.reload_group_list(keep_id=select_id, select_first=True))
        self.set_status(f"{self._group_open_title} · {len(ids)} 封")
        return True

    def _leave_group_silent(self):
        """只把界面状态退回主列表，不重新取数据。"""
        self._group_open_ids = []
        self._group_open_title = ""
        self._group_old_first = False
        self.btn_back.hide()
        self.btn_group_order.hide()
        self.btn_group_more.hide()
        self.listbar.show()

    def close_group(self):
        """← 返回主列表，并且把刚才那个聚合行重新选中。"""
        back_id = int((self._group_open_row or {}).get("id") or 0)
        self._leave_group_silent()
        self._group_open_row = None
        self._list_slide_swap(lambda: self.reload_messages(keep_id=back_id or None), forward=False)

    def reload_group_list(self, keep_id: int | None = None, select_first: bool = False):
        """二级列表的填充：跟主列表同一套行渲染，只是数据来源是这一组的 ids。"""
        rows: list[dict] = []
        for mid in self._group_open_ids:
            item = self.store.message(int(mid))
            if item:
                rows.append(dict(item))
        rows.sort(key=lambda r: int(r.get("date_ts") or 0), reverse=not self._group_old_first)
        self.list.set_show_account(False)
        target = keep_id
        if target is None and select_first and rows:
            target = int(rows[0]["id"])
        self._set_list_rows(rows, keep_id=target)
        if select_first and rows and self.list.currentIndex().row() < 0:
            self.list.setCurrentIndex(self.list.model_.index(0, 0))
        self.list_title.setText(self._group_open_title)
        self.list_sub.setText(f"{len(rows)} 封")
        unseen = sum(1 for r in rows if not int(r.get("seen") or 0))
        self.unread_label.setText(f"{unseen} 封未读" if unseen else "")
        self.btn_group_order.setText("旧到新" if not self._group_old_first else "新到旧")

    def _toggle_group_order(self):
        if not self._group_open_ids:
            return
        self._group_old_first = not self._group_old_first
        self.reload_group_list(keep_id=self.current_message_id)
        self.set_status("这一组改成" + ("旧的在上" if self._group_old_first else "新的在上"))

    def _popup_group_more(self):
        """⋯ 就地弹出这一组的批量操作菜单。"""
        self._fill_group_more()
        self.group_more_menu.exec(
            self.btn_group_more.mapToGlobal(self.btn_group_more.rect().bottomLeft()))

    def _fill_group_more(self):
        menu = self.group_more_menu
        menu.clear()
        n = len(self._group_open_ids)
        menu.addAction(f"全部标为已读（{n} 封）", lambda *_: self._group_mark_all_seen())
        menu.addAction(f"删除这一组（{n} 封）…", lambda *_: self.delete_group_current())
        menu.addSeparator()
        menu.addAction("返回主列表", lambda *_: self.close_group())

    def _group_mark_all_seen(self):
        if not self._group_open_ids:
            return
        n = 0
        for mid in list(self._group_open_ids):
            item = self.store.message(int(mid))
            if item is not None and not int(item["seen"] or 0):
                self.store.set_seen(int(mid), True)
                n += 1
        self.reload_group_list(keep_id=self.current_message_id)
        self.reload_sidebar_counts_only()
        self.set_status(f"这一组已标 {n} 封为已读")

    # 列表一次最多显示这么多行
    LIST_LIMIT = 800
    # 聚合模式下先从库里取这么多封再折叠，折叠完才按 LIST_LIMIT 截断
    GROUP_FETCH_LIMIT = 6000

    def _load_rows(self) -> tuple[list[dict], int]:
        """取当前视图的行 + 范围内的封数。

        聚合必须先取全、再折叠、最后截断。反过来（先按 800 截断再折叠）会让
        高频发件人占满整批：「常用收件箱」最新 800 封里有 777 封来自同一个
        发件人，折叠后只剩 15 组，用户看到的就是「15 条」。
        """
        limit = self.LIST_LIMIT if self.group_mode == "none" else self.GROUP_FETCH_LIMIT
        rows = self.store.query_messages(
            view=self.current_view, folder_id=self.current_folder_id,
            account_id=self.current_account_id, search=self._search_text(), limit=limit,
        )
        total = len(rows)
        if self.group_mode == "none":
            return rows, total
        rows = self._apply_group(rows)
        return rows[: self.LIST_LIMIT], total

    def _set_list_sub(self, rows: list[dict], total: int):
        if not rows:
            self.list_sub.setText("")
            return
        if self.group_mode == "none":
            text = f"{len(rows)} 封"
            if total > len(rows):
                text += f" · 共 {total} 封"
        else:
            # 聚合行数不等于邮件数，两个都写出来，省的以为丢信
            text = f"{len(rows)} 组 · {total} 封"
            if total >= self.GROUP_FETCH_LIMIT:
                text += " · 仅统计最新部分"
        self.list_sub.setText(text)

    def reload_messages(self, keep_id: int | None = None):
        # 换范围（文件夹 / 账户 / 视图 / 搜索 / 收信）就退回主列表，
        # 免得二级列表还挂在上一次那一组上。二级列表自己刷新不走这里。
        if self._group_open_ids:
            self._leave_group_silent()
            self._group_open_row = None
        rows, total = self._load_rows()
        self.list.set_show_account(self.current_folder_id is None and self.current_account_id is None)
        self._set_list_rows(rows, keep_id=keep_id if keep_id is not None else self.current_message_id)
        self.list_title.setText(self._scope_title())
        self._set_list_sub(rows, total)
        self._refresh_listbar(rows)
        if not rows:
            self.reader.show_mail(None)
            self.subject_label.setText("这里没有邮件")
            self.meta_label.setText("")
            self._set_reader_enabled(False)
            self.attach_box.hide()
            self.btn_cloud.hide()
        self._update_counts()

    def _refresh_listbar(self, rows: list[dict]):
        """同步操作条：文件夹名、未读数、分类页签（标签变了才重建，避免每次刷新都抖）。"""
        self.btn_folder.setText(self._folder_button_text())
        unseen = sum(1 for r in rows if not int(r.get("seen") or 0))
        self.unread_label.setText(f"{unseen} 封未读" if unseen else "")
        try:
            labels = self.store.label_list()
        except Exception:
            labels = []
        sig = tuple(labels)
        if sig != getattr(self, "_cat_sig", None):
            self._cat_sig = sig
            if self.category_label and self.category_label not in labels:
                self.category_label = ""
            self._refresh_category_tabs()

    def _sender_card(self) -> SenderCard:
        if getattr(self, "_card", None) is None:
            card = SenderCard(self.p, self)
            card.copy_requested.connect(self._card_copy)
            card.mail_requested.connect(self._card_mail)
            card.history_requested.connect(self._card_history)
            card.contact_requested.connect(self._card_contact)
            self._card = card
        return self._card

    def _on_avatar_hovered(self, row: dict, pos):
        card = self._sender_card()
        card.set_row(row)
        card.show_at(pos)
        self.list.card_visible = True

    def _on_avatar_left(self, *_):
        card = getattr(self, "_card", None)
        if card is not None:
            card.hide()
        self.list.card_visible = False

    def _card_copy(self, row: dict):
        QGuiApplication.clipboard().setText(row.get("from_addr") or "")
        self._on_avatar_left()
        self.set_status("发件人地址已复制")

    def _card_mail(self, row: dict):
        addr = row.get("from_addr") or ""
        self._on_avatar_left()
        if addr:
            self.compose(to=addr)

    def _card_history(self, row: dict):
        addr = row.get("from_addr") or ""
        self._on_avatar_left()
        if not addr:
            return
        self.search.setText(f'from:"{addr}"')
        self.focus_query = ""
        self.reload_messages()

    def _card_contact(self, row: dict):
        addr = (row.get("from_addr") or "").strip()
        name = (row.get("from_name") or "").strip()
        self._on_avatar_left()
        if not addr:
            return
        if self.store.has_contact(addr):
            self.set_status("这个地址已经在通讯录里了")
            return
        self.store.add_contact(addr, name)
        self.set_status(f"已把 {name or addr} 添加到本机通讯录")

    def _update_counts(self):
        unread = self.store.unread_total()
        total = self.store.count_messages("all")
        self.count_label.setText(f"全部邮箱 {total} 封（不含已删除）· 未读 {unread}")
        self.count_label.setToolTip(
            "所有账户所有文件夹的邮件总数，只扣掉「已删除」里的（垃圾邮件算在内）。\n"
            "中间列表右上角的「N 组 · M 封」是当前视图的数字："
            "聚合时 N 是折叠后的行数，M 是这批信件本身有多少封。")
        self._unread = unread
        self._update_tray_badge()
        # 窗口标题也挂上未读数，和侧栏角标 / 托盘 / 状态栏同一个口径（点已读立刻刷新）
        base = f"{APP_NAME_CN} {APP_NAME} {APP_VERSION}"
        self.setWindowTitle(f"({unread}) {base}" if unread else base)

    def _update_tray_badge(self):
        """托盘图标右下角叠未读数，tooltip 同步。"""
        if self.tray is None:
            return
        unread = getattr(self, "_unread", 0)
        self.tray.setIcon(badge_icon(unread))
        tips = f"{APP_NAME} {APP_VERSION} — 未读 {unread}"
        if self.sync_paused:
            tips += "（已暂停自动收信）"
        self.tray.setToolTip(tips)

    # ------------------------------------------------------------ 免开窗口的操作
    def toggle_sync_paused(self):
        """暂停 / 恢复自动收信（托盘常驻时用）。"""
        want = not self.sync_paused
        self.sync_paused = want
        self.store.set_setting("sync_paused", "1" if want else "0")
        if getattr(self, "act_pause", None) is not None:
            self.act_pause.setChecked(want)
        self._reset_auto_timer()
        self._update_tray_badge()
        if self.tray is not None:
            self.notify(
                APP_NAME,
                "已暂停自动收信，手动「收取全部」仍可用" if want else "已恢复自动收信",
                2500,
            )
        self.set_status("自动收信已暂停" if want else "自动收信已恢复")

    def mark_current_read(self):
        row = self.current_row or self.list.current_row()
        if not row:
            self.set_status("没有选中的邮件")
            return
        if not int(row.get("seen") or 0):
            self._mark_seen(row)
        for mid in (row.get("ids") or [row["id"]]):
            self.store.set_flags(mid, seen=1)
        self.reload_messages_quiet()
        self.set_status("已标为已读")

    def jump_mail(self, delta: int):
        model = self.list.model_
        if not model.rows:
            return
        current = self.list.currentIndex().row()
        if current < 0:
            current = 0
        target = max(0, min(len(model.rows) - 1, current + delta))
        self.list.setCurrentIndex(model.index(target, 0))
        self.list.scrollTo(model.index(target, 0))

    def archive_current(self):
        row = self.current_row
        if not row:
            return
        archive = self.store.folder_by_role(row["account_id"], "archive")
        if archive is None:
            self.set_status("这个账户没有归档文件夹")
            return
        self.store.move_message(row["id"], archive["id"])
        if int(row.get("uid") or 0) > 0:
            self._track(workers.submit(workers.server_action, self.store, row["id"], "move", archive["name"]))
        self.current_row = None
        self.current_message_id = None
        self._rendered_id = None
        self.store.refresh_counts()
        self.reload_messages()
        self.reload_sidebar()
        self.set_status("已归档")

    # ------------------------------------------------------------ 稍后处理
    def _show_snooze_menu(self, anchor):
        menu = QMenu(self)
        now = time.time()
        presets = [
            ("1 小时后", now + 3600),
            ("3 小时后", now + 3 * 3600),
            ("明天上午 9:00", self._next_morning(1)),
            ("下周一 9:00", self._next_morning(7)),
        ]
        for label, ts in presets:
            menu.addAction(self._action(label, lambda *_, t=ts: self.snooze_current(t)))
        if self.current_row and int(self.current_row.get("snooze_until") or 0) > now:
            menu.addSeparator()
            menu.addAction(self._action("取消稍后处理", lambda *_: self.snooze_current(0)))
        pos = anchor.mapToGlobal(anchor.rect().bottomLeft()) if anchor is not None else None
        if pos is not None:
            menu.exec(pos)
        else:
            menu.exec()

    @staticmethod
    def _next_morning(days: int) -> float:
        """days 天后的上午 9 点（days=1 → 明天 9 点）。"""
        stamp = time.localtime(time.time() + days * 86400)
        target = time.mktime((stamp.tm_year, stamp.tm_mon, stamp.tm_mday, 9, 0, 0, 0, 0, -1))
        return target

    def snooze_current(self, until_ts: float):
        row = self.current_row
        if not row:
            return
        ids = row.get("ids") or [row["id"]]
        for mid in ids:
            self.store.set_snooze(int(mid), int(until_ts))
        if until_ts <= 0:
            self.set_status("已取消稍后处理")
        else:
            self.set_status("已移到「稍后处理」：" + time.strftime("%m-%d %H:%M", time.localtime(until_ts)))
        self.current_row = None
        self.current_message_id = None
        self._rendered_id = None
        self.reader.show_mail(None)
        self.subject_label.setText("选择一封邮件")
        self.meta_label.setText("")
        self._set_reader_enabled(False)
        self.reload_messages()
        self.reload_sidebar()

    def _check_snooze(self):
        """到点的稍后邮件自动回到收件箱。"""
        due = self.store.due_snoozed()
        if not due:
            return
        self.store.clear_snooze(due)
        self.store.refresh_counts()
        self.reload_messages_quiet()
        self.reload_sidebar_counts_only()
        self.set_status(f"{len(due)} 封稍后处理的邮件已回到收件箱")
        if self.tray is not None:
            self.notify("稍后处理到点", f"{len(due)} 封邮件已回到收件箱", 3000)

    # ------------------------------------------------------------ 待办
    def _todo_before_seconds(self) -> int:
        """默认提前多少分钟提醒（跟着「系统设置 → 待办」里的值走）。"""
        try:
            return max(0, int(self.store.get_setting("todo_remind_before", "10") or 10)) * 60
        except ValueError:
            return 600

    def _time_presets(self) -> list[tuple[str, float]]:
        """定时待办 / 稍后处理共用的时间点；点击时按「提前 N 分钟」换算成待办时间。"""
        now = time.time()
        evening = time.mktime(time.localtime(now)[:3] + (18, 0, 0, 0, 0, -1))
        if evening <= now:
            evening = time.mktime(time.localtime(now + 86400)[:3] + (18, 0, 0, 0, 0, -1))
        return [
            ("1 小时后", now + 3600),
            ("3 小时后", now + 3 * 3600),
            ("今天 18:00", evening),
            ("明天上午 9:00", self._next_morning(1)),
            ("下周一 9:00", self._next_morning(7)),
        ]

    def set_todo_current(self, due_ts: float = 0):
        """标为待办：不进「稍后处理」隐藏，而是置顶 + 进「待办」；due_ts>0 就是定时待办。"""
        row = self.current_row
        if not row:
            return
        ids = row.get("ids") or [row["id"]]
        for mid in ids:
            self.store.set_todo(int(mid), int(due_ts or 0))
        if due_ts:
            remind_at = max(time.time() + 30, float(due_ts) - self._todo_before_seconds())
            self.set_status("已标为定时待办，到点在右下角提醒："
                            + time.strftime("%m-%d %H:%M", time.localtime(remind_at)))
        else:
            self.set_status("已标为待办（置顶显示，在「待办」里能看到）")
        self.reload_messages_quiet()
        self.reload_sidebar_counts_only()

    def clear_todo_current(self, done: bool = False):
        row = self.current_row
        if not row:
            return
        ids = row.get("ids") or [row["id"]]
        if done:
            self.store.finish_todo(ids)
            self.set_status("待办已完成")
        else:
            self.store.clear_todo(ids)
            self.set_status("已取消待办")
        self.reload_messages_quiet()
        self.reload_sidebar_counts_only()

    def _check_todo(self):
        """到点的定时待办：弹应用内提醒（每封一条，最多 3 条），提醒过就不再弹。"""
        due = self.store.due_todos()
        if not due:
            return
        self.store.clear_todo_due([r["id"] for r in due])
        for item in due[:3]:
            who = (item.get("from_name") or item.get("from_addr") or "").strip()
            title = "待办到点：" + (item.get("subject") or "（无主题）")
            self.notify(title, who, 5000)
        if len(due) > 3:
            self.set_status(f"还有 {len(due) - 3} 条定时待办也到点了，去「待办」里看")
        self.reload_messages_quiet()
        self.reload_sidebar_counts_only()

    def _show_todo_menu(self, anchor):
        menu = QMenu(self)
        menu.addAction(self._action("标为待办（置顶）", lambda *_: self.set_todo_current(0)))
        later = menu.addMenu("标为定时待办")
        for label, ts in self._time_presets():
            later.addAction(self._action(label, lambda *_, t=ts: self.set_todo_current(t)))
        menu.addSeparator()
        menu.addAction(self._action("自定义时间…", self._custom_todo_time))
        row = self.current_row or {}
        info = self.store.todo_of(int(row.get("id") or 0)) if row.get("id") else {}
        if int(info.get("todo") or 0) and not int(info.get("todo_done") or 0):
            menu.addSeparator()
            menu.addAction(self._action("标为已完成", lambda *_: self.clear_todo_current(True)))
            menu.addAction(self._action("取消待办", lambda *_: self.clear_todo_current(False)))
        pos = anchor.mapToGlobal(anchor.rect().bottomLeft()) if anchor is not None else None
        if pos is not None:
            menu.exec(pos)
        else:
            menu.exec()

    def _custom_todo_time(self):
        """自定义定时待办：填「2026-12-31 09:30」这种格式。"""
        default = time.strftime("%Y-%m-%d 09:00", time.localtime(time.time() + 86400))
        text, ok = QInputDialog.getText(self, "自定义待办时间",
                                        "什么时候提醒？（格式 2026-12-31 09:30）", text=default)
        text = (text or "").strip()
        if not ok or not text:
            return
        year = time.localtime().tm_year
        for fmt, need_year in (("%Y-%m-%d %H:%M", True), ("%Y/%m/%d %H:%M", True),
                               ("%m-%d %H:%M", False)):
            try:
                st = time.strptime(text if need_year else f"{year}-{text}", fmt)
            except ValueError:
                continue
            stamp = time.mktime((st.tm_year, st.tm_mon, st.tm_mday, st.tm_hour, st.tm_min,
                                 0, 0, 0, -1))
            if not need_year and stamp < time.time():
                stamp = time.mktime((st.tm_year + 1, st.tm_mon, st.tm_mday, st.tm_hour,
                                     st.tm_min, 0, 0, 0, -1))
            # 输入的这一刻就是「提醒时刻」，到期时间要往后加回提前量
            self.set_todo_current(stamp + self._todo_before_seconds())
            return
        QMessageBox.warning(self, "时间看不懂", "按 2026-12-31 09:30 这样填。")

    # ------------------------------------------------------------ 快速回复
    def quick_reply(self):
        row = self.current_row
        if not row:
            self.set_status("先选中一封邮件")
            return
        text = self.quick_edit.text().strip()
        if not text:
            self.quick_edit.setFocus()
            return
        subj = row.get("subject") or ""
        if not re.match(r"^(re|回复)\s*[:：]", subj, re.IGNORECASE):
            subj = "Re: " + subj
        draft = {
            "to": [row.get("from_addr") or ""],
            "cc": [],
            "subject": subj,
            "body_text": text,
            "body_html": f"<p>{text.replace(chr(10), '<br>')}</p>",
            "attachments": [],
            "in_reply_to": row.get("message_id") or "",
            "references": row.get("message_id") or "",
        }
        self.btn_quick.setEnabled(False)
        self.set_status("快速回复发送中…")
        task = workers.submit(workers.send_mail, self.store, row["account_id"], draft)
        self._track(task)
        task.signals.done.connect(self._on_quick_sent)
        task.signals.failed.connect(self._on_quick_fail)

    def _on_quick_sent(self, result: dict):
        self.btn_quick.setEnabled(True)
        self.quick_edit.clear()
        self.set_status(f"已快速回复 {result.get('to','')}")
        self.reload_messages_quiet()

    def _on_quick_fail(self, message: str):
        self.btn_quick.setEnabled(True)
        self.set_status("快速回复失败：" + message)

    # ------------------------------------------------------------ 右键菜单 / 对话框
    def _mail_context_menu(self, pos):
        index = self.list.indexAt(pos)
        row = self.list.model_.row_at(index)
        if not row:
            return
        self.list.setCurrentIndex(index)
        menu = self._build_mail_menu(row)
        menu.exec(self.list.viewport().mapToGlobal(pos))

    def _build_mail_menu(self, row: dict) -> QMenu:
        """列表右键菜单的内容（单独拆出来，冒烟和截图才好复用）。"""
        menu = QMenu(self)
        # 标为已读 / 标为未读 放最顶，两条都常驻（不按当前状态只留一条）
        menu.addAction(self._action("标为已读", lambda *_: self.mark_current_read()))
        menu.addAction(self._action("标为未读", lambda *_: self.mark_unread()))
        menu.addSeparator()
        menu.addAction(self._action("回复", lambda *_: self.reply(False)))
        menu.addAction(self._action("回复全部", lambda *_: self.reply(True)))
        menu.addAction(self._action("转发", lambda *_: self.forward()))
        menu.addAction(self._action("星标切换", lambda *_: self.toggle_star()))
        snooze = menu.addMenu("稍后处理")
        now = time.time()
        for label, ts in (("1 小时后", now + 3600), ("3 小时后", now + 3 * 3600),
                          ("明天上午 9:00", self._next_morning(1)), ("下周一 9:00", self._next_morning(7))):
            snooze.addAction(self._action(label, lambda *_, t=ts: self.snooze_current(t)))
        if int(row.get("snooze_until") or 0) > now:
            snooze.addAction(self._action("取消稍后处理", lambda *_: self.snooze_current(0)))
        # 待办：标了就置顶（跟网易邮箱大师的「标为待办（自动置顶）」同一套），能再给定个提醒时间
        todo_menu = menu.addMenu("待办")
        todo_info = self.store.todo_of(int(row["id"]))
        is_todo = int(todo_info.get("todo") or 0) and not int(todo_info.get("todo_done") or 0)
        todo_menu.addAction(self._action("✓ 已在待办里（置顶）" if is_todo else "标为待办（置顶）",
                                         lambda *_: self.set_todo_current(0)))
        timed = todo_menu.addMenu("标为定时待办")
        for label, ts in self._time_presets():
            timed.addAction(self._action(label, lambda *_, t=ts: self.set_todo_current(t)))
        timed.addSeparator()
        timed.addAction(self._action("自定义时间…", self._custom_todo_time))
        if is_todo:
            todo_menu.addSeparator()
            todo_menu.addAction(self._action("标为已完成", lambda *_: self.clear_todo_current(True)))
            todo_menu.addAction(self._action("取消待办", lambda *_: self.clear_todo_current(False)))
        todo_menu.addSeparator()
        if int(row.get("has_attachment") or 0):
            todo_menu.addAction(self._action("附上本邮件附件（存到本机，跟待办一起留着）",
                                             self.attach_files_to_todo))
        if self.store.todo_files_of(int(row["id"])):
            todo_menu.addAction(self._action("打开待办附件目录", self.open_todo_folder))
        menu.addAction(self._action("归档", lambda *_: self.archive_current()))
        menu.addAction(self._action("删除", lambda *_: self.delete_current()))
        if len(row.get("ids") or []) > 1:
            # 聚合行（按会话 / 按发件人）里右键删默认只删第一封，这里是「整组一起删」
            menu.addAction(self._action(f"删除聚合内所有（{len(row['ids'])} 封）",
                                        lambda *_: self.delete_group_current()))
        menu.addSeparator()
        # 标签：菜单里列出用过的标签，也能现建一个
        known_labels = self.store.label_list()
        label_menu = menu.addMenu("添加标签")
        mine = [x.strip() for x in (row.get("labels") or "").split(",") if x.strip()]
        for label in known_labels:
            mark = "✓ " if label in mine else ""
            label_menu.addAction(self._action(mark + label,
                                             lambda *_, l=label: self.toggle_label_current(l)))
        if known_labels:
            label_menu.addSeparator()
        label_menu.addAction(self._action("新建标签…", self._new_label_for_current))
        if mine:
            label_menu.addSeparator()
            label_menu.addAction(self._action("清空这封的标签", self._clear_labels_current))
        note_now = (self.store.note_of(int(row["id"])) or "").strip()
        menu.addAction(self._action("编辑备注…" if note_now else "添加备注…", self.edit_note_current))
        if self._attachment_names(row):
            menu.addAction(self._action("解压附件到…",
                                        lambda *_: self.pick_attachment_to_extract(self.btn_other)))
        # 自动打标签：网易邮箱大师的「自动为该发件人打标签 / 自动为特定主题关键词打标签」，
        # 落到本地就是一条「自动标签」规则，收信时自动套用（跟普通过滤规则共用一套引擎）
        addr_now = (row.get("from_addr") or "").strip() or (row.get("from_name") or "").strip()
        auto_by_sender = menu.addMenu("自动为该发件人打标签")
        for label in known_labels:
            done = self._auto_label_exists("发件人", addr_now, label)
            auto_by_sender.addAction(self._action(
                ("✓ " if done else "") + label,
                lambda *_, l=label: self.toggle_auto_label_rule("发件人", addr_now, l)))
        if known_labels:
            auto_by_sender.addSeparator()
        auto_by_sender.addAction(self._action("新建标签并设规则…",
                                              lambda *_: self._auto_label_new_label("发件人", addr_now)))
        if not addr_now:
            auto_by_sender.setEnabled(False)
            auto_by_sender.setToolTip("这封邮件没有发件人地址")

        auto_by_subject = menu.addMenu("自动为特定主题关键词打标签")
        for label in known_labels:
            done = self._auto_label_exists("关键词", row.get("subject") or "", label)
            auto_by_subject.addAction(self._action(("✓ " if done else "") + label,
                                                   lambda *_, l=label: self._auto_label_by_keyword(l)))
        if known_labels:
            auto_by_subject.addSeparator()
        auto_by_subject.addAction(self._action("按关键词新建规则…",
                                               lambda *_: self._auto_label_by_keyword("")))
        # 移动：同一个邮箱里的其它文件夹
        move_menu = menu.addMenu("移动到")
        for folder in self.store.folders(int(row["account_id"])):
            if int(folder["id"]) == int(row["folder_id"]):
                continue
            move_menu.addAction(self._action(folder["display"] or folder["name"],
                                            lambda *_, f=int(folder["id"]): self.move_current_to(f)))
        if move_menu.isEmpty():
            move_menu.setEnabled(False)
        export_menu = menu.addMenu("导出 / 分享")
        export_menu.addAction(self._action("保存长截图…", self.save_long_screenshot))
        export_menu.addAction(self._action("导出 PDF…", self.export_current_pdf))
        export_menu.addAction(self._action("打印…", self.print_current))
        export_menu.addAction(self._action("导出邮件（.eml）…", self.export_current_eml))
        cloud_menu = menu.addMenu("云附件（WebDAV）")
        cloud_menu.addAction(self._action("把全部附件传上去…", self.upload_all_cloud))
        cloud_menu.addAction(self._action("从云附件取回…", lambda *_: self.fetch_cloud_attachment()))
        cloud_menu.addAction(self._action("云附件空间…", self.show_cloud))
        menu.addAction(self._action("链接安全检查…", self.check_links_current))
        menu.addAction(self._action("把当前邮件转成过滤规则…", self.rule_from_current))
        low = "不重要" in [x.strip() for x in (row.get("labels") or "").split(",")]
        menu.addAction(self._action("取消「不重要」" if low else "标为不重要",
                                    lambda *_: self.toggle_label_current("不重要")))
        menu.addSeparator()
        menu.addAction(self._action(
            "原文" if (self._translation_html or self._translation) else "翻译邮件",
            lambda *_: self.translate_current()))
        menu.addSeparator()
        group = menu.addMenu("聚合")
        addr = (row.get("from_addr") or "").strip() or (row.get("from_name") or "").strip()
        if addr:
            group.addAction(self._action(f"聚合 {addr} 的所有邮件",
                                         lambda *_: self._focus_by_sender(addr)))
        group.addAction(self._action("聚合特定主题关键词的邮件…",
                                     lambda *_: self._focus_by_subject(row.get("subject") or "")))
        if self.focus_label:
            group.addSeparator()
            group.addAction(self._action("取消聚合筛选", lambda *_: self.clear_focus()))
        return menu

    # ------------------------------------------------------------ 标签 / 移动 / 打印
    def _apply_labels(self, row: dict, labels: list[str]):
        before = self._labels_of(row)
        self.store.set_labels(int(row["id"]), ",".join(labels))
        self.reload_messages_quiet()
        add = [x for x in labels if x not in before]
        drop = [x for x in before if x not in labels]
        if add or drop:
            self._push_labels([int(row["id"])], add=add, remove=drop)

    def _push_labels(self, msg_ids, add=(), remove=()):
        """标签写完本地再顺手推到服务器（Gmail 原生标签 / 自定义关键字）。

        服务器不吃（多数只认 ASCII 关键字）就把这次结果咽下去，只提示一句，
        以后这个账户不再反复重试——标签仍然留在本机，不影响使用。
        """
        ids = [int(x) for x in (msg_ids or []) if int(x or 0) > 0]
        add = [str(x).strip() for x in (add or []) if str(x).strip()]
        remove = [str(x).strip() for x in (remove or []) if str(x).strip()]
        if not ids or (not add and not remove):
            return None
        task = workers.submit(workers.push_labels_for_messages, self.store, ids,
                              add=add, remove=remove)
        self._track(task)

        def done(info):
            if not isinstance(info, dict):
                return
            # 成功不吭声（打标签本身已经有反馈）；只有这台服务器明确不吃标签时提一句
            if not info.get("pushed") and info.get("error"):
                self.set_status("标签留在了本机：这台服务器不接受标签同步")
        task.signals.done.connect(done)
        task.signals.failed.connect(lambda m: self.set_status("标签同步失败：" + str(m)))
        return task

    def _labels_of(self, row: dict) -> list[str]:
        """标签以库里的最新值为准：连点两次菜单时 current_row 还是旧快照。"""
        fresh = self.store.message(int(row["id"])) or row
        return [x.strip() for x in (dict(fresh).get("labels") or "").split(",") if x.strip()]

    def toggle_label_current(self, label: str):
        row = self.current_row
        if not row:
            return
        mine = self._labels_of(row)
        if label in mine:
            mine.remove(label)
        else:
            mine.append(label)
        self._apply_labels(row, mine)

    def _clear_labels_current(self):
        row = self.current_row
        if not row:
            return
        self._apply_labels(row, [])

    def _new_label_for_current(self):
        row = self.current_row
        if not row:
            return
        name, ok = QInputDialog.getText(self, "新建标签", "标签名：")
        name = (name or "").strip()
        if not ok or not name:
            return
        mine = self._labels_of(row)
        if name not in mine:
            mine.append(name)
        self._apply_labels(row, mine)

    # ------------------------------------------------------------ 自动打标签 / 一键转规则
    @staticmethod
    def _auto_label_name(kind: str, key: str, label: str) -> str:
        """自动标签规则统一叫这个名，右键菜单靠它认出「已经设过了」。"""
        return f"自动标签：{kind} {key} → {label}"

    def _auto_label_rules(self) -> list[dict]:
        return [r for r in self.store.rules()
                if str(r.get("name") or "").startswith("自动标签：")]

    def _auto_label_exists(self, kind: str, key: str, label: str) -> bool:
        if not (key or "").strip():
            return False
        name = self._auto_label_name(kind, (key or "").strip(), label)
        return any(str(r.get("name") or "") == name for r in self.store.rules())

    def toggle_auto_label_rule(self, kind: str, key: str, label: str):
        """建/删一条自动标签规则：点已勾选的再点一次就取消。"""
        key = (key or "").strip()
        if not key:
            return
        name = self._auto_label_name(kind, key, label)
        for rule in self.store.rules():
            if str(rule.get("name") or "") == name:
                self.store.delete_rule(int(rule["id"]))
                self.set_status(f"已取消自动标签：{kind}含「{key}」不再打「{label}」")
                return
        self.store.save_rule({
            "name": name,
            "enabled": 1,
            "priority": 100,
            "match_all": 1,
            "account_id": None,
            "conditions": [{"field": "from" if kind == "发件人" else "subject",
                            "op": "contains", "value": key}],
            "actions": [{"type": "label", "value": label}],
        })
        self.set_status(f"已设自动标签：{kind}含「{key}」→ 打「{label}」"
                        "（新邮件自动生效；要对老邮件补打就用「工具 → 过滤规则…」里的立即执行）")

    def _auto_label_new_label(self, kind: str, key: str):
        key = (key or "").strip()
        if not key:
            return
        name, ok = QInputDialog.getText(self, "新建标签", f"{kind}含「{key}」时要打的标签名：")
        name = (name or "").strip()
        if not ok or not name:
            return
        self.toggle_auto_label_rule(kind, key, name)

    def _auto_label_by_keyword(self, label: str = ""):
        """按主题关键词自动打标签：关键词 + 标签两下填完。"""
        key, ok = QInputDialog.getText(self, "自动打标签（主题关键词）",
                                       "主题里包含这个关键词，就自动打标签：")
        key = (key or "").strip()
        if not ok or not key:
            return
        if not label:
            labels = self.store.label_list()
            picked, ok = QInputDialog.getItem(
                self, "选标签", f"主题含「{key}」时打哪个标签：",
                list(labels) + ["＋ 新建标签…"], 0, False)
            if not ok:
                return
            if picked == "＋ 新建标签…":
                label, ok = QInputDialog.getText(self, "新建标签", "标签名：")
                label = (label or "").strip()
                if not ok or not label:
                    return
            else:
                label = picked
        self.toggle_auto_label_rule("关键词", key, label)

    def rule_from_current(self):
        """一键转规则：拿当前这封的发件人 + 标签开一个预填好的规则窗口。"""
        row = self.current_row
        if not row:
            return
        addr = (row.get("from_addr") or "").strip()
        if not addr:
            QMessageBox.information(self, "转不了", "这封邮件没有发件人地址，没法按发件人建规则。")
            return
        labels = self._labels_of(row)
        subject = (row.get("subject") or "").strip()
        draft = {
            "name": f"来自 {addr} 的邮件",
            "enabled": 1,
            "priority": 100,
            "match_all": 1,
            "account_id": int(row["account_id"]),
            "conditions": [{"field": "from", "op": "contains", "value": addr}],
            "actions": [{"type": "label", "value": labels[0] if labels else "重要"}],
        }
        dlg = RuleEditDialog(self.store, draft, self)
        dlg.setWindowTitle(f"把「{subject[:24] or '这封邮件'}」转成规则")
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.reload_sidebar_counts_only()
            self.set_status("规则已保存：之后来的邮件按规则自动处理（要对老邮件补跑见「工具 → 过滤规则」）")

    def move_current_to(self, folder_id: int):
        row = self.current_row
        if not row:
            return
        result = workers.move_message(self.store, int(row["id"]), int(folder_id))
        if not result.get("ok"):
            QMessageBox.warning(self, "移动失败", str(result.get("reason") or "未知原因"))
            return
        if result.get("queued"):
            self.set_status("已移动到本地，服务器这次没同步上，下次收信时补做")
        elif not result.get("server"):
            self.set_status("已移动到本地（这封没有服务器 UID，只改了本地位置）")
        else:
            self.set_status("已移动")
        self.reload_messages()
        self.reload_sidebar()

    def export_current_eml(self):
        row = self.current_row
        if not row:
            return
        subject = re.sub(r"[\\/:*?\"<>|]", "_", (row.get("subject") or "邮件").strip())[:60] or "邮件"
        path, _ = QFileDialog.getSaveFileName(self, "导出邮件", f"{subject}.eml",
                                             "邮件文件 (*.eml);;所有文件 (*)")
        if not path:
            return
        if not path.lower().endswith(".eml"):
            path += ".eml"
        task = workers.submit(workers.export_eml, self.store, int(row["id"]), path)
        self._track(task)
        self.set_status("正在导出邮件…")
        task.signals.done.connect(
            lambda r: self.set_status(f"已导出：{r.get('path','')}（{int(r.get('size') or 0) // 1024} KB"
                                      f"{'，原始报文' if r.get('raw') else '，本地重组'}）"))
        task.signals.failed.connect(lambda m: QMessageBox.warning(self, "导出失败", m))

    def print_current(self):
        row = self.current_row
        if not row:
            return
        try:
            from PyQt6.QtPrintSupport import QPrintDialog, QPrinter
        except Exception as exc:  # 打包时没带打印模块也别崩
            QMessageBox.warning(self, "打印不可用", f"打印模块加载失败：{exc}")
            return
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        dialog = QPrintDialog(printer, self)
        dialog.setWindowTitle("打印邮件")
        if not dialog.exec():
            return
        if hasattr(self.reader, "print_to"):
            if not self.reader.print_to(printer):
                QMessageBox.warning(self, "打印失败", "当前正文没法交给打印机。")
                return
        else:
            self.reader.document().print(printer)
        self.set_status("已发送到打印机")

    # ------------------------------------------------------------ 备注 / 朗读 / 导出 / 解压
    def edit_note_current(self, msg_id: int | None = None):
        """邮件备注：只存本地库，不写回服务器，也不改邮件本身。"""
        row = self.current_row
        if msg_id is None and not row:
            return
        mid = int(msg_id if msg_id is not None else row["id"])
        current = self.store.note_of(mid)
        text, ok = QInputDialog.getMultiLineText(
            self, "邮件备注",
            "备注只保存在本机（不会写到服务器，也不影响这封邮件）：\n留空保存就是删掉备注。",
            current,
        )
        if not ok:
            return
        value = self.store.set_note(mid, text)
        if row and int(row["id"]) == mid:
            row["note"] = value
            self.current_row["note"] = value
            self._update_note_btn(row)
        self.reload_messages_quiet()
        self.set_status("备注已保存" if value else "备注已清空")

    def _update_note_btn(self, row: dict | None):
        btn = getattr(self, "note_btn", None)
        if btn is None:
            return
        note = ((row or {}).get("note") or "").strip()
        parts: list[str] = []
        if note:
            one = note.replace("\n", "  ")
            parts.append("✎ 备注：" + (one if len(one) <= 50 else one[:50] + "…"))
        if row and row.get("id"):
            files = self.store.todo_files_of(int(row["id"]))
            if files:
                parts.append(f"📎 待办附件 {len(files)} 个")
        # 没有备注就整条收起来：加备注的入口已经是这一行的「备注…」，不必再挂一条空条占地方
        btn.setVisible(bool(parts))
        btn.setText("   ·   ".join(parts) if parts else "＋ 添加备注")
        btn.setToolTip("点一下改备注；待办附件在右键「待办 → 打开待办附件目录」里" if parts
                       else "备注只存在本机数据库里，不会写到服务器，也不会改这封邮件")

    def _popup_under(self, anchor, menu: QMenu):
        """把菜单贴在按钮右下方弹出：右缘对齐按钮右缘，别横跨到中间那一栏去。"""
        if anchor is not None:
            right_bottom = anchor.mapToGlobal(anchor.rect().bottomRight())
            menu.exec(QPoint(right_bottom.x() - menu.sizeHint().width(), right_bottom.y() + 2))
        else:
            menu.exec(self.mapToGlobal(self.rect().center()))

    def _show_snooze_menu(self, anchor):
        self._popup_under(anchor, self._snooze_menu())

    def _show_todo_menu(self, anchor):
        self._popup_under(anchor, self._todo_menu())

    def _show_reader_other(self, anchor):
        """阅读区「其他」：只有不常用的那几项（回复/转发/已读/稍后处理/待办/备注已经在行内了）。"""
        self._popup_under(anchor, self._reader_other_menu())

    def _snooze_menu(self) -> QMenu:
        """稍后处理的时间点：1 小时后 / 3 小时后 / 明天上午 / 下周一。"""
        row = self.current_row or {}
        menu = QMenu(self)
        for label, ts in self._snooze_presets():
            menu.addAction(self._action(label, lambda *_, t=ts: self.snooze_current(t)))
        if int(row.get("snooze_until") or 0) > time.time():
            menu.addSeparator()
            menu.addAction(self._action("取消稍后处理", lambda *_: self.snooze_current(0)))
        return menu

    def _todo_menu(self) -> QMenu:
        """待办：置顶 / 定时间 / 标完成 / 取消。"""
        row = self.current_row or {}
        menu = QMenu(self)
        menu.addAction(self._action("标为待办（置顶）", lambda *_: self.set_todo_current(0)))
        for label, ts in self._time_presets():
            menu.addAction(self._action(label, lambda *_, t=ts: self.set_todo_current(t)))
        menu.addAction(self._action("自定义时间…", self._custom_todo_time))
        info = self.store.todo_of(int(row.get("id") or 0)) if row.get("id") else {}
        if int(info.get("todo") or 0) and not int(info.get("todo_done") or 0):
            menu.addSeparator()
            menu.addAction(self._action("标为已完成", lambda *_: self.clear_todo_current(True)))
            menu.addAction(self._action("取消待办", lambda *_: self.clear_todo_current(False)))
        return menu

    def _reader_other_menu(self) -> QMenu:
        """「其他 ▾」的菜单；截图脚本也用这一份。"""
        row = self.current_row or {}
        menu = QMenu(self)
        other = menu
        other.addAction(self._action("标为未读", self.mark_unread))
        other.addAction(self._action("归档", self.archive_current))
        other.addAction(self._action("删除", self.delete_current))
        if len(row.get("ids") or []) > 1:
            other.addAction(self._action(f"删除聚合内所有（{len(row['ids'])} 封）",
                                         self.delete_group_current))
        if row and self._attachment_names(row):
            other.addAction(self._action("解压附件到…", lambda: self.pick_attachment_to_extract(
                getattr(self, "btn_other", None))))
        other.addAction(self._action("检测本封里的链接", self.check_links_current))
        return menu

    def _snooze_presets(self) -> list[tuple[str, float]]:
        now = time.time()
        return [("1 小时后", now + 3600), ("3 小时后", now + 3 * 3600),
                ("明天上午 9:00", self._next_morning(1)), ("下周一 9:00", self._next_morning(7))]

    # ------------------------------------------------------------ 朗读
    def toggle_speak(self):
        if self._speak is not None:
            self.stop_speak()
            return
        self.speak_current()

    def speak_current(self):
        row = self.current_row
        if not row:
            return
        body = row.get("body_text") or ""
        if not body.strip():
            body = re.sub(r"<[^>]+>", " ", row.get("body_html") or "")
        if not body.strip():
            body = row.get("snippet") or ""
        text = tts.speak_text(row.get("subject") or "",
                              (row.get("from_addr") or "").strip() or (row.get("from_name") or ""),
                              body)
        try:
            proc, path = tts.speak(text)
        except Exception as exc:
            QMessageBox.warning(self, "朗读不可用", f"系统朗读组件启动失败：{exc}")
            return
        self._speak = (proc, path)
        self._update_speak_btn()
        self._speak_started = time.time()
        self._speak_timer.start()
        self.set_status("正在朗读…（点「停止朗读」可随时中断）")

    def _poll_speak(self):
        """盯着朗读子进程：念完自动复位按钮。

        以前没有这一步，念完以后 _speak 还留着，按钮一直是「■」，
        用户再点一次反而变成「停止」，看着就像朗读没反应。
        """
        if self._speak is None:
            self._speak_timer.stop()
            return
        proc, _path = self._speak
        if proc.poll() is None:
            return
        code = int(proc.returncode or 0)
        tts.stop(proc, _path)
        self._speak = None
        self._speak_timer.stop()
        self._update_speak_btn()
        lasted = time.time() - getattr(self, "_speak_started", 0)
        if code and lasted < 3:
            # 子进程刚起就退了：多半是系统朗读组件出错，别让用户以为「点了没反应」
            self.set_status(f"朗读没能出声（系统语音组件返回 {code}），到系统设置里检查一下语音包")
        else:
            self.set_status("朗读结束")

    def stop_speak(self):
        if self._speak is None:
            return
        proc, path = self._speak
        tts.stop(proc, path)
        self._speak = None
        self._speak_timer.stop()
        self._update_speak_btn()
        self.set_status("已停止朗读")

    def _body_is_light(self) -> bool:
        """当前正文到底是浅色还是暗色：强制值优先，否则看界面主题。"""
        if self.body_mode == "light":
            return True
        if self.body_mode == "dark":
            return False
        return (self.p.get("name") or "light") != "dark"

    def _update_body_btn(self):
        btn = getattr(self, "btn_body", None)
        if btn is None:
            return
        # 图标钮：现在亮底就画太阳（点了变暗），现在是暗底就画月亮
        btn.setText("☀" if self._body_is_light() else "☾")
        btn.setToolTip(
            "只改读信区的正文配色：现在是%s，点一下换%s；整个软件的亮暗主题不变"
            % ("白底黑字" if self._body_is_light() else "暗色",
               "暗色" if self._body_is_light() else "白底黑字"))

    def toggle_body_light(self):
        """读信正文在亮/暗之间切：只重画正文，不动界面、不动列表。"""
        want_light = not self._body_is_light()
        self.body_mode = "light" if want_light else "dark"
        self.store.set_setting("reader_body_mode", self.body_mode)
        self.reader.body_light = want_light
        self._update_body_btn()
        self._rerender_reader()
        self.set_status("读信正文已切成" + ("白底黑字" if want_light else "暗色") + "（只影响正文）")

    def _update_speak_btn(self):
        """「朗读」图标钮跟着状态走：正在读就变成方块（点了停）。"""
        btn = getattr(self, "btn_speak", None)
        if btn is None:
            return
        btn.setText("■" if self._speak is not None else "🔊")
        btn.setToolTip("停止朗读" if self._speak is not None
                       else "用系统语音把本封读出来（正文 + 主题 + 发件人）")

    # ------------------------------------------------------------ 长截图 / PDF
    def _export_document(self, palette: dict):
        row = self.current_row
        if not row:
            return None, None
        fresh = self.store.message(int(row["id"])) or row
        merged = dict(fresh)
        merged.update({"account_email": row.get("account_email") or self.current_row.get("account_email") or ""})
        doc = export.body_document(merged, merged.get("body_html") or "", merged.get("body_text") or "", palette)
        return merged, doc

    def save_long_screenshot(self):
        row, doc = self._export_document(self.p)
        if not row:
            self.set_status("先在列表里选一封邮件")
            return
        default = export.safe_file_name(row.get("subject") or "邮件") + "_长截图.png"
        path = export.ask_png_path(self, default)
        if not path:
            return
        try:
            export.save_png(doc, self.p, path, scale=2.0)
        except Exception as exc:
            QMessageBox.warning(self, "保存失败", str(exc))
            return
        size_kb = max(1, os.path.getsize(path) // 1024)
        self.set_status(f"长截图已保存：{path}（{size_kb} KB）")

    def export_current_pdf(self):
        row, _doc = self._export_document(self.p)
        if not row:
            self.set_status("先在列表里选一封邮件")
            return
        default = export.safe_file_name(row.get("subject") or "邮件") + ".pdf"
        path = export.ask_pdf_path(self, default)
        if not path:
            return
        try:
            # PDF 固定白底深字：暗黑主题下也打得出来、发得出去
            doc = export.body_document(row, row.get("body_html") or "", row.get("body_text") or "",
                                       export.light_palette())
            export.save_pdf(doc, path, title=row.get("subject") or "")
        except Exception as exc:
            QMessageBox.warning(self, "导出失败", str(exc))
            return
        size_kb = max(1, os.path.getsize(path) // 1024)
        self.set_status(f"PDF 已导出：{path}（{size_kb} KB）")

    # ------------------------------------------------------------ 附件解压 / 待办附件
    def pick_attachment_to_extract(self, anchor=None):
        row = self.current_row
        names = self._attachment_names(row or {})
        if not row or not names:
            return
        if len(names) == 1:
            self.extract_attachment(0)
            return
        menu = QMenu(self)
        for i, name in enumerate(names):
            menu.addAction(self._action(name, lambda *_, idx=i: self.extract_attachment(idx)))
        if anchor is not None:
            menu.exec(anchor.mapToGlobal(anchor.rect().bottomLeft()))
        else:
            menu.exec(self.mapToGlobal(self.rect().center()))

    def extract_attachment(self, index: int):
        row = self.current_row
        if not row:
            return
        names = self._attachment_names(row)
        name = names[index] if index < len(names) else "attachment.bin"
        if not re.search(r"\.(zip|tar|tar\.gz|tgz|tar\.bz2|tbz2|tar\.xz|txz)$", name, re.IGNORECASE):
            QMessageBox.information(self, "不能在线解压",
                                    f"「{name}」不是压缩包。\n支持 zip / tar / tar.gz；"
                                    "rar、7z 请先另存再用 7-Zip 打开。")
            return
        target = QFileDialog.getExistingDirectory(self, f"把「{name}」解压到哪个文件夹")
        if not target:
            return
        folder = self._attach_cache_dir(int(row["id"]))
        cache = os.path.join(folder, re.sub(r"[\\/:*?\"<>|]", "_", name) or f"attach{index}")
        task = workers.submit(workers.download_attachment, self.store, int(row["id"]), index, cache)
        self._track(task)
        self.set_status(f"正在取回 {name} …")
        task.signals.done.connect(
            lambda r, t=target, n=name: self._unzip_to(r.get("path") or cache, t, n))
        task.signals.failed.connect(lambda m: QMessageBox.warning(self, "取回附件失败", m))

    def _unzip_to(self, archive: str, target: str, name: str = ""):
        try:
            info = workers.unzip_archive(archive, target)
        except Exception as exc:
            QMessageBox.warning(self, "解压失败", str(exc))
            return
        self.set_status(f"已解压 {info['files']} 个文件到 {target}")
        self.notify(APP_NAME, f"{name or '附件'} 解压完成：{info['files']} 个文件", 3000, copy_text=target)

    def _todo_dir(self, msg_id: int) -> str:
        path = app_home() / "todo" / str(int(msg_id))
        path.mkdir(parents=True, exist_ok=True)
        return str(path)

    def attach_files_to_todo(self):
        """给待办条目附上这封邮件的附件（拉到本机 todo 目录，跟着待办走）。"""
        row = self.current_row
        if not row:
            QMessageBox.information(self, "先选一封邮件", "在列表里选一封带附件的邮件，再给它加待办附件。")
            return
        if not int(row.get("has_attachment") or 0):
            QMessageBox.information(self, "这封没有附件",
                                    "「待办添加附件」只能给带附件的邮件加：附件会拉到本机，跟待办一起留着。")
            return
        msg_id = int(row["id"])
        target = self._todo_dir(msg_id)
        task = workers.submit(workers.download_all_attachments, self.store, msg_id, target)
        self._track(task)
        self.set_status("正在把附件取回本机…")
        task.signals.progress.connect(self.set_status)

        def done(result):
            files = result.get("files") or []
            self.store.set_todo_files(msg_id, files)
            if not int(self.store.todo_of(msg_id).get("todo") or 0):
                self.store.set_todo(msg_id, 0, 0)   # 顺手标成待办（置顶）
            self._update_note_btn(self.current_row)
            self.reload_messages_quiet()
            self.set_status(f"待办附件已收好：{len(files)} 个 · {target}")
            self.notify(APP_NAME, f"已加进待办（{len(files)} 个附件）", 3000, copy_text=target)

        task.signals.done.connect(done)
        task.signals.failed.connect(lambda m: QMessageBox.warning(self, "加待办附件失败", m))

    def open_todo_folder(self):
        row = self.current_row
        if not row:
            return
        files = self.store.todo_files_of(int(row["id"]))
        if not files:
            self.set_status("这封还没有待办附件")
            return
        folder = self._todo_dir(int(row["id"]))
        from PyQt6.QtCore import QUrl
        from PyQt6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

    def open_todo_file(self, path: str):
        from PyQt6.QtCore import QUrl
        from PyQt6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    # ------------------------------------------------------------ 云附件 / 链接安全检查
    def upload_attachment_cloud(self, index: int):
        """把单个附件传到自己 WebDAV，传完把链接放进剪贴板。"""
        row = self.current_row
        if not row:
            return
        task = workers.submit(workers.upload_attachment_to_cloud, self.store, int(row["id"]), index)
        self._track(task)
        task.signals.progress.connect(self.set_status)
        task.signals.done.connect(self._on_cloud_uploaded)
        task.signals.failed.connect(self._on_cloud_failed)

    def upload_all_cloud(self):
        row = self.current_row
        if not row:
            return
        task = workers.submit(workers.upload_all_attachments_to_cloud, self.store, int(row["id"]))
        self._track(task)
        task.signals.progress.connect(self.set_status)
        task.signals.done.connect(self._on_cloud_uploaded)
        task.signals.failed.connect(self._on_cloud_failed)

    def _on_cloud_uploaded(self, result: dict):
        from PyQt6.QtWidgets import QApplication

        files = result.get("files") or ([result] if result.get("url") else [])
        links = [f.get("url") or "" for f in files if f.get("url")]
        if links:
            QApplication.clipboard().setText("\n".join(links))
            self.set_status(f"已上传 {len(links)} 个附件到你的 WebDAV，链接已复制到剪贴板")
        else:
            self.set_status("已上传到你的 WebDAV")

    def _on_cloud_failed(self, message: str):
        self.set_status(f"云附件失败：{message}")
        QMessageBox.warning(self, "云附件", message)

    # ------------------------------------------------------------ 大师空间用量（状态栏）
    def refresh_dav_usage(self, silent: bool = True):
        """静默查一次 WebDAV 空间，把「已用 / 总量」摆到状态栏；没配 WebDAV 就直接不显示。"""
        if not (self.store.get_setting("webdav_url", "") or "").strip():
            self.dav_label.setVisible(False)
            return
        self.dav_label.setVisible(True)
        if not silent:
            self.set_status("正在查大师空间用量…")
        task = workers.submit(workers.dav_quota, self.store)
        self._track(task)
        task.signals.done.connect(self._on_dav_usage)
        task.signals.failed.connect(lambda m: self._on_dav_usage_failed(m, silent))

    def _on_dav_usage(self, info: dict):
        used = fmt_size(int(info.get("used") or 0))
        total = fmt_size(int(info.get("total") or 0))
        self.dav_label.setText(f"大师空间 {used} / {total}")
        self.dav_label.setToolTip(f"WebDAV 已用 {used}，总量 {total}（点「工具 → 云附件空间」看明细）")

    def _on_dav_usage_failed(self, message: str, silent: bool):
        self.dav_label.setText("")
        self.dav_label.setVisible(False)
        if not silent:
            QMessageBox.warning(self, "查不到空间用量", message)

    # ------------------------------------------------------------ 自动备份（WebDAV）
    def _maybe_autobackup(self):
        """到点就把勾选的数据传一份上去；没开、没配、正在传都直接跳过，不打扰人。"""
        if self._autobackup_busy:
            return
        if not autobackup.due(self.store):
            return
        self._autobackup_busy = True
        task = workers.submit(autobackup.run_if_due, self.store)
        self._track(task)
        task.signals.done.connect(self._on_autobackup_done)
        task.signals.failed.connect(self._on_autobackup_failed)

    def _on_autobackup_done(self, info: dict):
        self._autobackup_busy = False
        if info.get("skipped"):
            return
        size = int(info.get("size") or 0)
        self.set_status(f"自动备份已上传 {fmt_size(size)}（云端只留最近 "
                        f"{autobackup.keep_of(self.store)} 份）")

    def _on_autobackup_failed(self, message: str):
        self._autobackup_busy = False
        # 自动备份失败不弹框（半夜弹窗更烦人），只在状态栏留一句说明
        self.set_status(f"自动备份没成功：{message}")
        self.store.set_setting("autobackup_last_error", f"{int(time.time())}|{message}")

    def fetch_cloud_attachment(self, name_hint: str = ""):
        """从自己的 WebDAV 取回附件原件：服务器上的附件过期、被删都不影响。"""
        row = self.current_row
        if not row:
            self.set_status("先选中一封邮件")
            return
        if not (self.store.get_setting("webdav_url", "") or "").strip():
            QMessageBox.information(self, "从云附件取回",
                                    "还没配 WebDAV。先到「系统设置 → WebDAV 同步」填服务器和账号。")
            return
        recs = [r for r in self.store.cloud_files(int(row["id"])) if r.get("remote")]
        if not recs:
            QMessageBox.information(self, "从云附件取回",
                                    "这封邮件的附件还没传到云端。\n"
                                    "先右键附件 →「上传到云附件（WebDAV）」存一份，"
                                    "以后服务器上附件过期了也能取回来。")
            return
        rec = recs[0]
        if len(recs) > 1:
            labels = [f"{r.get('name') or ''}（{fmt_size(int(r.get('size') or 0))}）" for r in recs]
            start = 0
            if name_hint:
                start = next((i for i, r in enumerate(recs) if r.get("name") == name_hint), 0)
            pick, ok = QInputDialog.getItem(self, "从云附件取回", "取回哪个文件：", labels, start, False)
            if not ok:
                return
            rec = recs[labels.index(pick)]
        from PyQt6.QtWidgets import QFileDialog

        target, _ = QFileDialog.getSaveFileName(self, "从云附件取回",
                                                rec.get("name") or "attachment.bin")
        if not target:
            return
        task = workers.submit(workers.fetch_cloud_file, self.store, int(rec["id"]), target)
        self._track(task)
        self.set_status("正在从云端取回…")
        task.signals.done.connect(lambda r: self.set_status(f"已从云端取回：{r.get('path', '')}"))
        task.signals.failed.connect(lambda m: QMessageBox.warning(self, "取回失败", m))

    def show_cloud(self):
        CloudFilesDialog(self.store, self).exec()

    def check_links_current(self):
        """检查当前这封邮件里的链接：先本地规则，配了 key 再查恶意站（VirusTotal）/是否被墙（BOCE）。"""
        row = self.current_row
        if not row:
            self.set_status("先选中一封邮件，再查里面的链接")
            return
        text = f"{row.get('body_html') or ''}\n{row.get('body_text') or ''}"
        rows = urlsafe.check_text(text, self.store)
        if not rows:
            self.set_status("这封邮件里没有可点的链接")
            return
        LinkCheckDialog(rows, self).exec()
        self.set_status(urlsafe.summarize(rows))

    # ------------------------------------------------------------ 最近查看
    def show_recent(self):
        dlg = RecentDialog(self.store, self)
        dlg.open_message.connect(self._open_message_by_id)
        dlg.exec()

    # ------------------------------------------------------------ 聚合到某个发件人 / 主题
    def _focus_by_sender(self, addr: str):
        addr = (addr or "").strip()
        if not addr:
            return
        self.focus_query = f'from:"{addr}"'
        self.focus_label = addr
        self.focus_mode = "sender"
        self.set_group_mode("sender")
        self.set_status(f"只显示来自 {addr} 的邮件（右键可取消聚合）")

    def _focus_by_subject(self, subject: str):
        keyword, ok = QInputDialog.getText(self, "聚合特定主题关键词",
                                           "主题里包含的关键词（同关键词的邮件合成一组）：",
                                           text=(subject or "").strip())
        keyword = (keyword or "").strip()
        if not ok or not keyword:
            return
        self.focus_query = f'subject:"{keyword}"'
        self.focus_label = f"主题含「{keyword}」"
        self.focus_mode = "thread"
        self.set_group_mode("thread")
        self.set_status(f"只显示主题含「{keyword}」的邮件（右键可取消聚合）")

    def clear_focus(self):
        if not (self.focus_label or self.focus_query):
            return
        self.focus_query = ""
        self.focus_label = ""
        self.focus_mode = ""
        self.reload_messages()
        self.set_status("已取消聚合筛选")

    def show_preferences(self):
        dlg = PreferencesDialog(self.store, self)
        # 直接把主窗口的整套样式表贴上去：靠父子继承时，滚动区里的标签会退回系统默认色（深底黑字）
        dlg.setStyleSheet(self.styleSheet())
        dlg.applied.connect(self._apply_preferences)
        dlg.exec()

    def oauth_clients(self):
        OAuthClientsDialog(self).exec()

    def _apply_preferences(self):
        self._reset_auto_timer()
        self.sync_paused = self.store.get_setting("sync_paused", "0") == "1"
        if getattr(self, "act_pause", None) is not None:
            self.act_pause.setChecked(self.sync_paused)
        self._update_tray_badge()
        want_variant = theme.normalize_variant(
            self.store.get_setting("theme_variant", theme.DEFAULT_VARIANT))
        if want_variant != self.variant:
            self.set_theme_variant(want_variant, persist=False)
        self.set_status("系统设置已保存")

    def show_attachments(self):
        dlg = AttachmentsDialog(self.store, self)
        dlg.open_message.connect(self._open_message_by_id)
        dlg.exec()

    def _open_message_by_id(self, msg_id: int):
        model = self.list.model_
        for i, row in enumerate(model.rows):
            if int(row.get("id") or 0) == int(msg_id):
                self.list.setCurrentIndex(model.index(i, 0))
                self.list.scrollTo(model.index(i, 0))
                return
        self.set_status("这封邮件不在当前列表里，先在侧栏选「所有邮件」再试")

    def show_shortcuts(self):
        ShortcutsDialog(self).exec()

    # ------------------------------------------------------------ 选中
    def on_mail_selected(self, row: dict):
        if not row:
            return
        # 主列表里点到「聚合行」：不在这里渲染，换成二级列表（网易邮箱大师的新方案）
        if (self._grouped_read() and not self._group_open_ids
                and not self._suppress_group_open and self.open_group(row)):
            return
        if self._rendered_id == int(row["id"]):
            self.current_row = row
            return
        self._rendered_id = int(row["id"])
        self.current_row = row
        self.current_message_id = int(row["id"])
        try:
            self.store.touch_viewed(int(row["id"]))   # 「最近查看的邮件」靠它
        except Exception:
            pass
        self.render_header(row)
        self._set_reader_enabled(True)
        was_unread = not int(row.get("seen") or 0)
        if was_unread:
            self._mark_seen(row)
        ids = self._thread_ids_for(row)
        self._translation = ""
        self._translation_html = ""
        self._translation_lang = ""
        self._load_cached_translation(row)
        self._sync_translate_btn()
        if self._grouped_read() and len(ids) > 1:
            self._thread_expanded = 0
            self._thread_loading = 0
            self._render_thread(ids)
            self.blocked = False
            self.btn_images.setVisible(False)
        else:
            html = row.get("body_html") or ""
            text = row.get("body_text") or ""
            if html or text:
                show_html = self._translation_html or html
                self.reader.allow_remote = self.auto_images()
                self.reader.show_mail(row, show_html, self._reader_text(html, text))
                self.blocked = bool(_IMG_RE.search(html))
                self.btn_images.setVisible(self.blocked and not self.reader.allow_remote)
            else:
                self.blocked = False
                self.btn_images.setVisible(False)
                self.reader.show_mail(row, loading=True)
                self._fetch_body(int(row["id"]))
            self._maybe_prefetch_attachments(row)
        if was_unread:
            self.reload_messages_quiet()
            self.reload_sidebar()

    def _grouped_read(self) -> bool:
        """列表按会话或按发件人聚合时，点聚合行要进二级列表而不是直接读一封。

        注意：阅读区不再把一整组折叠成一张长页（那是旧方案），改成中间列的二级列表，
        跟主列表一样点一封看一封。
        """
        return self.group_mode in ("thread", "sender")

    def _thread_ids_for(self, row: dict) -> list:
        """这一页要放哪几封：优先用分组自带的 ids；单封邮件右键「聚合」后
        列表已被限定成那一组，就把整组都算进来，才能出现「XX 的所有邮件」页。"""
        ids = [int(x) for x in (row.get("ids") or [row["id"]])]
        if self.focus_query and self._grouped_read():
            merged: list[int] = []
            for r in self.list.model_.rows:
                for mid in (r.get("ids") or [r["id"]]):
                    if int(mid) not in merged:
                        merged.append(int(mid))
            if len(merged) > len(ids):
                ids = merged
        return ids

    def _thread_rows(self, ids: list) -> list[dict]:
        rows = []
        for mid in ids:
            item = self.store.message(int(mid))
            if item:
                rows.append(dict(item))
        return rows

    def _thread_colors(self, rows: list[dict]) -> dict:
        colors = {}
        for row in rows:
            acc_id = int(row.get("account_id") or 0)
            if acc_id and acc_id not in colors:
                acc = self.store.account(acc_id)
                if acc is not None:
                    colors[acc_id] = acc["color"] or self.p["accent"]
        return colors

    def _reader_palette(self) -> dict:
        """读信区用的配色：开了「正文亮色/暗色」就连聚合页里程序自画的页头一起换，
        否则会出现白底上写着白字。"""
        if self.body_mode is None:
            return self.p
        return theme.resolve(self.body_mode, self.variant)

    def _render_thread(self, ids: list, expanded: int | None = None) -> int:
        """聚合阅读页：新的在上，第一封展开，其余折叠成一行，点一行换那封展开。"""
        rows = self._thread_rows(ids)
        if not rows:
            return 0
        if expanded is not None:
            self._thread_expanded = int(expanded)
        rp = self._reader_palette()
        title, html = threadview.build_thread_html(
            rp, rows, self._thread_expanded,
            colors=self._thread_colors(rows), loading_id=self._thread_loading,
        )
        self.reader.allow_remote = self.auto_images()
        # mixed=True：这一页的页头/详情卡/折叠行是程序按主题画的，只有正文才做暗色处理
        self.reader.show_mail({"subject": title}, html, mixed=True,
                              translation=self._translation, translation_lang=self._translation_lang)
        return len(rows)

    def _on_thread_link(self, link: str):
        """阅读区里点了折叠行 / 收起。"""
        kind, mid = threadview.parse_link(link)
        row = self.current_row or {}
        ids = row.get("ids") or []
        if not kind or not ids:
            return
        if kind == "hide":
            self._thread_expanded = 0
            self._render_thread(ids, expanded=0)
            return
        if self._thread_expanded == mid:
            # 再点已展开的那封就全收起，跟网易邮箱大师一致
            self._thread_expanded = 0
            self._render_thread(ids, expanded=0)
            return
        self._thread_expanded = mid
        item = self.store.message(mid)
        has_body = item is not None and bool(
            (item["body_html"] or "").strip() or (item["body_text"] or "").strip()
        )
        if item is not None and not int(item["seen"] or 0):
            self._mark_seen(dict(item))
        self._thread_loading = 0 if has_body else mid
        self._render_thread(ids, expanded=mid)
        if not has_body:
            self._fetch_thread_body(mid, ids)

    def _fetch_thread_body(self, mid: int, ids: list):
        """聚合页里展开到一封还没正文的邮件时，单独去服务器拉它。"""
        task = workers.submit(workers.fetch_body, self.store, mid)
        self._track(task)
        task.signals.progress.connect(self.set_status)

        def on_done(result: dict):
            self._thread_loading = 0
            if self._thread_expanded != mid:
                return
            self._render_thread(ids, expanded=mid)

        task.signals.done.connect(on_done)

    # ------------------------------------------------------------ 正文翻译
    def _load_cached_translation(self, row: dict):
        """同一封邮件读过译文就不再走网络：正文用同一个目标语言直接取缓存。"""
        text = translate.body_text_of(row)
        if not text:
            return
        lang = translate.pick_target(text)
        html = row.get("body_html") or ""
        if html.strip():
            cached_html = self.store.get_translation(int(row["id"]), f"{lang}:html")
            if cached_html:
                self._translation_html = cached_html
                self._translation = self.store.get_translation(int(row["id"]), lang) or ""
                self._translation_lang = translate.LANGS.get(lang, lang)
                return
        cached = self.store.get_translation(int(row["id"]), lang)
        if cached:
            self._translation = cached
            self._translation_lang = translate.LANGS.get(lang, lang)

    def _reader_text(self, html: str, text: str) -> str:
        """纯文本邮件没有 HTML 可「就地替换」，译文直接顶掉纯文本正文。

        netcup 这类纯文本通知信以前就是这里的问题：译文翻好了、状态栏也说
        「译文已显示在原位置」，但阅读区拿到的还是原文 text。
        """
        if (html or "").strip():
            return text
        return self._translation or text

    def _rerender_reader(self):
        row = self.current_row
        if not row:
            return
        ids = self._thread_ids_for(row)
        if self._grouped_read() and len(ids) > 1:
            self._render_thread(ids, expanded=self._thread_expanded)
            return
        html = row.get("body_html") or ""
        text = row.get("body_text") or ""
        if html or text:
            self.reader.show_mail(row, self._translation_html or html, self._reader_text(html, text))
            self.btn_images.setVisible(bool(self.blocked))
        else:
            self.reader.show_mail(row, loading=True)

    def _sync_translate_btn(self, translating: bool = False):
        """翻译钮只显示一个「译」字，状态靠高亮和提示走（图标钮里塞不下三个汉字）。"""
        btn = getattr(self, "btn_translate", None)
        if btn is None:
            return
        has = bool(self._translation_html or self._translation)
        if translating:
            btn.setChecked(False)
            btn.setToolTip("正在翻译…")
            return
        btn.setChecked(has)
        btn.setToolTip("点一下切回原文" if has else
                       "把正文译成中文（正文是中文就译成英文）：译文直接盖在原文的位置上，再点一次切回原文")

    def translate_current(self):
        """点「翻译」在原文上就地出译文，再点「原文」切回。译文按邮件缓存，第二次瞬间出来。"""
        row = self.current_row
        if not row:
            self.set_status("先选中一封邮件")
            return
        if self._translation_html or self._translation:
            self._translation = ""
            self._translation_html = ""
            self._translation_lang = ""
            self._sync_translate_btn()
            self._rerender_reader()
            self.set_status("已切回原文")
            return
        text = translate.body_text_of(row)
        if not text:
            self.set_status("这封邮件还没有正文，先打开它下载正文再翻译")
            return
        msg_id = int(row["id"])
        lang = translate.pick_target(text)
        html = row.get("body_html") or ""
        cached_html = self.store.get_translation(msg_id, f"{lang}:html") if html.strip() else ""
        cached = self.store.get_translation(msg_id, lang)
        if cached_html or cached:
            self._translation_html = cached_html
            self._translation = cached or ""
            self._translation_lang = translate.LANGS.get(lang, lang)
            self._sync_translate_btn()
            self._rerender_reader()
            self.set_status(f"译文已直接显示在原文位置 · 译成{self._translation_lang}（缓存）")
            return
        task = workers.submit(workers.translate_mail, self.store, msg_id, "")
        self._track(task)
        self._sync_translate_btn(translating=True)
        self.set_status(f"正在翻译成{translate.LANGS.get(lang, lang)}…")
        task.signals.progress.connect(self.set_status)

        def done(res):
            if self.current_message_id != msg_id:
                return
            self._translation_html = res.get("html") or ""
            self._translation = res.get("text") or ""
            self._translation_lang = translate.LANGS.get(res.get("lang") or lang, lang)
            self._sync_translate_btn()
            self._rerender_reader()
            self.set_status(f"译文已直接显示在原文位置 · 译成{self._translation_lang}（点「原文」切回）")

        def failed(message):
            self._sync_translate_btn()
            self.set_status("翻译失败：" + message)

        task.signals.done.connect(done)
        task.signals.failed.connect(failed)

    def render_header(self, row: dict):
        subject = row.get("subject") or "（无主题）"
        labels = [x for x in (row.get("labels") or "").split(",") if x]
        if labels:
            subject += "   " + " ".join(f"#{x}" for x in labels)
        self.subject_label.setText(subject)
        starred = int(row.get("flagged") or 0)
        self.btn_star.setText("♥" if starred else "♡")
        self.btn_star.setToolTip("取消星标" if starred else "加星标（变成红心）")
        # 红心用样式表里的动态属性控制颜色，不整块换 inline 样式（否则 hover/边框样式全丢）
        if self.btn_star.property("heart") != ("on" if starred else "off"):
            self.btn_star.setProperty("heart", "on" if starred else "off")
            self.btn_star.style().unpolish(self.btn_star)
            self.btn_star.style().polish(self.btn_star)
        meta = [
            f"{row.get('from_name') or ''} <{row.get('from_addr') or ''}>",
            fmt_full_date(int(row.get("date_ts") or 0)),
        ]
        if row.get("to_addrs"):
            meta.append("收件人 " + row["to_addrs"])
        if row.get("size"):
            meta.append(fmt_size(int(row["size"])))
        if row.get("account_email"):
            meta.append("来自 " + row["account_email"])
        self.meta_label.setText("   ·   ".join(x for x in meta if x))
        self._update_note_btn(row)
        self._render_attachments(row)

    def _render_attachments(self, row: dict):
        while self.attach_lay.count():
            item = self.attach_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        names = self._attachment_names(row)
        self.btn_cloud.setVisible(bool(names))
        if not names:
            self.attach_box.hide()
            return
        self.attach_box.show()
        for i, name in enumerate(names):
            btn = QPushButton(f"附件：{name}")
            btn.setObjectName("ghost")
            btn.setToolTip("点一下另存为；右键还有「解压到…」")
            btn.clicked.connect(lambda _=False, idx=i: self.save_attachment(idx))
            btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            btn.customContextMenuRequested.connect(
                lambda _pos, idx=i, b=btn: self._attach_menu(b, idx))
            self.attach_lay.addWidget(btn)
        self.attach_lay.addStretch(1)

    def _attach_menu(self, anchor, index: int):
        row = self.current_row
        if not row:
            return
        names = self._attachment_names(row)
        name = names[index] if index < len(names) else "附件"
        menu = QMenu(self)
        menu.addAction(self._action("另存为…", lambda *_: self.save_attachment(index)))
        menu.addAction(self._action("上传到云附件（WebDAV）…",
                                    lambda *_: self.upload_attachment_cloud(index)))
        menu.addAction(self._action("从云附件取回（服务器附件过期也能拿）…",
                                    lambda *_: self.fetch_cloud_attachment(name)))
        menu.addAction(self._action("解压到…", lambda *_: self.extract_attachment(index)))
        files = self.store.todo_files_of(int(row["id"]))
        if files:
            menu.addSeparator()
            menu.addAction(self._action("打开待办附件目录", self.open_todo_folder))
        menu.setToolTipsVisible(True)
        menu.exec(anchor.mapToGlobal(anchor.rect().bottomLeft()))

    @staticmethod
    def _attachment_names(row: dict) -> list[str]:
        text = row.get("attach_names") or ""
        if text:
            return [x for x in text.split("|") if x]
        count = int(row.get("has_attachment") or 0)
        return ["附件"] if count else []

    def _fetch_body(self, msg_id: int):
        task = workers.submit(workers.fetch_body, self.store, msg_id)
        self._track(task)
        task.signals.progress.connect(self.set_status)

        def on_done(result: dict):
            if self.current_message_id != msg_id:
                return
            fresh = self.store.message(msg_id)
            if fresh is None:
                return
            row = dict(fresh)
            row.update({
                "account_email": (self.current_row or {}).get("account_email", ""),
                "account_color": (self.current_row or {}).get("account_color", self.p["accent"]),
            })
            self.current_row = row
            self.render_header(row)
            self.reader.allow_remote = self.auto_images()
            self.reader.show_mail(row, row.get("body_html") or "", row.get("body_text") or "",
                                  translation=self._translation, translation_lang=self._translation_lang)
            self.blocked = bool(_IMG_RE.search(row.get("body_html") or ""))
            self.btn_images.setVisible(self.blocked)
            if result.get("attachments"):
                names = [a["filename"] for a in result["attachments"]]
                self.current_row["attach_names"] = "|".join(names)
                self._render_attachments(self.current_row)
            self.reload_messages_quiet()

        task.signals.done.connect(on_done)
        task.signals.failed.connect(lambda msg: self._on_body_fail(msg_id, msg))

    def _on_body_fail(self, msg_id: int, message: str):
        if self.current_message_id != msg_id:
            return
        self.set_status("正文下载失败：" + message)
        row = self.current_row or {}
        self.reader.show_mail(row, "<div style='color:#d93025'>正文下载失败：" + message + "</div>")

    def reload_messages_quiet(self):
        """只刷新列表里的状态（已读/星标），不打断阅读区。"""
        if self._group_open_ids:
            self.reload_group_list(keep_id=self.current_message_id)
            self._update_counts()
            self.reload_sidebar_counts_only()
            return
        rows, total = self._load_rows()
        self.list.set_show_account(self.current_folder_id is None and self.current_account_id is None)
        self._set_list_rows(rows, keep_id=self.current_message_id)
        self._set_list_sub(rows, total)
        self._update_counts()
        self.reload_sidebar_counts_only()

    def reload_sidebar_counts_only(self):
        """只刷数字、不重建树：聚合视图、账户、账户下的文件夹全都要跟着变。

        之前只遍历顶层、还漏了子项，所以在账户里的文件夹里标已读 / 删邮件之后，
        聚合视图和侧栏数字都不动——这就是「聚合视图不同步」的原因。
        """
        stats = self.store.folder_stats()
        unread_total = self.store.unread_total()
        pinned_ids = set(self.store.pinned_account_ids())

        def set_count(item: QTreeWidgetItem, n: int, star: bool = False):
            # 这一格只放常用 ★；未读数字放到 BADGE_ROLE，由 delegate 画成红胶囊
            item.setData(1, BADGE_ROLE, int(n or 0))
            item.setText(1, "★" if star else "")

        # 视图行：展开着的时候不挂总数（细分数字在各邮箱行里），收起来才挂
        def set_view_count(item: QTreeWidgetItem, key: str):
            n = 0 if item.isExpanded() else self.store.count_unread(key)
            set_count(item, n)
            self._style_count(item, n)

        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            data = item.data(0, Qt.ItemDataRole.UserRole)
            if not data:
                continue
            kind, value = data
            if kind == "all_group":
                # 「所有邮箱」一级行：收着挂总数，展开后撤掉
                item.setData(1, BADGE_ROLE, 0 if item.isExpanded() else int(unread_total))
                self._style_count(item, 0)
                for j in range(item.childCount()):
                    sub = item.child(j)
                    sdata = sub.data(0, Qt.ItemDataRole.UserRole)
                    if sdata and sdata[0] == "view":
                        set_view_count(sub, sdata[1])
            elif kind == "view":
                set_view_count(item, value)
            elif kind == "account":
                star = int(value) in pinned_ids
                # 展开着的账户行不挂角标（各文件夹行里有自己的数字）
                item.setData(0, BADGE_ROLE,
                             0 if item.isExpanded() else self.store.account_unread(int(value)))
                set_count(item, 0, star)
                self._style_count(item, 0)
                if star:
                    item.setForeground(1, QColor(self.p["accent"]))
                else:
                    item.setData(1, Qt.ItemDataRole.ForegroundRole, None)
                for j in range(item.childCount()):
                    child = item.child(j)
                    queue = [child]
                    while queue:
                        node = queue.pop()
                        cdata = node.data(0, Qt.ItemDataRole.UserRole)
                        if cdata and cdata[0] == "folder":
                            unread, _total = stats.get(int(cdata[1]), (0, 0))
                            set_count(node, unread)
                            self._style_count(node, unread)
                        queue.extend(node.child(k) for k in range(node.childCount()))
            elif kind == "folder":
                unread, _total = stats.get(int(value), (0, 0))
                set_count(item, unread)
                self._style_count(item, unread)
        self._update_counts()

    # ------------------------------------------------------------ 邮件动作
    def _mark_seen(self, row: dict, seen: bool = True):
        ids = row.get("ids") or [row["id"]]
        for mid in ids:
            self.store.set_flags(mid, seen=1 if seen else 0)
        if int(row.get("uid") or 0) > 0:
            action = "seen" if seen else "unseen"
            task = workers.submit(workers.server_action, self.store, row["id"], action)
            self._track(task)
        self.store.refresh_counts()
        self.reload_sidebar_counts_only()

    def mark_unread(self):
        if not self.current_row:
            return
        self._mark_seen(self.current_row, seen=False)
        self.reload_messages_quiet()
        self.set_status("已标为未读")

    def toggle_star(self):
        row = self.current_row
        if not row:
            return
        target = 0 if int(row.get("flagged") or 0) else 1
        self.store.set_flags(row["id"], flagged=target)
        row["flagged"] = target
        self.render_header(row)
        if int(row.get("uid") or 0) > 0:
            task = workers.submit(workers.server_action, self.store, row["id"], "flag" if target else "unflag")
            self._track(task)
        self.reload_messages_quiet()

    def delete_current(self):
        row = self.current_row
        if not row:
            return
        account_id = row["account_id"]
        trash = self.store.folder_by_role(account_id, "trash")
        # 同一封邮件在本地可能不止一条记录（老版本同步留下的副本），一起删，
        # 免得这头删了、那头还挂着一份
        for sid in self.store.sibling_ids(row["id"]):
            rec = self.store.message(sid)
            if rec is None:
                continue
            if trash is not None and int(rec["folder_id"]) != int(trash["id"]):
                self.store.move_message(sid, trash["id"])
                if int(rec["uid"] or 0) > 0:
                    task = workers.submit(workers.server_action, self.store, sid, "move", trash["name"])
                    self._track(task)
            else:
                folder = self.store.folder(rec["folder_id"])
                uid = int(rec["uid"] or 0)
                if folder is not None and uid > 0:
                    # 记墓碑：本地删掉的这封，下次收信不许再拉回来
                    self.store.add_deleted_uid(int(rec["account_id"]), folder["name"], uid)
                    self._track(workers.submit(workers.purge_message, self.store,
                                               int(rec["account_id"]), folder["name"], uid))
                self.store.delete_message(sid)
        self.set_status("已移到「已删除」" if (trash is not None and int(row["folder_id"]) != int(trash["id"]))
                        else ("已从服务器删除" if int(row.get("uid") or 0) > 0 else "已删除"))
        self.current_row = None
        self.current_message_id = None
        self._rendered_id = None
        self.store.refresh_counts()
        self.reload_messages()
        self.reload_sidebar()

    def delete_group_current(self):
        """聚合视图（按会话 / 按发件人）：删之前先问一句，确认后把这一组里的邮件全删掉。

        聚合行右键的「删除」只删第一封（跟网易邮箱大师一样），这里补一条整组删除：
        不在「已删除」里的连同服务器一起移到「已删除」，已经在「已删除」里的彻底删掉。
        """
        row = self.current_row
        if not row:
            return
        # 二级列表里 current_row 是单封，这一组的范围得从 _group_open_ids 拿
        ids = [int(x) for x in (self._group_open_ids or (row.get("ids") or [row["id"]]))]
        targets: list[int] = []
        # 同一封邮件在本地可能不止一条记录（老版本同步留下的副本），一起算进去
        for mid in ids:
            for sid in self.store.sibling_ids(mid):
                if sid not in targets:
                    targets.append(sid)
        if not targets:
            self.set_status("这一组里没有可删的邮件")
            return
        subject = (row.get("subject") or "").strip() or "（无主题）"
        if len(subject) > 40:
            subject = subject[:40] + "…"
        question = (f"删除这个聚合里的所有邮件？\n\n"
                    f"主题：{subject}\n"
                    f"一共 {len(targets)} 封\n\n"
                    f"· 不在「已删除」里的会连同服务器一起移到「已删除」\n"
                    f"· 已经在「已删除」里的会从服务器彻底删掉\n\n"
                    f"这一步不能撤销；只想删一封就用上面的「删除」。")
        if QMessageBox.question(self, "删除聚合内所有", question,
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            self.set_status("已取消")
            return
        moved = purged = 0
        self.set_status(f"正在删除这一组的 {len(targets)} 封…")
        trash_of: dict[int, dict | None] = {}
        to_move: dict[int, list[int]] = {}        # 目标文件夹 id（各账户的「已删除」）→ 邮件 id
        to_move_uids: dict[int, list[int]] = {}   # 原文件夹 id → 要搬到服务器的 uid
        to_purge: list[int] = []                  # 本地直接删掉的邮件 id
        purge_uids: dict[int, list[int]] = {}     # 原文件夹 id → 要彻底删掉的 uid
        for sid in targets:
            rec = self.store.message(sid)
            if rec is None:
                continue
            acc_id = int(rec["account_id"])
            if acc_id not in trash_of:
                trash_of[acc_id] = self.store.folder_by_role(acc_id, "trash")
            trash = trash_of[acc_id]
            fid = int(rec["folder_id"])
            uid = int(rec["uid"] or 0)
            if trash is not None and fid != int(trash["id"]):
                to_move.setdefault(int(trash["id"]), []).append(sid)
                if uid > 0:
                    to_move_uids.setdefault(fid, []).append(uid)
                moved += 1
            else:
                to_purge.append(sid)
                if uid > 0:
                    purge_uids.setdefault(fid, []).append(uid)
                purged += 1
        # 本地一次性改完（一条事务），界面先对上，服务器那边随后按文件夹批量做
        for trash_id, ids in to_move.items():
            self.store.move_messages(ids, trash_id)
        self.store.delete_messages(to_purge)
        for fid, uids in purge_uids.items():
            folder = self.store.folder(fid)
            if folder is None:
                continue
            self.store.add_deleted_uids(int(folder["account_id"]), folder["name"], uids)
        # 服务器同步：一个文件夹一次连接、一次批量，别一封一个 IMAP 会话（上千封必卡死）
        for fid, uids in to_move_uids.items():
            for chunk in _chunks(uids, 200):
                self._track(workers.submit(workers.bulk_trash, self.store, fid, chunk))
        for fid, uids in purge_uids.items():
            for chunk in _chunks(uids, 200):
                self._track(workers.submit(workers.bulk_purge, self.store, fid, chunk))
        self.store.refresh_counts()
        self.current_row = None
        self.current_message_id = None
        self._rendered_id = None
        self.reload_messages()
        self.reload_sidebar()
        self._update_tray_badge()
        self.set_status(f"聚合内已删 {moved + purged} 封"
                        f"（移到「已删除」{moved} 封，彻底删除 {purged} 封）")

    def auto_images(self) -> bool:
        """收信设置里的「自动加载正文图片」。

        默认开：以前默认关，结果很多邮件明明有图却看不到、也找不到「显示图片」按钮，
        干脆按大多数邮件客户端的样子，一打开就把远程图片取下来；不想取图（怕暴露已读）
        可以在「邮箱设置 → 收信」里关掉。
        """
        return self.store.get_setting("auto_load_images", "1") == "1"

    def auto_attachments(self) -> bool:
        return self.store.get_setting("auto_load_attachments", "0") == "1"

    def _attach_cache_dir(self, msg_id: int) -> str:
        base = os.path.join(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir(),
                            "KikiMail", "attach_cache", str(int(msg_id)))
        os.makedirs(base, exist_ok=True)
        return base

    def _maybe_prefetch_attachments(self, row: dict):
        """开了「自动加载附件」就把这封的附件提前拉到本地缓存，点保存时不用等。"""
        if not row or not self.auto_attachments():
            return
        if not int(row.get("has_attachment") or 0):
            return
        names = self._attachment_names(row)
        if not names:
            return
        folder = self._attach_cache_dir(int(row["id"]))
        for index, name in enumerate(names):
            safe = re.sub(r"[\\/:*?\"<>|]", "_", name) or f"attach{index}"
            path = os.path.join(folder, safe)
            if os.path.exists(path):
                continue
            task = workers.submit(workers.download_attachment, self.store, int(row["id"]), index, path)
            self._track(task)
            task.signals.failed.connect(lambda _m: None)

    def show_images(self):
        if not self.current_row:
            return
        self.reader.allow_remote = True
        self.reader.show_mail(self.current_row, self.current_row.get("body_html") or "",
                              self.current_row.get("body_text") or "",
                              translation=self._translation, translation_lang=self._translation_lang)
        self.btn_images.setVisible(False)
        self.set_status("已显示远程图片")

    def save_attachment(self, index: int):
        row = self.current_row
        if not row:
            return
        names = self._attachment_names(row)
        default = names[index] if index < len(names) else "attachment.bin"
        from PyQt6.QtWidgets import QFileDialog

        path, _ = QFileDialog.getSaveFileName(self, "保存附件", default)
        if not path:
            return
        task = workers.submit(workers.download_attachment, self.store, row["id"], index, path)
        self._track(task)
        task.signals.done.connect(lambda r: self.set_status(f"附件已保存：{r.get('path','')}"))
        task.signals.failed.connect(lambda m: QMessageBox.warning(self, "保存失败", m))

    # ------------------------------------------------------------ 写信 / 回复
    def compose(self):
        if not self.store.accounts():
            self._no_account_hint()
            return
        dlg = ComposeDialog(self.store, self.current_account_id, parent=self)
        dlg.sent.connect(self._after_send)
        dlg.exec()

    def open_mailto(self, uri: str):
        """默认邮箱客户端：外部 `mailto:` 链接进来，直接开写信窗口并填好收件人。"""
        from .. import mailto as mailto_mod

        if not self.store.accounts():
            self._no_account_hint()
            return
        self.showNormal()
        self.raise_()
        self.activateWindow()
        data = mailto_mod.parse(uri)
        body = data.get("body") or ""
        draft = {
            "to": data.get("to") or "",
            "cc": data.get("cc") or "",
            "subject": data.get("subject") or "",
            "body_text": body,
            "body_html": (f"<p>{escape(body).replace(chr(10), '<br>')}</p>" if body else ""),
        }
        dlg = ComposeDialog(self.store, self.current_account_id, draft, parent=self)
        dlg.sent.connect(self._after_send)
        dlg.exec()

    def reply(self, all_recipients: bool = False):
        row = self.current_row
        if not row:
            return
        account_id = row["account_id"]
        quote = self._quote(row) if self.store.get_setting("reply_quote", "1") == "1" else ""
        subj = row.get("subject") or ""
        if not re.match(r"^(re|回复)\s*[:：]", subj, re.IGNORECASE):
            subj = "Re: " + subj
        to = row.get("from_addr") or ""
        cc = ""
        if all_recipients:
            me = ""
            acc = self.store.account(account_id)
            if acc is not None:
                me = (dict(acc).get("email") or "").strip().lower()
            taken = {to.strip().lower(), me}
            extra: list[str] = []
            for field in ("to_addrs", "cc_addrs"):
                for one in re.split(r"[,;]", row.get(field) or ""):
                    one = one.strip()
                    if one and one.lower() not in taken:
                        taken.add(one.lower())
                        extra.append(one)
            cc = ", ".join(extra)
        draft = {
            "to": to,
            "cc": cc,
            "subject": subj,
            "body_html": f"<p><br></p><blockquote>{quote}</blockquote>",
            "body_text": "\n\n" + (row.get("body_text") or ""),
            "in_reply_to": row.get("message_id") or "",
            "references": row.get("message_id") or "",
        }
        dlg = ComposeDialog(self.store, account_id, draft, parent=self)
        dlg.sent.connect(self._after_send)
        dlg.exec()

    def forward(self):
        row = self.current_row
        if not row:
            return
        subj = row.get("subject") or ""
        if not re.match(r"^(fwd|fw|转发)\s*[:：]", subj, re.IGNORECASE):
            subj = "Fwd: " + subj
        draft = {
            "subject": subj,
            "body_html": f"<p><br></p><p>---------- 转发邮件 ----------</p>{self._quote(row)}",
            "body_text": "\n\n---------- 转发邮件 ----------\n" + (row.get("body_text") or ""),
        }
        dlg = ComposeDialog(self.store, row["account_id"], draft, parent=self)
        dlg.sent.connect(self._after_send)
        dlg.exec()

    def _quote(self, row: dict) -> str:
        head = (
            f"<div style='color:#8a94a6;border-left:3px solid #e2e8f2;padding-left:10px'>"
            f"在 {fmt_full_date(int(row.get('date_ts') or 0))}，"
            f"{row.get('from_name','')} <{row.get('from_addr','')}> 写道：</div>"
        )
        body = row.get("body_html") or ""
        if not body:
            text = (row.get("body_text") or "").replace("\n", "<br>")
            body = f"<div>{text}</div>"
        return head + f"<div style='color:#59647a'>{body}</div>"

    def _after_send(self):
        self.set_status("邮件已发送")
        self.reload_messages()

    # ------------------------------------------------------------ 账户 / 规则
    def _no_account_hint(self):
        """没有账户时只提示，不弹窗（弹窗只在用户主动点「添加账户」时出现）。"""
        if self.store.accounts():
            return
        self.set_status("还没有邮箱账户：点左侧「＋ 添加账户」或菜单「文件 → 添加账户…」")
        if getattr(self, "list_sub", None) is not None:
            self.list_sub.setText("尚未添加账户")

    def add_account(self):
        dlg = AccountDialog(self.store, None, self)
        if dlg.exec():
            self.reload_sidebar()
            self.reload_messages()
            self.set_status("账户已添加，正在收取邮件…")
            acc_id = getattr(dlg, "accepted_id", None)
            if acc_id:
                self.sync_account(acc_id)

    def edit_account(self, account_id: int | None = None):
        """文件菜单和账户右键都走这里：一个窗口里能看所有账户，默认停在指定的那个。"""
        accounts = self.store.accounts()
        if not accounts:
            self.add_account()
            return
        if account_id is None:
            account_id = self.current_row["account_id"] if self.current_row else accounts[0]["id"]
        dlg = AccountsDialog(self.store, int(account_id), self)
        changed = {"any": False}

        def on_changed():
            changed["any"] = True
            self.reload_sidebar()

        dlg.changed.connect(on_changed)
        dlg.exec()
        if changed["any"]:
            self.reload_messages()
            self.sync_account(int(account_id))
            # 设置里跟读信有关的开关（「自动加载正文图片」「邮件字号」）改完，
            # 当前这封要立刻重画——不然得手动切走再点回来才看得到效果
            if self.current_row:
                self.on_mail_selected(self.current_row)

    def manage_rules(self):
        dlg = RulesDialog(self.store, self)
        dlg.applied.connect(self.reload_messages)
        dlg.exec()
        self.reload_messages()

    def manage_rulepacks(self):
        dlg = RulePacksDialog(self.store, self)
        dlg.changed.connect(self.reload_messages)
        dlg.exec()
        self.reload_messages()

    def auto_rulepacks(self):
        """启动后按间隔静默更新规则包；失败不打扰用户。"""
        from .. import rulepack

        if not rulepack.auto_enabled(self.store):
            return
        if not self.store.accounts():
            return
        task = workers.submit(workers.rulepack_sync, self.store)
        task.signals.done.connect(self._on_rulepacks_done)
        task.signals.failed.connect(lambda _t: None)

    def _on_rulepacks_done(self, result: dict):
        if result.get("ok"):
            total = sum(int(p.get("count") or 0) for p in result.get("packs") or [])
            self.status_label.setText(f"规则包已更新（{total} 条）")

    def show_about(self):
        AboutDialog(self).exec()

    # ------------------------------------------------------------ 同步
    def _track(self, task):
        self.tasks.add(task)

        def cleanup(_=None):
            self.tasks.discard(task)

        task.signals.done.connect(cleanup)
        task.signals.failed.connect(cleanup)

    def push_local_deletes(self, account_id: int | None = None):
        """把「本地已经删了、服务器上还留着」的邮件，在服务器上也删掉。

        本地删除如果只落本地，服务器收件箱就一直比本地多一大截，每轮同步都要重新比对
        同一批（看着就是反复全量收取）。这里按墓碑对账，把差异推给服务器。
        """
        targets = [int(account_id)] if account_id else [int(a["id"]) for a in self.store.accounts()]
        plan: list[tuple[int, int, str]] = []
        for aid in targets:
            groups = self.store.deleted_uid_groups(aid, only_unpushed=True)
            n = sum(len(v) for v in groups.values())
            if n > 0:
                acc = self.store.account(aid)
                plan.append((aid, n, (acc or {}).get("email") or f"账户 {aid}"))
        if not plan:
            self.set_status("本地删除和服务器已经一致，没有要补的")
            return
        total = sum(n for _, n, _ in plan)
        lines = "\n".join(f"· {email}：{n} 封" for _, n, email in plan)
        text = (f"把本地已删除的邮件在服务器上也删掉？\n\n{lines}\n\n一共 {total} 封。\n"
                "服务器上会先搬进「已删除」回收站（还能捞回来）；本来就在回收站里的会被彻底删掉。")
        if QMessageBox.question(self, "同步本地删除到服务器", text,
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            self.set_status("已取消")
            return
        self.set_status(f"正在把 {total} 封的删除同步到服务器…")
        for aid, _n, _email in plan:
            task = workers.submit(workers.push_deleted, self.store, aid)
            self._track(task)
            task.signals.progress.connect(self.set_status)
            task.signals.done.connect(self._on_push_deletes_done)

    def _on_push_deletes_done(self, result: dict):
        moved = int(result.get("moved") or 0)
        failed = int(result.get("failed") or 0)
        text = f"已把 {moved} 封的删除同步到服务器"
        if failed:
            text += f"（{failed} 封没成功，下次收信再试）"
        self.set_status(text)

    def sync_account(self, account_id: int):
        acc = self.store.account(account_id)
        if acc is None:
            return
        task = workers.submit(workers.sync_account, self.store, account_id)
        self._track(task)
        self._new_total = 0
        self._codes = []
        self._sync_errors = []
        self.set_status(f"正在收取 {acc['email']} …")
        task.signals.progress.connect(self.set_status)
        task.signals.done.connect(self._on_sync_done)
        task.signals.failed.connect(lambda m, e=acc["email"]: self._on_sync_fail(e, m))

    def sync_all(self):
        accounts = self.store.accounts()
        if not accounts:
            self._no_account_hint()
            return
        self.btn_refresh.setEnabled(False)
        self.set_status(f"正在收取 {len(accounts)} 个账户…")
        self._pending = len(accounts)
        self._new_total = 0
        self._new_notify = 0
        self._codes = []
        self._sync_errors = []
        for acc in accounts:
            task = workers.submit(workers.sync_account, self.store, acc["id"])
            self._track(task)
            task.signals.progress.connect(self.set_status)
            task.signals.done.connect(self._on_sync_done)
            task.signals.failed.connect(lambda m, e=acc["email"]: self._on_sync_fail(e, m))

    def _on_sync_done(self, result: dict):
        new = int(result.get("new") or 0)
        self._new_total = getattr(self, "_new_total", 0) + new
        self._new_notify = getattr(self, "_new_notify", 0) + int(result.get("new_notify") or 0)
        for rec in result.get("codes") or []:
            self._codes.append(rec)
        for err in result.get("errors") or []:
            self._sync_errors = getattr(self, "_sync_errors", []) + [str(err)]
        self._pending = max(0, getattr(self, "_pending", 1) - 1)
        self.store.refresh_counts()
        self.reload_sidebar()
        self.reload_messages_quiet()
        self.btn_refresh.setEnabled(True)
        if self._pending == 0:
            stamp = self.store.get_setting("last_sync", "")
            errs = getattr(self, "_sync_errors", [])
            if errs:
                # 多线程收取时个别文件夹失败不该静默：直接写清楚哪个夹子出了问题
                self.set_status(f"收取完成，新增 {self._new_total} 封；{len(errs)} 个文件夹失败：{errs[0]}")
            else:
                self.set_status(f"收取完成，新增 {self._new_total} 封（{stamp}）")
            if self.tray is not None and self.store.get_setting("notify_tray", "1") == "1" \
                    and not self._in_quiet_hours():
                if self._codes:
                    self._notify_code()
                elif self._new_notify:
                    self.notify("新邮件", f"收到 {self._new_notify} 封新邮件", 4000)
                    if self.store.get_setting("notify_sound", "1") == "1":
                        self._play_notify_sound()
            self._new_total = 0
            self._new_notify = 0
            self._sync_errors = []

    def toggle_notify_sound(self, checked: bool | None = None):
        """托盘/设置里的「新邮件提示音」开关。"""
        on = bool(checked) if checked is not None else self.store.get_setting("notify_sound", "1") != "1"
        self.store.set_setting("notify_sound", "1" if on else "0")
        if getattr(self, "act_sound", None) is not None:
            self.act_sound.setChecked(on)
        self.set_status("新邮件提示音已" + ("打开" if on else "关闭"))

    def toggle_dnd(self, checked: bool | None = None):
        """勿扰模式：打开就整段静音（不弹提示、不响），跟勿扰时段是叠加关系。"""
        on = bool(checked) if checked is not None else self.store.get_setting("dnd", "0") != "1"
        self.store.set_setting("dnd", "1" if on else "0")
        if getattr(self, "act_dnd", None) is not None:
            self.act_dnd.setChecked(on)
        self.set_status("勿扰模式已" + ("打开（新邮件不再弹提示、不响）" if on else "关闭"))

    def _in_quiet_hours(self) -> bool:
        """勿扰：手动开关（dnd）打开就静；再叠加勿扰时段（支持跨零点，如 22:00 到 07:00）。"""
        if self.store.get_setting("dnd", "0") == "1":
            return True
        start = (self.store.get_setting("notify_quiet_from", "") or "").strip()
        end = (self.store.get_setting("notify_quiet_to", "") or "").strip()
        if not start or not end:
            return False

        def mins(text: str):
            try:
                hour, minute = text.split(":")
                return (int(hour) % 24) * 60 + int(minute)
            except (ValueError, AttributeError):
                return None

        begin, finish = mins(start), mins(end)
        if begin is None or finish is None:
            return False
        now = time.localtime()
        current = now.tm_hour * 60 + now.tm_min
        if begin == finish:
            return False
        return (begin <= current or current < finish) if begin > finish else (begin <= current < finish)

    def lock_now(self):
        """手动锁定：藏起窗口，输对 PIN 才回来（Ctrl+L）。"""
        if not lock.enabled(self.store):
            QMessageBox.information(self, "还没设 PIN",
                                    "先到「系统设置 → 应用安全锁」设一个启动 PIN，再用立即锁定。")
            return
        self.hide()
        if self.tray is not None:
            self.tray.setToolTip(f"{APP_NAME_CN} · 已锁定")
        pin, ok = QInputDialog.getText(None, "已锁定", "输入 PIN 解锁：",
                                       QLineEdit.EchoMode.Password)
        if not ok or not lock.verify(self.store, pin):
            QMessageBox.warning(None, "解锁失败", "PIN 不对，界面保持隐藏；从托盘「立即锁定」可以再试一次。")
            return
        self.showNormal()
        self.raise_()
        self.activateWindow()
        if self.tray is not None:
            self.tray.setToolTip(self.windowTitle())

    def _notify_code(self):
        """验证码邮件：右下角卡片直接把码亮出来，带一键复制。"""
        rec = self._codes[0]
        self._codes = []
        title = "验证码 " + rec["code"]
        sender = rec.get("from_name") or rec.get("from_addr") or ""
        body = rec.get("subject") or ""
        if sender:
            body = f"{sender}：{body}" if body else sender
        if (self._new_total or 0) > 1:
            body += f"（本次共 {self._new_total} 封新邮件）"
        self.notify(title, body, 15000, copy_text=rec["code"])

    def _on_sync_fail(self, email: str, message: str):
        self._pending = max(0, getattr(self, "_pending", 1) - 1)
        self.btn_refresh.setEnabled(True)
        self.set_status(f"{email} 收取失败：{message}")

    def _reset_auto_timer(self):
        if getattr(self, "sync_paused", False):
            self.auto_timer.stop()
            return
        minutes = int(self.store.get_setting("auto_sync_min", "5") or 5)
        if minutes <= 0:
            self.auto_timer.stop()
        else:
            self.auto_timer.start(minutes * 60 * 1000)

    # ------------------------------------------------------------ 杂项
    def _play_notify_sound(self):
        """新邮件提示音：放系统那声「邮件」音；找不到音频文件就退回系统提示音。"""
        try:
            import winsound

            root = os.environ.get("SystemRoot", r"C:\Windows")
            for name in ("Windows Notify Mail.wav", "Windows Notify.wav", "notify.wav", "Windows Ding.wav"):
                path = os.path.join(root, "Media", name)
                if os.path.exists(path):
                    winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
                    return
            winsound.PlaySound("SystemNotification", winsound.SND_ALIAS | winsound.SND_ASYNC)
        except Exception:
            try:
                QApplication.beep()
            except Exception:
                pass

    def notify(self, title: str, body: str, ms: int = 3000, copy_text: str = ""):
        """应用内提示卡片：跟随当前配色，暗黑模式下不会再冒白底。"""
        try:
            if self._toast is None:
                from .toast import Toast

                self._toast = Toast()
            self._toast.apply_palette(self.p)
            self._toast.show_message(title, body, ms, copy_text=copy_text)
        except Exception:  # 自绘卡片出问题还能退回系统气泡
            if self.tray is not None:
                self.tray.showMessage(title, body, QSystemTrayIcon.MessageIcon.Information, ms)

    def set_status(self, text: str):
        self.status_label.setText(text)

    def _set_reader_enabled(self, enabled: bool):
        for btn in (self.btn_reply, self.btn_forward, self.btn_markread, self.btn_snooze,
                    self.btn_todo, self.btn_note, self.btn_other, self.btn_star,
                    self.btn_translate, self.btn_speak, self.btn_shot, self.btn_pdf,
                    self.btn_cloud, self.btn_body):
            btn.setEnabled(enabled)
        self.quick_edit.setEnabled(enabled)
        self.btn_quick.setEnabled(enabled)

    def _show_from_tray(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _hide_to_tray(self):
        self.hide()

    def _tray_activated(self, reason):
        trigger = QSystemTrayIcon.ActivationReason.Trigger
        double = QSystemTrayIcon.ActivationReason.DoubleClick
        if reason == double:
            # 双击：已经在最前面就收回托盘，否则还原并置前
            if self.isVisible() and self.isActiveWindow():
                self._hide_to_tray()
            else:
                self._show_from_tray()
        elif reason == trigger:
            self._show_from_tray()

    def _quit(self):
        self._save_window_state()
        if self.tray is not None:
            self.tray.hide()
        QApplication_quit()

    def closeEvent(self, event):  # noqa: N802
        if self.tray is not None and self.tray.isVisible():
            event.ignore()
            self.hide()
            self.notify(APP_NAME, "已最小化到托盘，仍在后台收取邮件。", 2500)
            return
        self._save_window_state()
        super().closeEvent(event)


def QApplication_quit():
    from PyQt6.QtWidgets import QApplication

    QApplication.quit()

