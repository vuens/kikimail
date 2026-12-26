"""主窗口：三栏布局（聚合侧栏 / 邮件列表 / 阅读区）。"""

from __future__ import annotations

import re

from PyQt6.QtCore import QSize, Qt, QTimer
from PyQt6.QtGui import QAction, QActionGroup, QColor, QFont
from PyQt6.QtWidgets import (
    QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow, QMenu,
    QMessageBox, QPushButton, QSizePolicy, QSplitter, QStatusBar, QSystemTrayIcon,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from .. import autostart, workers
from ..config import VIEWS, ROLE_ORDER
from ..db import group_conversations
from ..mailparse import fmt_full_date, fmt_size
from ..version import APP_BUILD, APP_NAME, APP_NAME_CN, APP_VERSION
from . import theme
from .dialogs import AboutDialog, AccountDialog, ComposeDialog, RulesDialog
from .widgets import MailReader, MessageListView, app_icon, dot_icon

_IMG_RE = re.compile(r"<img[^>]+src=[\"']?https?:", re.IGNORECASE)


class MainWindow(QMainWindow):
    def __init__(self, store, palette: dict | None = None, mode: str | None = None):
        super().__init__()
        self.store = store
        self.mode = theme.normalize(mode or store.get_setting("theme", theme.DEFAULT_MODE))
        self.p = palette or theme.resolve(self.mode)
        self.theme_actions: dict = {}
        self.current_view: str | None = "inbox_all"
        self.current_folder_id: int | None = None
        self.current_account_id: int | None = None
        self.current_message_id: int | None = None
        self._rendered_id: int | None = None
        self.current_row: dict | None = None
        self.conversation_mode = self.store.get_setting("conversation_mode", "1") == "1"
        self.tasks: set = set()
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(320)
        self._search_timer.timeout.connect(self.reload_messages)

        self.setWindowTitle(f"{APP_NAME_CN} {APP_NAME} {APP_VERSION}")
        self.setWindowIcon(app_icon())
        self.resize(1320, 820)
        self.setMinimumSize(1020, 640)

        self._build_ui()
        self._build_menu()
        self._build_tray()
        self.apply_palette(self.p)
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

        if not self.store.accounts():
            QTimer.singleShot(250, self.add_account)

    # ------------------------------------------------------------ 构建
    def _build_ui(self):
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(self._build_sidebar())
        self.splitter.addWidget(self._build_center())
        self.splitter.addWidget(self._build_reader())
        self.splitter.setSizes([252, 430, 560])
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setStretchFactor(2, 1)
        root.addWidget(self.splitter, 1)
        self.setCentralWidget(central)

        bar = QStatusBar()
        self.status_label = QLabel("就绪")
        self.count_label = QLabel("")
        self.version_label = QLabel(f"{APP_NAME} {APP_VERSION} ({APP_BUILD})")
        bar.addWidget(self.status_label, 1)
        bar.addPermanentWidget(self.count_label)
        bar.addPermanentWidget(self.version_label)
        self.setStatusBar(bar)

    def _build_sidebar(self) -> QWidget:
        panel = QWidget()
        panel.setObjectName("sidebar")
        panel.setMinimumWidth(212)
        panel.setMaximumWidth(340)
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(10, 12, 8, 10)
        lay.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(8)
        logo = QLabel()
        logo.setPixmap(app_icon(28).pixmap(28, 28))
        head.addWidget(logo)
        name_box = QVBoxLayout()
        name_box.setSpacing(0)
        title = QLabel(APP_NAME)
        f = QFont(title.font())
        f.setPointSizeF(f.pointSizeF() + 3)
        f.setBold(True)
        title.setFont(f)
        self.side_version = QLabel(f"v{APP_VERSION} · {APP_BUILD}")
        self.side_version.setObjectName("sub")
        name_box.addWidget(title)
        name_box.addWidget(self.side_version)
        head.addLayout(name_box)
        head.addStretch(1)
        lay.addLayout(head)

        self.btn_compose_side = QPushButton("＋  写邮件")
        self.btn_compose_side.setObjectName("primary")
        self.btn_compose_side.setMinimumHeight(34)
        self.btn_compose_side.clicked.connect(self.compose)
        lay.addWidget(self.btn_compose_side)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(2)
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(12)
        self.tree.setRootIsDecorated(True)
        self.tree.setAnimated(True)
        self.tree.setUniformRowHeights(True)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.currentItemChanged.connect(self._on_tree_select)
        lay.addWidget(self.tree, 1)

        bottom = QHBoxLayout()
        bottom.setSpacing(6)
        btn_add = QPushButton("＋ 账户")
        btn_add.setObjectName("ghost")
        btn_add.clicked.connect(self.add_account)
        btn_rule = QPushButton("过滤规则")
        btn_rule.setObjectName("ghost")
        btn_rule.clicked.connect(self.manage_rules)
        bottom.addWidget(btn_add)
        bottom.addWidget(btn_rule)
        lay.addLayout(bottom)
        return panel

    def _build_center(self) -> QWidget:
        panel = QWidget()
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        bar = QWidget()
        bar.setObjectName("toolbar")
        bar_lay = QHBoxLayout(bar)
        bar_lay.setContentsMargins(12, 10, 12, 8)
        bar_lay.setSpacing(8)

        self.btn_refresh = QPushButton("⟳ 收取")
        self.btn_refresh.clicked.connect(self.sync_all)
        self.btn_toggle_conv = QPushButton("会话聚合")
        self.btn_toggle_conv.setCheckable(True)
        self.btn_toggle_conv.setChecked(self.conversation_mode)
        self.btn_toggle_conv.setObjectName("ghost")
        self.btn_toggle_conv.toggled.connect(self._on_toggle_conv)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索邮件：主题 / 发件人 / 正文")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda *_: self._search_timer.start())
        bar_lay.addWidget(self.btn_refresh)
        bar_lay.addWidget(self.search, 1)
        bar_lay.addWidget(self.btn_toggle_conv)
        lay.addWidget(bar)

        self.list_title = QLabel("聚合收件箱")
        self.list_title.setObjectName("h1")
        title_box = QWidget()
        tlay = QHBoxLayout(title_box)
        tlay.setContentsMargins(16, 2, 16, 6)
        tlay.addWidget(self.list_title)
        tlay.addStretch(1)
        self.list_sub = QLabel("")
        self.list_sub.setObjectName("sub")
        tlay.addWidget(self.list_sub)
        lay.addWidget(title_box)

        frame = QFrame()
        frame.setObjectName("listcard")
        flay = QVBoxLayout(frame)
        flay.setContentsMargins(0, 0, 0, 0)
        self.list = MessageListView(self.p)
        self.list.mail_selected.connect(self.on_mail_selected)
        self.list.mail_activated.connect(self.on_mail_selected)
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

        top = QHBoxLayout()
        self.subject_label = QLabel("选择一封邮件")
        self.subject_label.setWordWrap(True)
        f = QFont(self.subject_label.font())
        f.setPointSizeF(f.pointSizeF() + 3)
        f.setBold(True)
        self.subject_label.setFont(f)
        top.addWidget(self.subject_label, 1)
        head_lay.addLayout(top)

        self.meta_label = QLabel("")
        self.meta_label.setObjectName("sub")
        self.meta_label.setWordWrap(True)
        head_lay.addWidget(self.meta_label)

        actions = QHBoxLayout()
        actions.setSpacing(6)
        self.btn_images = QPushButton("显示图片")
        self.btn_images.setObjectName("ghost")
        self.btn_images.clicked.connect(self.show_images)
        self.btn_images.hide()
        self.btn_reply = QPushButton("回复")
        self.btn_reply.setObjectName("ghost")
        self.btn_reply.clicked.connect(lambda: self.reply(False))
        self.btn_forward = QPushButton("转发")
        self.btn_forward.setObjectName("ghost")
        self.btn_forward.clicked.connect(self.forward)
        self.btn_star = QPushButton("☆ 星标")
        self.btn_star.setObjectName("ghost")
        self.btn_star.clicked.connect(self.toggle_star)
        self.btn_unread = QPushButton("标为未读")
        self.btn_unread.setObjectName("ghost")
        self.btn_unread.clicked.connect(self.mark_unread)
        self.btn_delete = QPushButton("删除")
        self.btn_delete.setObjectName("ghost")
        self.btn_delete.clicked.connect(self.delete_current)
        for b in (self.btn_images, self.btn_reply, self.btn_forward, self.btn_star,
                  self.btn_unread, self.btn_delete):
            actions.addWidget(b)
        actions.addStretch(1)
        head_lay.addLayout(actions)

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

        self.reader = MailReader(self.p)
        lay.addWidget(self.reader, 1)
        self._set_reader_enabled(False)
        return panel

    def _build_menu(self):
        bar = self.menuBar()
        m_file = bar.addMenu("文件")
        m_file.addAction(self._action("添加账户…", self.add_account))
        m_file.addAction(self._action("查看账户设置…", self.edit_account))
        m_file.addSeparator()
        m_file.addAction(self._action("收取全部邮件", self.sync_all, "F5"))
        m_file.addSeparator()
        act_boot = self._action("开机自动启动", self.toggle_autostart)
        act_boot.setCheckable(True)
        act_boot.setChecked(autostart.enabled())
        self.act_autostart = act_boot
        m_file.addAction(act_boot)
        m_file.addSeparator()
        m_file.addAction(self._action("退出", self.close, "Ctrl+Q"))

        m_mail = bar.addMenu("邮件")
        m_mail.addAction(self._action("写邮件", self.compose, "Ctrl+N"))
        m_mail.addAction(self._action("回复", lambda: self.reply(False), "Ctrl+R"))
        m_mail.addAction(self._action("转发", self.forward, "Ctrl+Shift+F"))
        m_mail.addSeparator()
        m_mail.addAction(self._action("标为未读", self.mark_unread))
        m_mail.addAction(self._action("删除", self.delete_current))
        m_mail.addAction(self._action("添加/取消星标", self.toggle_star))

        m_rule = bar.addMenu("规则")
        m_rule.addAction(self._action("管理过滤规则…", self.manage_rules))
        m_rule.addAction(self._action("立即收取并应用", self.sync_all))

        m_view = bar.addMenu("视图")
        act_conv = self._action("按会话聚合", self._toggle_conv_from_menu)
        act_conv.setCheckable(True)
        act_conv.setChecked(self.conversation_mode)
        self.act_conv = act_conv
        m_view.addAction(act_conv)
        m_view.addMenu(self._build_theme_menu(m_view))
        m_view.addSeparator()
        m_view.addAction(self._action("刷新列表", self.reload_messages, "F9"))

        m_help = bar.addMenu("帮助")
        m_help.addAction(self._action(f"关于 {APP_NAME}…", self.show_about))

    def _action(self, text: str, slot, shortcut: str | None = None) -> QAction:
        # 必须挂到窗口上：无父的 QAction 会被 Python 回收，菜单项凭空消失
        act = QAction(text, self)
        act.triggered.connect(lambda *_: slot())
        if shortcut:
            act.setShortcut(shortcut)
        return act

    def _build_tray(self):
        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(app_icon(), self)
        self.tray.setToolTip(f"{APP_NAME} {APP_VERSION}")
        menu = QMenu()
        menu.addAction(self._action("显示主界面", self._show_from_tray))
        menu.addAction(self._action("写邮件", self.compose))
        menu.addAction(self._action("收取全部", self.sync_all))
        menu.addSeparator()
        appearance = QMenu("外观风格", menu)
        for key, _label in theme.MODES:
            act = self.theme_actions.get(key)
            if act is not None:
                appearance.addAction(act)
        menu.addMenu(appearance)
        if getattr(self, "act_autostart", None) is not None:
            menu.addAction(self.act_autostart)
        menu.addSeparator()
        menu.addAction(self._action("退出", self._quit))
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._tray_activated)
        self.tray.show()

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
        return menu

    def apply_palette(self, palette: dict):
        self.p = palette
        self.setStyleSheet(theme.stylesheet(palette))
        self.list.apply_palette(palette)
        self.reader.apply_palette(palette)
        self.status_label.setStyleSheet(f"color:{palette['text_sub']}")
        self.count_label.setStyleSheet(f"color:{palette['text_sub']}")
        self.version_label.setStyleSheet(f"color:{palette['text_sub']}")

    def set_theme_mode(self, mode: str, persist: bool = True):
        """切换外观风格：light / dark / auto（跟随系统）。"""
        self.mode = theme.normalize(mode)
        if persist:
            self.store.set_setting("theme", self.mode)
        act = self.theme_actions.get(self.mode)
        if act is not None and not act.isChecked():
            act.setChecked(True)
        self.apply_palette(theme.resolve(self.mode))
        self.reload_sidebar()
        self._sync_theme_timer()
        self.status_label.setText(f"外观风格：{theme.mode_label(self.mode)}")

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
            self.apply_palette(theme.resolve("auto"))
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
            self.tray.showMessage(APP_NAME, message,
                                  QSystemTrayIcon.MessageIcon.Warning, 4000)

    # ------------------------------------------------------------ 侧栏
    def reload_sidebar(self):
        self.tree.blockSignals(True)
        self.tree.clear()
        stats = self.store.folder_stats()
        accounts = self.store.accounts()

        section = QTreeWidgetItem(["聚合视图", ""])
        section.setFlags(Qt.ItemFlag.ItemIsEnabled)
        section.setForeground(0, QColor(self.p["text_sub"]))
        sf = QFont(section.font(0))
        sf.setPointSizeF(sf.pointSizeF() - 0.5)
        sf.setBold(True)
        section.setFont(0, sf)
        self.tree.addTopLevelItem(section)

        for key, label, glyph in VIEWS:
            if key == "inbox_all":
                unread = self.store.unread_total()
                count = unread
            elif key == "unread":
                count = self.store.count_messages("unread")
            elif key == "flagged":
                count = self.store.count_messages("flagged")
            elif key == "attach":
                count = self.store.count_messages("attach")
            else:
                count = self.store.count_messages("all")
            item = QTreeWidgetItem([f"{glyph}  {label}", str(count) if count else ""])
            item.setData(0, Qt.ItemDataRole.UserRole, ("view", key))
            self._style_count(item, count)
            item.setSizeHint(0, QSize(0, 34))
            self.tree.addTopLevelItem(item)
            if self.current_view == key and self.current_folder_id is None and self.current_account_id is None:
                self.tree.setCurrentItem(item)

        for acc in accounts:
            color = acc["color"] or self.p["accent"]
            top = QTreeWidgetItem([f"{acc['email']}", ""])
            top.setIcon(0, dot_icon(color))
            top.setToolTip(0, acc["email"])
            top.setData(0, Qt.ItemDataRole.UserRole, ("account", acc["id"]))
            tf = QFont(top.font(0))
            tf.setBold(True)
            top.setFont(0, tf)
            self.tree.addTopLevelItem(top)
            rows = self.store.folders(acc["id"])
            rows = sorted(rows, key=lambda r: ROLE_ORDER.index(r["role"]) if r["role"] in ROLE_ORDER else 99)
            for folder in rows:
                unread, total = stats.get(folder["id"], (0, 0))
                label = folder["display"] or folder["name"]
                item = QTreeWidgetItem([f"    {label}", str(unread) if unread else ""])
                item.setData(0, Qt.ItemDataRole.UserRole, ("folder", folder["id"]))
                self._style_count(item, unread)
                top.addChild(item)
                if self.current_folder_id == folder["id"]:
                    self.tree.setCurrentItem(item)
            top.setExpanded(True)

        self.tree.blockSignals(False)
        if self.current_account_id:
            for i in range(self.tree.topLevelItemCount()):
                it = self.tree.topLevelItem(i)
                data = it.data(0, Qt.ItemDataRole.UserRole)
                if data and data[0] == "account" and data[1] == self.current_account_id:
                    f = QFont(it.font(0))
                    f.setUnderline(True)
                    it.setFont(0, f)

    def _style_count(self, item: QTreeWidgetItem, count: int):
        if count:
            item.setForeground(1, QColor(self.p["accent"]))
            f = QFont(item.font(1))
            f.setBold(True)
            item.setFont(1, f)
            item.setTextAlignment(1, int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))

    def _on_tree_select(self, current: QTreeWidgetItem | None, _previous):
        if current is None:
            return
        data = current.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        kind, value = data
        if kind == "view":
            self.current_view = value
            self.current_folder_id = None
            self.current_account_id = None
        elif kind == "folder":
            self.current_folder_id = value
            self.current_view = None
            self.current_account_id = None
            folder = self.store.folder(value)
            if folder is not None:
                self.current_account_id = None
        elif kind == "account":
            self.current_account_id = None if self.current_account_id == value else value
            self.reload_sidebar()
        self.current_message_id = None
        self._rendered_id = None
        self.reload_messages()

    # ------------------------------------------------------------ 列表
    def _scope_title(self) -> str:
        if self.current_folder_id:
            folder = self.store.folder(self.current_folder_id)
            if folder is not None:
                acc = self.store.account(folder["account_id"])
                return f"{folder['display'] or folder['name']}" + (f" · {acc['email']}" if acc else "")
        if self.current_account_id:
            acc = self.store.account(self.current_account_id)
            if acc is not None:
                base = {k: label for k, label, _ in VIEWS}.get(self.current_view or "", "邮件")
                return f"{base} · {acc['email']}"
        for key, label, _ in VIEWS:
            if key == self.current_view:
                return label
        return "邮件"

    def reload_messages(self):
        rows = self.store.query_messages(
            view=self.current_view,
            folder_id=self.current_folder_id,
            account_id=self.current_account_id,
            search=self.search.text().strip(),
            limit=800,
        )
        if self.conversation_mode:
            rows = group_conversations(rows)
        self.list.set_rows(rows, keep_id=self.current_message_id)
        self.list_title.setText(self._scope_title())
        self.list_sub.setText(f"{len(rows)} 条" if rows else "")
        if not rows:
            self.reader.show_mail(None)
            self.subject_label.setText("这里没有邮件")
            self.meta_label.setText("")
            self._set_reader_enabled(False)
            self.attach_box.hide()
        self._update_counts()

    def _update_counts(self):
        unread = self.store.unread_total()
        total = self.store.count_messages("all")
        self.count_label.setText(f"共 {total} 封 · 未读 {unread}")
        if self.tray is not None:
            self.tray.setToolTip(f"{APP_NAME} {APP_VERSION} — 未读 {unread}")

    def _on_toggle_conv(self, checked: bool):
        self.conversation_mode = checked
        self.store.set_setting("conversation_mode", "1" if checked else "0")
        self.act_conv.setChecked(checked)
        self.reload_messages()

    def _toggle_conv_from_menu(self):
        self.btn_toggle_conv.setChecked(not self.conversation_mode)

    # ------------------------------------------------------------ 选中
    def on_mail_selected(self, row: dict):
        if not row:
            return
        if self._rendered_id == int(row["id"]):
            self.current_row = row
            return
        self._rendered_id = int(row["id"])
        self.current_row = row
        self.current_message_id = int(row["id"])
        self.render_header(row)
        self._set_reader_enabled(True)
        was_unread = not int(row.get("seen") or 0)
        if was_unread:
            self._mark_seen(row)
        html = row.get("body_html") or ""
        text = row.get("body_text") or ""
        if html or text:
            self.reader.allow_remote = False
            self.reader.show_mail(row, html, text)
            self.blocked = bool(_IMG_RE.search(html))
            self.btn_images.setVisible(self.blocked)
        else:
            self.blocked = False
            self.btn_images.setVisible(False)
            self.reader.show_mail(row, loading=True)
            self._fetch_body(int(row["id"]))
        if was_unread:
            self.reload_messages_quiet()
            self.reload_sidebar()

    def render_header(self, row: dict):
        subject = row.get("subject") or "（无主题）"
        labels = [x for x in (row.get("labels") or "").split(",") if x]
        if labels:
            subject += "   " + " ".join(f"#{x}" for x in labels)
        self.subject_label.setText(subject)
        star = "★" if int(row.get("flagged") or 0) else "☆"
        self.btn_star.setText(f"{star} 星标")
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
        self._render_attachments(row)

    def _render_attachments(self, row: dict):
        while self.attach_lay.count():
            item = self.attach_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        names = self._attachment_names(row)
        if not names:
            self.attach_box.hide()
            return
        self.attach_box.show()
        for i, name in enumerate(names):
            btn = QPushButton(f"附件：{name}")
            btn.setObjectName("ghost")
            btn.clicked.connect(lambda _=False, idx=i: self.save_attachment(idx))
            self.attach_lay.addWidget(btn)
        self.attach_lay.addStretch(1)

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
            self.reader.allow_remote = False
            self.reader.show_mail(row, row.get("body_html") or "", row.get("body_text") or "")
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
        rows = self.store.query_messages(
            view=self.current_view, folder_id=self.current_folder_id,
            account_id=self.current_account_id, search=self.search.text().strip(), limit=800,
        )
        if self.conversation_mode:
            rows = group_conversations(rows)
        self.list.set_rows(rows, keep_id=self.current_message_id)
        self.list_sub.setText(f"{len(rows)} 条" if rows else "")
        self._update_counts()
        self.reload_sidebar_counts_only()

    def reload_sidebar_counts_only(self):
        stats = self.store.folder_stats()
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            data = item.data(0, Qt.ItemDataRole.UserRole)
            if data and data[0] == "folder":
                unread, _ = stats.get(data[1], (0, 0))
                item.setText(1, str(unread) if unread else "")
            elif data and data[0] == "view":
                key = data[1]
                if key == "inbox_all":
                    n = self.store.unread_total()
                elif key == "unread":
                    n = self.store.count_messages("unread")
                elif key == "flagged":
                    n = self.store.count_messages("flagged")
                elif key == "attach":
                    n = self.store.count_messages("attach")
                else:
                    n = self.store.count_messages("all")
                item.setText(1, str(n) if n else "")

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
        if trash is not None and int(row["folder_id"]) != int(trash["id"]):
            self.store.move_message(row["id"], trash["id"])
            if int(row.get("uid") or 0) > 0:
                task = workers.submit(workers.server_action, self.store, row["id"], "move", trash["name"])
                self._track(task)
            self.set_status("已移到「已删除」")
        else:
            self.store.delete_message(row["id"])
            self.set_status("已删除")
        self.current_row = None
        self.current_message_id = None
        self._rendered_id = None
        self.store.refresh_counts()
        self.reload_messages()
        self.reload_sidebar()

    def show_images(self):
        if not self.current_row:
            return
        self.reader.allow_remote = True
        self.reader.show_mail(self.current_row, self.current_row.get("body_html") or "",
                              self.current_row.get("body_text") or "")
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
            self.add_account()
            return
        dlg = ComposeDialog(self.store, self.current_account_id, parent=self)
        dlg.sent.connect(self._after_send)
        dlg.exec()

    def reply(self, all_recipients: bool = False):
        row = self.current_row
        if not row:
            return
        account_id = row["account_id"]
        quote = self._quote(row)
        subj = row.get("subject") or ""
        if not re.match(r"^(re|回复)\s*[:：]", subj, re.IGNORECASE):
            subj = "Re: " + subj
        to = row.get("from_addr") or ""
        cc = ""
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
    def add_account(self):
        dlg = AccountDialog(self.store, None, self)
        if dlg.exec():
            self.reload_sidebar()
            self.reload_messages()
            self.set_status("账户已添加，正在收取邮件…")
            acc_id = getattr(dlg, "accepted_id", None)
            if acc_id:
                self.sync_account(acc_id)

    def edit_account(self):
        accounts = self.store.accounts()
        if not accounts:
            self.add_account()
            return
        current = self.current_row["account_id"] if self.current_row else accounts[0]["id"]
        acc = self.store.account(current)
        dlg = AccountDialog(self.store, dict(acc), self)
        if dlg.exec():
            self.reload_sidebar()
            self.sync_account(current)

    def manage_rules(self):
        dlg = RulesDialog(self.store, self)
        dlg.applied.connect(self.reload_messages)
        dlg.exec()
        self.reload_messages()

    def show_about(self):
        AboutDialog(self).exec()

    # ------------------------------------------------------------ 同步
    def _track(self, task):
        self.tasks.add(task)

        def cleanup(_=None):
            self.tasks.discard(task)

        task.signals.done.connect(cleanup)
        task.signals.failed.connect(cleanup)

    def sync_account(self, account_id: int):
        acc = self.store.account(account_id)
        if acc is None:
            return
        task = workers.submit(workers.sync_account, self.store, account_id)
        self._track(task)
        self.set_status(f"正在收取 {acc['email']} …")
        task.signals.progress.connect(self.set_status)
        task.signals.done.connect(self._on_sync_done)
        task.signals.failed.connect(lambda m, e=acc["email"]: self._on_sync_fail(e, m))

    def sync_all(self):
        accounts = self.store.accounts()
        if not accounts:
            self.add_account()
            return
        self.btn_refresh.setEnabled(False)
        self.set_status(f"正在收取 {len(accounts)} 个账户…")
        self._pending = len(accounts)
        self._new_total = 0
        for acc in accounts:
            task = workers.submit(workers.sync_account, self.store, acc["id"])
            self._track(task)
            task.signals.progress.connect(self.set_status)
            task.signals.done.connect(self._on_sync_done)
            task.signals.failed.connect(lambda m, e=acc["email"]: self._on_sync_fail(e, m))

    def _on_sync_done(self, result: dict):
        new = int(result.get("new") or 0)
        self._new_total = getattr(self, "_new_total", 0) + new
        self._pending = max(0, getattr(self, "_pending", 1) - 1)
        self.store.refresh_counts()
        self.reload_sidebar()
        self.reload_messages_quiet()
        self.btn_refresh.setEnabled(True)
        if self._pending == 0:
            stamp = self.store.get_setting("last_sync", "")
            self.set_status(f"收取完成，新增 {self._new_total} 封（{stamp}）")
            if new and self.tray is not None:
                self.tray.showMessage("新邮件", f"收到 {self._new_total} 封新邮件",
                                      QSystemTrayIcon.MessageIcon.Information, 4000)
            self._new_total = 0

    def _on_sync_fail(self, email: str, message: str):
        self._pending = max(0, getattr(self, "_pending", 1) - 1)
        self.btn_refresh.setEnabled(True)
        self.set_status(f"{email} 收取失败：{message}")

    def _reset_auto_timer(self):
        minutes = int(self.store.get_setting("auto_sync_min", "5") or 5)
        if minutes <= 0:
            self.auto_timer.stop()
        else:
            self.auto_timer.start(minutes * 60 * 1000)

    # ------------------------------------------------------------ 杂项
    def set_status(self, text: str):
        self.status_label.setText(text)

    def _set_reader_enabled(self, enabled: bool):
        for btn in (self.btn_reply, self.btn_forward, self.btn_star,
                    self.btn_unread, self.btn_delete):
            btn.setEnabled(enabled)

    def _show_from_tray(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self._show_from_tray()

    def _quit(self):
        if self.tray is not None:
            self.tray.hide()
        QApplication_quit()

    def closeEvent(self, event):  # noqa: N802
        if self.tray is not None and self.tray.isVisible():
            event.ignore()
            self.hide()
            self.tray.showMessage(APP_NAME, "已最小化到托盘，仍在后台收取邮件。",
                                  QSystemTrayIcon.MessageIcon.Information, 2500)
            return
        super().closeEvent(event)


def QApplication_quit():
    from PyQt6.QtWidgets import QApplication

    QApplication.quit()
