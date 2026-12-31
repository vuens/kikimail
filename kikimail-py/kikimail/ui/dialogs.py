"""账户、规则、写信、关于 等对话框。"""

from __future__ import annotations

import os
import re
import time

from PyQt6.QtCore import QSize, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import (
    QColor, QDesktopServices, QFont, QIcon, QKeySequence, QPalette, QTextCharFormat,
    QTextCursor, QTextListFormat,
)
from PyQt6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QColorDialog, QComboBox, QDialog, QFileDialog,
    QFormLayout, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QInputDialog, QKeySequenceEdit, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea,
    QSpinBox, QStackedWidget, QTableWidget, QTableWidgetItem, QTabWidget, QTextEdit, QVBoxLayout,
    QWidget,
)

from .. import (
    autobackup, backup, lock, mailto as mailto_mod, netproxy, oauth, rulepack, secret,
    urlsafe, workers,
)
from ..config import DEFAULT_COLORS, PROVIDERS, guess_provider, pick_account_color
from ..mailparse import fmt_full_date
from ..netmail import ROLE_LABEL
from ..rules import ACTIONS, FIELDS, OPS, describe_rule
from ..version import APP_NAME, APP_NAME_CN, APP_BUILD, APP_VERSION
from ..webdav import WebDavClient, WebDavError
from . import theme
from .widgets import dot_icon


def dialog_text_color(parent=None) -> QColor:
    """取当前生效主题的正文色。

    对话框里的 QListWidgetItem 以前写死了深色字，暗黑主题下就是黑底黑字。
    """
    pal = getattr(parent, "p", None)
    if not isinstance(pal, dict) or "text" not in pal:
        pal = theme.resolve(None)
    return QColor(pal.get("text", "#1e2430"))



# ------------------------------------------------------------------ 账户

# 收信范围：0 表示服务器上有多少收多少（SEARCH ALL），其余按天算
SYNC_SPANS = [
    ("全部邮件", 0),
    ("最近 30 天", 30),
    ("最近 1 年", 365),
    ("最近 2 年", 730),
    ("最近 3 年", 1095),
    ("最近 5 年", 1825),
    ("最近 10 年", 3650),
]


def _probe_proxy_task(url: str, progress=None) -> dict:
    """后台测代理（workers 的 done 只吃 dict，这里包一层）。"""
    ok, seconds, msg = netproxy.probe(url)
    return {"ok": ok, "seconds": seconds, "msg": msg}


class OAuthClientsPanel(QWidget):
    """授权应用凭据表单（Google / Microsoft 各一份）+ 代理。塞进「邮箱设置 → 授权登录」页里用。"""

    def __init__(self, parent=None, focus: str = "", show_tip: bool = True,
                 store=None, dialog=None):
        super().__init__(parent)
        self.store = store
        self.dialog = dialog
        self._proxy_task = None
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        if show_tip:
            tip = QLabel("客户端 ID 已经内置好，一般不用自己注册：Google 只补一个客户端密钥 + 代理，"
                         "Microsoft 什么都不用填。一份凭据能授权多个同类型邮箱，"
                         "每个账户各点一次授权，token 分开存；内容只存在本机。")
            tip.setObjectName("sub")
            tip.setWordWrap(True)
            root.addWidget(tip)

        # 代理放在最上面：Google 直连不通，先把它填好、测通了再授权
        root.addWidget(self._build_proxy())
        self.state = QLabel("")
        self.state.setObjectName("sub")
        self.state.setWordWrap(True)
        self.state.setVisible(False)
        root.addWidget(self.state)


        clients = oauth.load_clients()
        self.fields: dict[str, tuple[QLineEdit, QLineEdit]] = {}
        self.go_btns: dict[str, QPushButton] = {}
        for name, meta in oauth.PROVIDERS.items():
            cfg = clients.get(name) or {}
            box = QFrame()
            lay = QVBoxLayout(box)
            lay.setContentsMargins(0, 6, 0, 6)
            lay.setSpacing(6)

            head = QHBoxLayout()
            label = QLabel(meta["label"])
            label.setObjectName("h2")
            head.addWidget(label)
            head.addStretch(1)
            console = QPushButton("打开控制台")
            console.clicked.connect(lambda _=False, url=meta["console"]: QDesktopServices.openUrl(QUrl(url)))
            head.addWidget(console)
            lay.addLayout(head)

            form = QFormLayout()
            form.setHorizontalSpacing(12)
            form.setVerticalSpacing(6)
            cid = QLineEdit(oauth.custom_client_of(name)[0])
            cid.setPlaceholderText("留空＝用内置的（不显示）；想用自己的填自己的")
            csec = QLineEdit(cfg.get("client_secret") or "")
            csec.setEchoMode(QLineEdit.EchoMode.Password)
            if name == "microsoft":
                # 名字照抄 Azure 门户，免得对着「应用程序(客户端) ID / 值 / 机密 ID」猜
                cid.setPlaceholderText("留空＝用内置的；要自备就填「应用程序(客户端) ID」（GUID）")
                form.addRow("应用程序(客户端) ID", cid)
                note = QLabel("内置那份没密钥、也不用回调地址；「值」「机密 ID」都是密钥，公共客户端用不上。")
                note.setObjectName("sub")
                note.setWordWrap(True)
                form.addRow("", note)
            else:
                cid.setPlaceholderText("留空＝用内置的（不显示）；想用自己的填自己的客户端 ID")
                csec.setPlaceholderText("客户端密钥，GOCSPX- 开头（Google 必填）")
                form.addRow("客户端 ID", cid)
                form.addRow("客户端密钥", csec)
                note = QLabel("内置的客户端 ID 不显示明文；别人要换成自己申请的那份，把两格都填上就行。")
                note.setObjectName("sub")
                note.setWordWrap(True)
                form.addRow("", note)
            lay.addLayout(form)

            steps = QLabel(meta["help"])
            steps.setObjectName("sub")
            steps.setWordWrap(True)
            lay.addWidget(steps)

            go_row = QHBoxLayout()
            go = QPushButton("直接授权登录" if name == "google" else "设备码登录")
            go.setMinimumHeight(30)
            go.setToolTip("凭据填好、代理测通之后，点这里一步开浏览器授权，不用再来回切页签")
            go.clicked.connect(lambda _=False, p=name: self._authorize(p))
            go_row.addWidget(go)
            self.go_btns[name] = go
            lay.addLayout(go_row)

            root.addWidget(box)
            self.fields[name] = (cid, csec)

        if focus in self.fields:
            self.fields[focus][0].setFocus()
        elif focus == "proxy":
            self.proxy_host.setFocus()

    # --- 代理
    def _build_proxy(self) -> QWidget:
        box = QFrame()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 6, 0, 6)
        lay.setSpacing(6)

        head = QHBoxLayout()
        title = QLabel("代理（Google 授权需要，直连通常连不上）")
        title.setObjectName("h2")
        head.addWidget(title)
        head.addStretch(1)
        sys_btn = QPushButton("用系统代理")
        sys_btn.setToolTip("从 Windows「Internet 选项」里读出本机代理，例如 127.0.0.1:7897")
        sys_btn.clicked.connect(self.on_system_proxy)
        head.addWidget(sys_btn)
        lay.addLayout(head)

        row = QHBoxLayout()
        row.setSpacing(6)
        self.proxy_host = QLineEdit(netproxy.proxy_host_of(
            netproxy.proxy_url(self.store) if self.store else ""))
        self.proxy_host.setPlaceholderText("地址，如 127.0.0.1")
        self.proxy_port = QSpinBox()
        self.proxy_port.setRange(0, 65535)
        self.proxy_port.setValue(netproxy.proxy_port_of(
            netproxy.proxy_url(self.store) if self.store else "") or 0)
        self.proxy_port.setFixedWidth(96)
        self.proxy_port.setSpecialValueText("端口")
        btn_test = QPushButton("测试")
        btn_test.setFixedWidth(64)
        btn_test.clicked.connect(self.on_proxy_test)
        row.addWidget(self.proxy_host, 1)
        row.addWidget(self.proxy_port)
        row.addWidget(btn_test)
        lay.addLayout(row)

        self.proxy_state = QLabel("")
        self.proxy_state.setObjectName("sub")
        self.proxy_state.setWordWrap(True)
        lay.addWidget(self.proxy_state)

        self.proxy_host.editingFinished.connect(self.on_proxy_test)
        self.proxy_port.editingFinished.connect(self.on_proxy_test)
        self._refresh_proxy_state()
        return box

    def proxy_value(self) -> str:
        host = self.proxy_host.text().strip()
        port = int(self.proxy_port.value() or 0)
        if not host:
            return ""
        if not host.startswith("http://") and not host.startswith("socks"):
            host = "http://" + host
        return f"{host}:{port}" if port else host

    def _refresh_proxy_state(self):
        saved = netproxy.proxy_url(self.store) if self.store else ""
        sys_url = netproxy.system_proxy()
        if saved:
            self.proxy_state.setText(f"当前用：{saved}")
        elif sys_url:
            self.proxy_state.setText(f"没单独填，跟系统代理：{sys_url}（想固定下来就在上面填一致的地址）")
        else:
            self.proxy_state.setText("没填代理时直连；连不上再填。")

    def on_system_proxy(self):
        url = netproxy.system_proxy()
        if not url:
            self.proxy_state.setText("⚠ 系统里没开代理（Internet 选项 → 连接 → 局域网设置）")
            return
        self.proxy_host.setText(netproxy.proxy_host_of(url))
        self.proxy_port.setValue(netproxy.proxy_port_of(url) or 0)
        self.on_proxy_test()

    def on_proxy_test(self):
        url = self.proxy_value()
        if not url:
            self._refresh_proxy_state()
            return
        self.proxy_state.setText("正在测代理…")
        self.proxy_state.setStyleSheet("")
        self._proxy_task = workers.submit(_probe_proxy_task, url)
        self._proxy_task.signals.done.connect(self._on_proxy_probe)
        self._proxy_task.signals.failed.connect(
            lambda msg: self.proxy_state.setText(f"❌ {msg}"))

    def _on_proxy_probe(self, result: dict):
        ok = bool(result.get("ok"))
        seconds = float(result.get("seconds") or 0)
        msg = result.get("msg") or ""
        if not ok:
            self.proxy_state.setStyleSheet("color:#e2564d;")
            self.proxy_state.setText(f"❌ 代理不通：{msg}")
            return
        if self.store:
            self.store.set_setting("proxy_url", self.proxy_value())
            netproxy.install(self.store)
        self.proxy_state.setStyleSheet("color:#39c46e; font-weight:600;")
        self.proxy_state.setText(f"✅ 代理可用：{msg}，{seconds:.2f}s（已保存，授权就走它）")

    def _authorize(self, prov: str):
        """填完这里直接开授权：先落盘凭据，再让账户页去走登录流程。"""
        self.state.setVisible(True)
        if not self.save():
            return
        client_id, client_secret = oauth.client_of(prov)
        label = oauth.PROVIDERS[prov]["label"]
        if not client_id:
            self.state.setText(f"⚠ 先把 {label} 的客户端 ID 填上")
            self.fields[prov][0].setFocus()
            return
        if prov == "google" and not client_secret:
            self.state.setText("⚠ Google 还要客户端密钥（GOCSPX- 开头那串），填上再点")
            self.fields[prov][1].setFocus()
            return
        if self.dialog is None or not hasattr(self.dialog, "_oauth_start"):
            self.state.setText("凭据已保存：回到账户页点「授权登录」就能用了")
            return
        self.state.setText("")
        self.dialog._oauth_start(prov)

    def save(self) -> bool:
        data = oauth.load_clients()
        for name, (cid, csec) in self.fields.items():
            cid_text = cid.text().strip()
            sec_text = csec.text().strip()
            if cid_text:
                problem = oauth.check_client_id(name, cid_text)
                if problem:
                    QMessageBox.warning(self, "客户端 ID 不对", problem)
                    cid.setFocus()
                    cid.selectAll()
                    return False
            if name == "microsoft" and oauth._GUID_RE.match(sec_text):
                QMessageBox.warning(
                    self, "两个框填反了",
                    "「客户端密钥」里填的是 GUID，那其实是客户端 ID。\n"
                    "客户端 ID 填上面那一格，密钥这一版直接留空（公共客户端不需要密钥）。")
                csec.setFocus()
                csec.selectAll()
                return False
            data[name] = {
                "client_id": cid_text,
                "client_secret": sec_text,
            }
        oauth.save_clients(data)
        return True


class OAuthClientsDialog(QDialog):
    """老入口：独立的授权应用设置窗口（现在主入口已挪进「邮箱设置 → 授权登录」页）。"""

    def __init__(self, parent=None, focus: str = ""):
        super().__init__(parent)
        self.setWindowTitle("授权应用设置 · " + APP_NAME)
        self.setMinimumWidth(620)
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(10)

        title = QLabel("授权登录用的应用凭据")
        title.setObjectName("h1")
        root.addWidget(title)

        self.panel = OAuthClientsPanel(self, focus=focus)
        root.addWidget(self.panel, 1)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        ok = QPushButton("保存")
        ok.setObjectName("primary")
        ok.clicked.connect(self.on_save)
        btns.addWidget(cancel)
        btns.addWidget(ok)
        root.addLayout(btns)

    def on_save(self):
        if self.panel.save():
            self.accept()


class SignatureEditor(QWidget):
    """签名的可视化编辑：加粗 / 斜体 / 下划线 / 字号 / 颜色 / 对齐 / 列表 / 链接 / 清除。

    存的还是账户 signature 那一列：带标签就当富文本，纯文字就当纯文本——老数据照旧能用。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(4)

        def tool(text: str, tip: str, slot, width: int = 30) -> QPushButton:
            btn = QPushButton(text)
            btn.setObjectName("ghost")
            btn.setFixedSize(width, 28)
            btn.setToolTip(tip)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(slot)
            bar.addWidget(btn)
            return btn

        self.btn_bold = tool("B", "加粗", lambda: self.toggle("bold"))
        f = QFont(self.btn_bold.font())
        f.setBold(True)
        self.btn_bold.setFont(f)
        self.btn_italic = tool("I", "斜体", lambda: self.toggle("italic"))
        f = QFont(self.btn_italic.font())
        f.setItalic(True)
        self.btn_italic.setFont(f)
        self.btn_underline = tool("U", "下划线", lambda: self.toggle("underline"))
        f = QFont(self.btn_underline.font())
        f.setUnderline(True)
        self.btn_underline.setFont(f)

        bar.addSpacing(6)
        self.size_box = QComboBox()
        self.size_box.setFixedWidth(74)
        self.size_box.setToolTip("字号")
        for pt in (9, 10, 12, 14, 16, 18, 22):
            self.size_box.addItem(f"{pt} pt", pt)
        self.size_box.setCurrentIndex(2)
        self.size_box.activated.connect(lambda _i: self.apply_size())
        bar.addWidget(self.size_box)

        self.color_btn = tool("A", "文字颜色", self.pick_color, 30)
        self.btn_clear_color = tool("⨯", "颜色恢复默认", lambda: self.apply_color(None), 26)

        bar.addSpacing(6)
        tool("≡", "左对齐", lambda: self.set_align(Qt.AlignmentFlag.AlignLeft))
        tool("≣", "居中", lambda: self.set_align(Qt.AlignmentFlag.AlignHCenter))
        tool("•", "无序列表", self.make_list)
        tool("🔗", "插入链接", self.insert_link, 34)
        tool("清", "清除格式", self.clear_format, 34)
        bar.addStretch(1)
        lay.addLayout(bar)

        self.edit = QTextEdit()
        self.edit.setAcceptRichText(True)
        self.edit.setPlaceholderText("签名（可选）：可以加粗、改字号、插链接，写信时自动带在正文末尾")
        self.edit.setMinimumHeight(110)
        self.edit.setMaximumHeight(170)
        lay.addWidget(self.edit)

    # --- 光标格式
    def _merge(self, fmt: QTextCharFormat):
        cursor = self.edit.textCursor()
        if not cursor.hasSelection():
            cursor.select(QTextCursor.SelectionType.WordUnderCursor)
        cursor.mergeCharFormat(fmt)
        self.edit.mergeCurrentCharFormat(fmt)
        self.edit.setFocus()

    def toggle(self, name: str):
        fmt = QTextCharFormat()
        current = self.edit.currentCharFormat()
        if name == "bold":
            fmt.setFontWeight(QFont.Weight.Normal if current.fontWeight() >= QFont.Weight.Bold
                              else QFont.Weight.Bold)
        elif name == "italic":
            fmt.setFontItalic(not current.fontItalic())
        elif name == "underline":
            fmt.setFontUnderline(not current.fontUnderline())
        self._merge(fmt)

    def apply_size(self):
        pt = self.size_box.currentData() or 12
        fmt = QTextCharFormat()
        fmt.setFontPointSize(float(pt))
        self._merge(fmt)

    def pick_color(self):
        color = QColorDialog.getColor(self.edit.textColor(), self, "签名文字颜色")
        if color.isValid():
            self.apply_color(color)

    def apply_color(self, color: QColor | None):
        fmt = QTextCharFormat()
        if color is None:
            fmt.setForeground(QColor(self.palette().color(QPalette.ColorRole.WindowText)))
        else:
            fmt.setForeground(color)
        self._merge(fmt)

    def set_align(self, flag):
        self.edit.setAlignment(flag)
        self.edit.setFocus()

    def make_list(self):
        cursor = self.edit.textCursor()
        cursor.createList(QTextListFormat.Style.ListDisc)
        self.edit.setTextCursor(cursor)

    def insert_link(self):
        text = self.edit.textCursor().selectedText() or "链接文字"
        url, ok = QInputDialog.getText(self, "插入链接", "网址（http:// 开头）：", text="https://")
        url = (url or "").strip()
        if not ok or not url:
            return
        self.edit.textCursor().insertHtml(
            f'<a href="{url.replace(chr(34), "")}">{text}</a>')

    def clear_format(self):
        self.edit.setCurrentCharFormat(QTextCharFormat())
        self.edit.setFocus()

    # --- 存取
    def value(self) -> str:
        """有内容就存 HTML（保留粗体、字号、链接）；空就存空串。"""
        if not self.edit.toPlainText().strip():
            return ""
        return self.edit.toHtml()

    def set_value(self, raw: str):
        raw = raw or ""
        if "<" in raw and ">" in raw:
            self.edit.setHtml(raw)
        else:
            self.edit.setPlainText(raw)


class AppPasswordDialog(QDialog):
    """Gmail「应用专用密码」获取说明：别人拿到客户端也能照着走，不用来回问。"""

    URL = "https://myaccount.google.com/apppasswords"

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Gmail 应用专用密码怎么拿")
        self.resize(640, 520)
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(12)

        head = QLabel("Gmail 用「应用专用密码」登录，不需要 Google 授权")
        head.setStyleSheet("font-size:17px; font-weight:600;")
        root.addWidget(head)

        steps = QLabel(
            "1. 浏览器打开 https://myaccount.google.com/apppasswords （先登录要添加的那个 Gmail）。\n"
            "2. 如果提示要先开两步验证：点过去开（手机号/验证器都行），开完再回到上一页。\n"
            "3. 在「应用名称」里随便填一个，比如“KikiMail”，点「创建」。\n"
            "4. Google 会弹出 16 位密码（形如 abcd efgh ijkl mnop），复制它。\n"
            "5. 回到 KikiMail：邮箱地址照填，把这个 16 位密码粘进「密码/授权码」，点「测试连接」——绿标就保存。\n"
            "\n"
            "注意：\n"
            "· 带空格没关系，程序会自己去掉；不要用 Gmail 的登录密码，那个一定失败。\n"
            "· 一个密码对应一台设备，删了应用再建一条就行，互不影响。\n"
            "· 开了两步验证之后，原来的登录密码在邮件客户端里就都用不了了，必须用这串应用专用密码。\n"
            "· 想用 Google 一键授权也可以，但项目还在「测试」状态时要先把邮箱加进测试用户，否则会 403。"
        )
        steps.setWordWrap(True)
        steps.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        box = QScrollArea()
        box.setWidgetResizable(True)
        wrap = QWidget()
        inner = QVBoxLayout(wrap)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.addWidget(steps)
        inner.addStretch(1)
        box.setWidget(wrap)
        root.addWidget(box, 1)

        row = QHBoxLayout()
        open_btn = QPushButton("打开 Google 应用专用密码页")
        open_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(self.URL)))
        ok = QPushButton("知道了")
        ok.setDefault(True)
        ok.clicked.connect(self.accept)
        row.addWidget(open_btn)
        row.addStretch(1)
        row.addWidget(ok)
        root.addLayout(row)


class AccountDialog(QDialog):
    # 嵌在多账户设置窗口里时，保存完只发信号，不关自己
    saved = pyqtSignal(int)

    def __init__(self, store, account: dict | None = None, parent=None, embedded: bool = False):
        super().__init__(parent)
        self.store = store
        self.account = dict(account) if account else None
        self._manual = bool(account)
        self._task = None
        self._flow = None
        self._oauth = None
        self.embedded = embedded
        self.sync_days_value = 0
        if embedded:
            self.setWindowFlags(Qt.WindowType.Widget)   # 当普通控件用
        else:
            self.setWindowTitle(("编辑账户" if account else "添加邮箱账户") + f" · {APP_NAME}")
            # 五个分页（账号/写信/收信/其他/授权登录）放得下才不会被切掉半截
            self.setMinimumWidth(780)
            self.resize(800, 760)
        self._build()
        if account:
            self._load(account)

    def _build(self):
        root = QVBoxLayout(self)
        if self.embedded:
            root.setContentsMargins(6, 4, 6, 8)
        else:
            root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(12)

        tip_text = ("支持 Gmail、Outlook / Live / Hotmail、QQ、163、126、iCloud、自定义 IMAP 等。"
                    "Gmail 用「应用专用密码」登录（16 位，不用开授权）；Outlook 可弹浏览器授权。"
                    "密码只在本机加密保存。")
        if not self.embedded:
            title = QLabel("编辑邮箱账户" if self.account else "添加邮箱账户")
            title.setObjectName("h1")
            root.addWidget(title)
            tip = QLabel(tip_text)
            tip.setObjectName("sub")
            tip.setWordWrap(True)
            root.addWidget(tip)
        else:
            self.setToolTip(tip_text)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(9)

        self.email = QLineEdit()
        self.email.setPlaceholderText("name@live.com / name@gmail.com / name@qq.com")
        self.display = QLineEdit()
        self.display.setPlaceholderText("发信时显示的名字，可留空")
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText("密码 / 授权码 / 应用专用密码")
        self.provider_hint = QLabel("")
        self.provider_hint.setObjectName("sub")
        self.provider_hint.setWordWrap(True)
        self.provider_hint.setVisible(False)

        self.oauth_btn = QPushButton("授权登录")
        self.oauth_btn.setToolTip("Gmail / Outlook 可免密码，直接在浏览器里授权")
        self.oauth_btn.clicked.connect(self.on_oauth_login)
        self.oauth_state = QLabel("建议点左边按钮，弹窗授权、不用密码")
        self.oauth_state.setObjectName("sub")
        self.oauth_state.setWordWrap(True)
        # Gmail 默认走「应用专用密码」：右侧放一句获取说明 + 按钮，别人拿了也不用问人
        self.app_pw_hint = QLabel("")
        self.app_pw_hint.setObjectName("sub")
        self.app_pw_hint.setWordWrap(True)
        self.app_pw_hint.setVisible(False)
        self.app_pw_btn = QPushButton("如何获取应用专用密码？")
        self.app_pw_btn.setToolTip("开两步验证 → 生成 16 位应用专用密码 → 粘贴到上面的密码框")
        self.app_pw_btn.clicked.connect(lambda: AppPasswordDialog(self).exec())
        self.app_pw_btn.setVisible(False)
        self.show_oauth_btn = QPushButton("（可选）用 Google 授权登录")
        self.show_oauth_btn.setFlat(True)
        self.show_oauth_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.show_oauth_btn.setToolTip("项目还在「测试」状态时只有白名单账号能授权；不在名单里就用应用专用密码")
        self.show_oauth_btn.clicked.connect(self._toggle_oauth_row)
        self.show_oauth_btn.setVisible(False)
        # 客户端 ID 点不再摆在账号页：默认用内置的，要换的自己到「授权登录」页去填
        self.client_btn = None
        # 代理：Google 直连不通，单独给个入口，点开就是填地址+端口、测通亮绿标
        self.proxy_btn = QPushButton("代理…")
        self.proxy_btn.setToolTip("填代理地址和端口，填完自动测试；测出绿标再点「用 Google 登录」")
        self.proxy_btn.clicked.connect(self.on_edit_proxy)
        # 设备码单独给一格大字，免得埋在说明文字里看不见
        self.device_box = QLineEdit()
        self.device_box.setReadOnly(True)
        self.device_box.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.device_box.setStyleSheet("font-size:22px; font-weight:600; letter-spacing:4px;")
        self.device_box.setToolTip("微软给的设备码，复制它去浏览器里粘贴（不是手机验证器上的 6 位数字）")
        self.device_box.setVisible(False)
        self._device_row_label = None

        self.imap_host = QLineEdit()
        self.imap_port = QSpinBox()
        self.imap_port.setRange(1, 65535)
        self.imap_port.setValue(993)
        self.smtp_host = QLineEdit()
        self.smtp_port = QSpinBox()
        self.smtp_port.setRange(1, 65535)
        self.smtp_port.setValue(465)
        self.smtp_mode = QComboBox()
        self.smtp_mode.addItems(["SSL（465）", "STARTTLS（587）"])
        self.sync_span = QComboBox()
        for label, days in SYNC_SPANS:
            self.sync_span.addItem(label, days)
        self.sync_span.setCurrentIndex(0)   # 默认收全部，免得只收到最近一小截
        self.signature = SignatureEditor()

        imap_row = QHBoxLayout()
        imap_row.addWidget(self.imap_host, 1)
        imap_row.addWidget(self.imap_port)
        smtp_row = QHBoxLayout()
        smtp_row.addWidget(self.smtp_host, 1)
        smtp_row.addWidget(self.smtp_port)
        mode_row = QHBoxLayout()
        mode_row.addWidget(self.smtp_mode)
        sync_row = QHBoxLayout()
        sync_row.addWidget(self.sync_span)
        sync_hint = QLabel("「全部邮件」才收服务器的老信")
        sync_hint.setObjectName("sub")
        sync_hint.setWordWrap(True)
        sync_row.addWidget(sync_hint, 1)

        form.addRow("邮箱地址", self.email)
        form.addRow("显示名称", self.display)
        form.addRow("密码/授权码", self.password)
        self.app_pw_row = QHBoxLayout()
        self.app_pw_row.addWidget(self.app_pw_btn)
        self.app_pw_row.addWidget(self.show_oauth_btn)
        self.app_pw_row.addStretch(1)
        self.app_pw_widget = self._wrap(self.app_pw_row)
        form.addRow("获取密码", self.app_pw_widget)
        self.app_pw_label = form.labelForField(self.app_pw_widget)
        # 说明单独占一整行，别跟按钮挤在同一格里被压成窄条
        form.addRow("", self.app_pw_hint)
        self.app_pw_widget.setVisible(False)
        self.app_pw_hint.setVisible(False)
        oauth_row = QHBoxLayout()
        oauth_row.addWidget(self.oauth_btn)
        oauth_row.addWidget(self.proxy_btn)
        oauth_row.addStretch(1)
        self.oauth_row_widget = self._wrap(oauth_row)
        form.addRow("授权登录", self.oauth_row_widget)
        self.oauth_row_label = form.labelForField(self.oauth_row_widget)
        # 授权状态说明单独占一整行：塞在按钮右边会被挤成窄条、字都折行
        form.addRow("", self.oauth_state)
        form.addRow("设备码", self.device_box)
        form.addRow("", self.provider_hint)
        self._device_row_label = form.labelForField(self.device_box)
        self._show_device("", False)
        form.addRow("IMAP 服务器", self._wrap(imap_row))
        form.addRow("SMTP 服务器", self._wrap(smtp_row))
        form.addRow("发信加密", self._wrap(mode_row))
        form.addRow("收信范围", self._wrap(sync_row))

        # 账户颜色：每个账户一个圆点色，默认自动挑没被占用的
        used = [
            (a["color"] or "")
            for a in self.store.accounts()
            if not self.account or a["id"] != self.account.get("id")
        ]
        self.color_value = (self.account or {}).get("color") or pick_account_color(used)
        self.color_btns: dict[str, QPushButton] = {}
        color_row = QHBoxLayout()
        color_row.setSpacing(6)
        color_row.setContentsMargins(0, 0, 0, 0)
        for color in DEFAULT_COLORS:
            btn = QPushButton()
            btn.setCheckable(True)
            btn.setFixedSize(20, 20)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(color)
            btn.clicked.connect(lambda _=False, c=color: self._set_color(c))
            color_row.addWidget(btn)
            self.color_btns[color] = btn
        color_row.addStretch(1)
        form.addRow("账户颜色", self._wrap(color_row))
        self._set_color(self.color_value)

        self.status = QLabel("")
        self.status.setObjectName("sub")
        self.status.setWordWrap(True)

        # 像邮箱大师那样分四个 tab：账号 / 写信 / 收信 / 其他
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(False)   # documentMode 会把 tab 压扁，不好点
        # 五个分页在窄窗口里放不下时给左右箭头，别把「授权登录」直接切掉半截
        self.tabs.setUsesScrollButtons(True)
        self.tabs.tabBar().setExpanding(False)
        self.tabs.tabBar().setMinimumHeight(44)
        self.tabs.setMinimumHeight(430)

        # --- 账号
        account_page = QWidget()
        acc_lay = QVBoxLayout(account_page)
        acc_lay.setContentsMargins(18, 18, 18, 16)
        acc_lay.setSpacing(14)
        head_acc = QLabel("这个邮箱怎么连、怎么显示")
        head_acc.setObjectName("section")
        acc_lay.addWidget(head_acc)
        acc_lay.addLayout(form)
        acc_lay.addStretch(1)
        self.tabs.addTab(account_page, "账号")

        # --- 写信
        write_page = QWidget()
        write_lay = QVBoxLayout(write_page)
        write_lay.setContentsMargins(18, 18, 18, 16)
        write_lay.setSpacing(12)
        head_write = QLabel("写信时的默认行为")
        head_write.setObjectName("section")
        write_lay.addWidget(head_write)
        write_form = QFormLayout()
        write_form.setVerticalSpacing(12)
        write_form.addRow("签名", self.signature)
        write_lay.addLayout(write_form)
        self.reply_quote = QCheckBox("回复时引上原文（关掉就只留空正文）")
        self.reply_quote.setChecked(self.store.get_setting("reply_quote", "1") == "1")
        write_lay.addWidget(self.reply_quote)
        self.send_confirm = QCheckBox("发送成功后弹提示")
        self.send_confirm.setChecked(self.store.get_setting("send_toast", "1") == "1")
        write_lay.addWidget(self.send_confirm)
        write_lay.addStretch(1)
        self.tabs.addTab(write_page, "写信")

        # --- 收信
        recv_page = QWidget()
        recv_lay = QVBoxLayout(recv_page)
        recv_lay.setContentsMargins(18, 18, 18, 16)
        recv_lay.setSpacing(12)
        head_recv = QLabel("收信怎么处理")
        head_recv.setObjectName("section")
        recv_lay.addWidget(head_recv)

        self.auto_images = QCheckBox("自动加载邮件正文图片（默认开；关掉后远程图片会被拦，可点「显示图片」手动放行）")
        self.auto_images.setChecked(self.store.get_setting("auto_load_images", "1") == "1")
        recv_lay.addWidget(self.auto_images)
        self.auto_attach = QCheckBox("自动加载邮件附件（打开邮件就拉到本地缓存）")
        self.auto_attach.setChecked(self.store.get_setting("auto_load_attachments", "0") == "1")
        recv_lay.addWidget(self.auto_attach)

        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setStyleSheet("color: rgba(255,255,255,0.10);")
        recv_lay.addWidget(line)

        head_rules = QLabel("分类与自动化")
        head_rules.setObjectName("section")
        recv_lay.addWidget(head_rules)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(16)
        grid.setContentsMargins(0, 4, 0, 0)
        rows = [
            ("来信分类", "规则 / 规则包：按发件人、主题、关键词自动搬文件夹", "设置", self.on_rules),
            ("标签", "改名或删掉不要的标签", "设置", self.on_labels),
            ("黑白名单", "黑名单进垃圾邮件，白名单永远不拦", "设置", self.on_senders),
            ("自动回复", "开启后对新邮件自动回一封（同发件人 24 小时一次）", "查看详情", self.on_autoreply),
            ("自动转发", "新邮件转给指定地址", "查看详情", self.on_autoforward),
        ]
        for i, (name, desc, btn_text, slot) in enumerate(rows):
            label = QLabel(name)
            f = QFont(label.font())
            f.setBold(True)
            label.setFont(f)
            label.setMinimumWidth(78)
            grid.addWidget(label, i, 0, Qt.AlignmentFlag.AlignTop)
            hint = QLabel(desc)
            hint.setObjectName("sub")
            hint.setWordWrap(True)
            grid.addWidget(hint, i, 1)
            btn = QPushButton(btn_text)
            btn.setMinimumWidth(96)
            btn.setMinimumHeight(32)
            btn.clicked.connect(slot)
            grid.addWidget(btn, i, 2, Qt.AlignmentFlag.AlignTop)
        grid.setColumnStretch(1, 1)
        recv_lay.addLayout(grid)
        recv_lay.addStretch(1)
        self.tabs.addTab(recv_page, "收信")

        # --- 其他
        other_page = QWidget()
        other_lay = QVBoxLayout(other_page)
        other_lay.setContentsMargins(18, 18, 18, 16)
        other_lay.setSpacing(12)
        head_other = QLabel("提醒与外观之外的东西")
        head_other.setObjectName("section")
        other_lay.addWidget(head_other)
        self.notify = QCheckBox("这个账户收到新邮件时提醒（弹窗 + 托盘未读）")
        self.notify.setChecked(self.store.get_setting("notify_tray", "1") == "1")
        other_lay.addWidget(self.notify)

        todo_row = QHBoxLayout()
        todo_row.setSpacing(10)
        todo_label = QLabel("定时待办提前多久提醒")
        self.todo_before = QComboBox()
        for minutes in (0, 5, 10, 30):
            self.todo_before.addItem("到点才提醒" if minutes == 0 else f"提前 {minutes} 分钟", minutes)
        cur = int(self.store.get_setting("todo_remind_before", "10") or 10)
        idx = self.todo_before.findData(cur)
        self.todo_before.setCurrentIndex(idx if idx >= 0 else 2)
        todo_row.addWidget(todo_label)
        todo_row.addWidget(self.todo_before, 1)
        other_lay.addLayout(todo_row)
        shortcuts_row = QHBoxLayout()
        shortcuts_row.setSpacing(10)
        btn_short = QPushButton("快捷键设置…")
        btn_short.setMinimumHeight(32)
        btn_short.setToolTip("改快捷键，冲突会当场标红")
        btn_short.clicked.connect(self.on_shortcuts)
        shortcuts_row.addWidget(btn_short)
        shortcuts_hint = QLabel("写邮件、回复、收取、搜索等快捷键都能改")
        shortcuts_hint.setObjectName("sub")
        shortcuts_row.addWidget(shortcuts_hint, 1)
        other_lay.addLayout(shortcuts_row)
        other_lay.addStretch(1)
        self.tabs.addTab(other_page, "其他")

        # --- 授权登录（原「系统设置 → 授权应用设置」搬到这里，成了邮箱设置的第五个 tab）
        oauth_page = QWidget()
        oauth_page.setObjectName("tabpage")
        oauth_lay = QVBoxLayout(oauth_page)
        oauth_lay.setContentsMargins(18, 18, 18, 16)
        oauth_lay.setSpacing(12)

        head_oauth = QLabel("这个账户怎么登录")
        head_oauth.setObjectName("section")
        oauth_lay.addWidget(head_oauth)
        self.oauth_tab_state = QLabel("未授权：可以直接用密码收发，也可以走浏览器授权")
        self.oauth_tab_state.setObjectName("sub")
        self.oauth_tab_state.setWordWrap(True)
        oauth_lay.addWidget(self.oauth_tab_state)
        go_btn = QPushButton("一步授权登录")
        go_btn.setMinimumHeight(34)
        go_btn.setToolTip("弹浏览器让你登一次，KikiMail 只存 token，不存密码；缺凭据/代理会自动跳到下面那格")
        go_btn.clicked.connect(self.on_oauth_login)
        oauth_lay.addWidget(go_btn, 0, Qt.AlignmentFlag.AlignLeft)

        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setObjectName("hline")
        oauth_lay.addWidget(line)

        head_app = QLabel("应用凭据（全机共用一份，多个同类型邮箱都用它）")
        head_app.setObjectName("section")
        oauth_lay.addWidget(head_app)
        self.oauth_panel = OAuthClientsPanel(oauth_page, store=self.store, dialog=self)
        oauth_lay.addWidget(self.oauth_panel)
        oauth_lay.addStretch(1)
        self.oauth_page = oauth_page
        self.tabs.addTab(oauth_page, "授权登录")
        # 五个 tab 按内容宽度排，别均分——均分会把最后一个挤出可视区、页面也被撑宽导致文字被裁
        self.tabs.tabBar().setExpanding(False)
        self.tabs.setUsesScrollButtons(False)

        # 表单放进滚动区：屏幕矮的时候不会把按钮挤出去，也不会把两列压得字被裁
        inner = QWidget()
        inner_lay = QVBoxLayout(inner)
        inner_lay.setContentsMargins(0, 0, 8, 0)
        inner_lay.setSpacing(10)
        inner_lay.addWidget(self.tabs, 1)
        inner_lay.addStretch(1)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea{background:transparent;border:none;}"
                                  "QScrollArea > QWidget > QWidget{background:transparent;}")
        self.scroll.setWidget(inner)
        root.addWidget(self.scroll, 1)
        # 状态行放在滚动区外面、按钮上面：按了保存/测试没成，一眼能看见原因，不会被卷走
        self.status.setMinimumHeight(22)
        self.status.setStyleSheet("font-size:13px;")
        root.addWidget(self.status)

        buttons = QHBoxLayout()
        self.btn_test = QPushButton("测试连接")
        self.btn_test.clicked.connect(self.on_test)
        self.btn_save = QPushButton("保存")
        self.btn_save.setObjectName("primary")
        self.btn_save.clicked.connect(self.on_save)
        buttons.addWidget(self.btn_test)
        buttons.addStretch(1)
        if not self.embedded:
            btn_cancel = QPushButton("取消")
            btn_cancel.clicked.connect(self.reject)
            buttons.addWidget(btn_cancel)
        buttons.addWidget(self.btn_save)
        root.addLayout(buttons)

        self.email.editingFinished.connect(self._fill_provider)
        self.email.editingFinished.connect(self._refresh_oauth_label)
        self._refresh_oauth_label()

    def _set_color(self, color: str):
        self.color_value = color
        edge = self.palette().color(QPalette.ColorRole.WindowText).name()
        for c, btn in self.color_btns.items():
            checked = c.lower() == str(color).lower()
            btn.setChecked(checked)
            border = f"2px solid {edge}" if checked else "2px solid transparent"
            btn.setStyleSheet(f"QPushButton{{background:{c};border:{border};border-radius:10px}}")

    @staticmethod
    def _wrap(layout) -> QWidget:
        w = QWidget()
        layout.setContentsMargins(0, 0, 0, 0)
        w.setLayout(layout)
        return w

    # --- 数据
    @staticmethod
    def _default_display(email: str) -> str:
        """显示名称的默认值：跟邮箱地址一模一样。"""
        return (email or "").strip()

    def _fill_provider(self):
        email = self.email.text().strip()
        # 显示名称默认跟邮箱地址一致；用户自己改过的名字不动（老账户改地址时也跟着走）
        current = self.display.text().strip()
        auto = getattr(self, "_auto_display", "")
        if email and (not current or (auto and current in (auto, email))):
            self.display.setText(email)
            self._auto_display = email
        if not email or self._manual:
            return
        preset = guess_provider(email)
        self.imap_host.setText(preset.get("imap_host", ""))
        self.imap_port.setValue(int(preset.get("imap_port") or 993))
        self.smtp_host.setText(preset.get("smtp_host", ""))
        self.smtp_port.setValue(int(preset.get("smtp_port") or 465))
        starttls = int(preset.get("starttls") or 0)
        self.smtp_mode.setCurrentIndex(1 if starttls else 0)
        hint = preset.get("hint") or ""
        self.provider_hint.setText(hint)
        self.provider_hint.setVisible(bool(hint))   # 空着就藏起来，别在表单里留一大块空洞
        self._apply_gmail_mode(email)

    @staticmethod
    def _is_gmail(email: str) -> bool:
        dom = (email or "").strip().lower().rsplit("@", 1)[-1]
        return dom in ("gmail.com", "googlemail.com")

    def _apply_gmail_mode(self, email: str):
        """Gmail 统一走「应用专用密码」：授权行默认收起，换成获取说明。

        已经用 Google 授权的账户也保留「改用应用专用密码」的路：填 16 位密码保存，
        授权就换成密码（否则老账户永远只能用授权，改不回来）。
        """
        gmail = self._is_gmail(email)
        authorized = bool((self._oauth or {}).get("provider"))
        self.app_pw_widget.setVisible(gmail)
        if self.app_pw_label is not None:
            self.app_pw_label.setVisible(gmail)
        self.app_pw_btn.setVisible(gmail)
        self.app_pw_hint.setVisible(gmail)
        self.show_oauth_btn.setVisible(gmail and not authorized)
        if gmail and authorized:
            self.app_pw_hint.setText(
                "现在用 Google 授权收发。想改成应用专用密码：点左边按钮拿 16 位密码，填进上面的密码框再保存，"
                "授权就会被替换掉（不收信了也不会再过期）。")
            self.password.setEnabled(True)
            self.password.setPlaceholderText("想换成应用专用密码就填 16 位（留空＝继续用授权）")
            self._set_oauth_row_visible(True)
        if gmail and not authorized:
            self.app_pw_hint.setText(
                "密码框填的是「应用专用密码」，不是登录密码；点左边按钮看获取步骤（16 位，粘贴时带空格也行）。")
            self.password.setPlaceholderText("16 位应用专用密码（粘贴即可）")
            self.provider_hint.setVisible(False)   # 上面这句已经说清了，别叠两行一样的提示
            self._set_oauth_row_visible(False)
        if not gmail:
            self.app_pw_hint.clear()

    def _set_oauth_row_visible(self, visible: bool):
        self.oauth_row_widget.setVisible(visible)
        self.oauth_state.setVisible(visible)   # 行都收起来了，别再单独留一行说明
        if self.oauth_row_label is not None:
            self.oauth_row_label.setVisible(visible)

    def _toggle_oauth_row(self):
        show = not self.oauth_row_widget.isVisible()
        self._set_oauth_row_visible(show)
        if show:
            self.oauth_state.setText(
                "只有被加进 Google 项目「测试用户」的账号能授权；不在名单里会看到 403 access_denied，那种情况用应用专用密码。")
            self.oauth_state.setVisible(True)

    def _load(self, acc: dict):
        self.email.setText(acc.get("email", ""))
        email = (acc.get("email") or "").strip()
        saved = (acc.get("display_name") or "").strip()
        # 没单独填过显示名称的账户，编辑时默认跟邮箱地址一致
        if not saved:
            saved = email
        self.display.setText(saved)
        self._auto_display = email if saved == email else ""
        self.password.setPlaceholderText("已保存（留空则不修改）")
        self.imap_host.setText(acc.get("imap_host", ""))
        self.imap_port.setValue(int(acc.get("imap_port") or 993))
        self.smtp_host.setText(acc.get("smtp_host", ""))
        self.smtp_port.setValue(int(acc.get("smtp_port") or 465))
        self.smtp_mode.setCurrentIndex(1 if int(acc.get("starttls") or 0) else 0)
        self.sync_days_value = int(acc.get("sync_days") or 0)
        self.set_sync_span(self.sync_days_value)
        self.signature.set_value(acc.get("signature") or "")
        self.email.setReadOnly(False)
        prov = (acc.get("oauth") or "").strip()
        if prov:
            label = oauth.PROVIDERS.get(prov, {}).get("label", prov)
            self._oauth = {"provider": prov, "secret": acc.get("oauth_secret") or ""}
            self.password.setEnabled(False)
            self.password.setPlaceholderText(f"已通过 {label} 授权，不需要密码")
            self.oauth_btn.setText(f"重新授权（{label}）")
            info = oauth.load_token(acc.get("oauth_secret") or "")
            who = (info or {}).get("email") or acc.get("email") or ""
            self.oauth_state.setText(f"✅ 已授权：{who}")
            self.oauth_tab_state.setText(f"✅ 已用 {label} 授权（{who}）：收发走 token，不用存密码")
        self._apply_gmail_mode(email)

    # --- 收信范围
    def set_sync_span(self, days: int):
        """把库里的天数映射到下拉里的选项；老账户存的是别的天数就临时加一项。"""
        days = int(days or 0)
        idx = self.sync_span.findData(days)
        if idx < 0:
            self.sync_span.addItem(f"最近 {days} 天", days)
            idx = self.sync_span.findData(days)
        self.sync_span.setCurrentIndex(max(0, idx))

    # --- 授权登录
    def _refresh_oauth_label(self):
        email = self.email.text().strip()
        prov = oauth.provider_for_email(email)
        if prov:
            label = oauth.PROVIDERS[prov]["label"]
            if not (self._oauth or {}).get("provider"):
                self.oauth_btn.setText(f"用 {label} 登录")
                self.oauth_tab_state.setText(
                    f"这个地址属于 {label}：点下面的按钮弹浏览器授权一次，比存密码稳。")
            self.oauth_btn.setEnabled(True)
        else:
            if not (self._oauth or {}).get("provider"):
                self.oauth_btn.setText("授权登录")
                self.oauth_btn.setEnabled(bool(email))
                self.oauth_tab_state.setText(
                    "未授权：可以直接用密码收发；Gmail / Outlook 这类地址才支持浏览器授权。")
        self._apply_gmail_mode(email)

    def on_edit_client_id(self):
        """改客户端 ID：直接跳到「授权登录」页，不再另开一个窗口。"""
        prov = oauth.provider_for_email(self.email.text().strip())
        self.tabs.setCurrentWidget(self.oauth_page)
        if prov in self.oauth_panel.fields:
            cid = self.oauth_panel.fields[prov][0]
            cid.setFocus()
            cid.selectAll()
        self.oauth_state.setText("已切到「授权登录」页：改完点这一页下面的保存即可")

    def on_edit_proxy(self):
        """代理：跳到「授权登录」页最上面那一格，填完自动测试、通了亮绿标。"""
        self.tabs.setCurrentWidget(self.oauth_page)
        host = self.oauth_panel.proxy_host
        if not host.text().strip():
            sys_url = netproxy.system_proxy()
            if sys_url:
                host.setText(netproxy.proxy_host_of(sys_url))
                self.oauth_panel.proxy_port.setValue(netproxy.proxy_port_of(sys_url) or 0)
                self.oauth_panel.on_proxy_test()
        host.setFocus()
        host.selectAll()
        self.oauth_tab_state.setText("在这里填代理地址和端口，填完自动测试；出现绿标就说明 Google 连得上，再点授权")

    def on_oauth_login(self):
        email = self.email.text().strip()
        prov = oauth.provider_for_email(email)
        if not prov:
            self.oauth_state.setText("⚠ 先在上面填一个 Gmail / Outlook / Hotmail / Live 地址，才能用授权登录")
            return
        self._oauth_start(prov)

    def _oauth_start(self, prov: str):
        """统一入口：凭据/代理缺什么就跳到「授权登录」页补什么，都齐了就一步开授权。"""
        label = oauth.PROVIDERS[prov]["label"]
        client_id, client_secret = oauth.client_of(prov)
        missing = []
        if not client_id:
            missing.append("客户端 ID")
        if prov == "google" and not client_secret:
            missing.append("客户端密钥")
        if missing:
            self._goto_oauth_page(f"⚠ {label} 还差{'、'.join(missing)}：填在下面「{label}」那一节，"
                                  f"填完直接点「直接授权登录」，不用再来回切页签（只需一次，全机共用）")
            self.oauth_panel.fields[prov][0 if not client_id else 1].setFocus()
            return
        problem = oauth.check_client_id(prov, client_id)
        if problem:
            self._goto_oauth_page("⚠ " + problem)
            self.oauth_panel.fields[prov][0].setFocus()
            return
        if not netproxy.effective(self.store):
            self.oauth_state.setText(
                "⚠ 还没设代理：Google 直连一般连不上。到「授权登录」页最上面填代理（或点「用系统代理」），"
                "测试出绿标后再点授权。")
            self._goto_oauth_page("⚠ 先在上面把代理填好并测通，再点「直接授权登录」")
            self.oauth_panel.proxy_host.setFocus()
            return
        if prov == "microsoft":
            # 微软这侧改走设备码：不用注册重定向 URI，应用里也不用配平台
            self._oauth_device(prov, client_id)
            return
        try:
            self._flow = oauth.LoginFlow(prov, client_id, client_secret)
            url = self._flow.start()
        except oauth.OAuthError as exc:
            self._flow = None
            self.oauth_state.setText("⚠ " + str(exc))
            return
        QDesktopServices.openUrl(QUrl(url))
        self.oauth_btn.setEnabled(False)
        self.oauth_state.setText(f"已在浏览器打开 {label} 授权页：登录并点「允许」后这里会自动继续…"
                                 f"（浏览器没弹出来就再点一次按钮）")
        self._task = workers.submit(workers.oauth_wait, self._flow)
        self._task.signals.done.connect(self._on_oauth_ok)
        self._task.signals.failed.connect(self._on_oauth_fail)

    def _goto_oauth_page(self, message: str):
        self.tabs.setCurrentWidget(self.oauth_page)
        self.status.setText(message)
        self.oauth_tab_state.setText(message)
        self._task = workers.submit(workers.oauth_wait, self._flow)
        self._task.signals.done.connect(self._on_oauth_ok)
        self._task.signals.failed.connect(self._on_oauth_fail)

    def _show_device(self, code: str, on: bool):
        """设备码那一行：有码时用大字显示，授权完就收起来。"""
        self.device_box.setText(code)
        self.device_box.setVisible(bool(on))
        if self._device_row_label is not None:
            self._device_row_label.setVisible(bool(on))

    def _oauth_device(self, prov: str, client_id: str):
        """设备码登录：给一串短码，用户在浏览器里粘贴、登录、点允许。"""
        label = oauth.PROVIDERS[prov]["label"]
        try:
            flow = oauth.DeviceFlow(prov, client_id)
            info = flow.start()
        except oauth.OAuthError as exc:
            self.oauth_state.setText("⚠ " + str(exc))
            return
        self._flow = flow
        self._show_device(info["user_code"], True)
        self.device_box.setFocus()
        self.device_box.selectAll()
        try:
            QApplication.clipboard().setText(info["user_code"])
        except Exception:
            pass
        QDesktopServices.openUrl(QUrl(info["verify_url"]))
        self.oauth_btn.setEnabled(False)
        self.oauth_state.setText("浏览器已打开授权页，把上面那格设备码填进去 → 登录 → 点「允许」，这里会自动继续…")
        self.provider_hint.setText(
            f"{label} 走设备码登录：不需要配回调地址，也不用在应用里加平台。"
            f"设备码是上面那 9 位大写字母数字（已复制到剪贴板），不是手机验证器里的 6 位数字。")
        self.provider_hint.setVisible(True)
        self._task = workers.submit(workers.oauth_wait, flow)
        self._task.signals.done.connect(self._on_oauth_ok)
        self._task.signals.failed.connect(self._on_oauth_fail)

    def _on_oauth_ok(self, info: dict):
        prov = self._flow.provider if self._flow else ""
        label = oauth.PROVIDERS.get(prov, {}).get("label", prov)
        self._show_device("", False)
        token_blob = oauth.store_token(prov, info)
        self._oauth = {"provider": prov, "secret": token_blob}
        who = (info.get("email") or "").strip()
        if who and "@" in who and not self.email.text().strip():
            self.email.setText(who)
            self._fill_provider()
        self.password.clear()
        self.password.setEnabled(False)
        self.password.setPlaceholderText(f"已通过 {label} 授权，不需要密码")
        self.oauth_btn.setEnabled(True)
        self.oauth_btn.setText(f"重新授权（{label}）")
        self.oauth_state.setText(f"✅ 授权成功：{who or self.email.text().strip()}，点「保存」即可收发")
        self.status.setText("正在用授权验证连接…")
        self.on_test()

    def _on_oauth_fail(self, message: str):
        self.oauth_btn.setEnabled(True)
        self._show_device("", False)
        prov = getattr(self._flow, "provider", "") or ""
        if prov == "google" and ("超时" in message or "access_denied" in message):
            # 浏览器里卡在 403：多半是账号没加进项目的「测试用户」
            message = (message + "　浏览器里若显示「403: access_denied／尚未完成 Google 验证流程」，"
                       "是这个 Google 账号不在项目「测试用户」里："
                       "控制台 → 受众（OAuth 同意屏幕）→ 测试用户 → 添加这个邮箱再试")
        self.oauth_state.setText("❌ " + message)

    def values(self) -> dict:
        email = self.email.text().strip()
        password = self.password.text()
        # Google 的 16 位应用专用密码常带空格，粘贴进来要自动去干净，否则登录必失败
        if self._is_gmail(email):
            password = re.sub(r"\s+", "", password)
        data = {
            "id": (self.account or {}).get("id"),
            "email": email,
            "display_name": self.display.text().strip(),
            "provider": guess_provider(email).get("label", "自定义"),
            "imap_host": self.imap_host.text().strip(),
            "imap_port": self.imap_port.value(),
            "smtp_host": self.smtp_host.text().strip(),
            "smtp_port": self.smtp_port.value(),
            "smtp_ssl": 0 if self.smtp_mode.currentIndex() == 1 else 1,
            "starttls": 1 if self.smtp_mode.currentIndex() == 1 else 0,
            "username": email,
            "color": self.color_value or DEFAULT_COLORS[0],
            "signature": self.signature.value(),
            "sync_days": int(self.sync_span.currentData() or 0),
        }
        if password:
            data["secret"] = secret.encrypt(password)
            data["oauth"] = ""
            data["oauth_secret"] = ""
        else:
            data["secret"] = (self.account or {}).get("secret", "")
            prov = (self._oauth or {}).get("provider") or (self.account or {}).get("oauth", "") or ""
            token_blob = (self._oauth or {}).get("secret") or (self.account or {}).get("oauth_secret", "") or ""
            data["oauth"] = prov
            data["oauth_secret"] = token_blob if prov else ""
        data["password"] = password or (secret.decrypt(data["secret"]) if data["secret"] else "")
        return data

    def _validate(self, data: dict) -> str | None:
        if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", data["email"]):
            return "邮箱地址格式不对"
        if not data.get("password") and not data.get("oauth"):
            return "请填写密码/授权码，或点「授权登录」走浏览器授权"
        if not data["imap_host"]:
            return "IMAP 服务器不能为空"
        if not data["smtp_host"]:
            return "SMTP 服务器不能为空"
        return None

    def on_test(self):
        data = self.values()
        err = self._validate(data)
        if err:
            self.status.setText(f"⚠ {err}")
            return
        self.status.setText("正在连接…")
        self.btn_test.setEnabled(False)
        self._task = workers.submit(workers.verify_account_dict, data)
        self._task.signals.done.connect(self._on_test_ok)
        self._task.signals.failed.connect(self._on_test_fail)

    def _on_test_ok(self, result: dict):
        self.btn_test.setEnabled(True)
        self.status.setText("✅ " + (result.get("text") or "连接成功"))

    def _on_test_fail(self, message: str):
        self.btn_test.setEnabled(True)
        if self._is_gmail(self.email.text().strip()) and any(
                k in message for k in ("登录被拒绝", "invalid credentials", "LOGIN", "认证", "密码")):
            message = (message + "　Gmail 不能用登录密码：要开两步验证 → 生成「应用专用密码」再填。"
                       "点上面「如何获取应用专用密码？」看步骤。")
        self.status.setText("❌ " + message)

    # --- 收信 / 其他 tab 里的几个入口，设置改完立刻生效（不用点保存）
    def on_rules(self):
        dlg = RulesDialog(self.store, self)
        dlg.applied.connect(self._reload_hint)
        dlg.exec()
        self._reload_hint()

    def on_labels(self):
        dlg = LabelsDialog(self.store, self)
        dlg.changed.connect(self._reload_hint)
        dlg.exec()

    def on_senders(self):
        SenderListDialog(self.store, self).exec()

    def _this_account_id(self) -> int:
        return int((self.account or {}).get("id") or 0)

    def on_autoreply(self):
        if self._this_account_id():
            AutoReplyDialog(self.store, self._this_account_id(), self).exec()

    def on_autoforward(self):
        if self._this_account_id():
            AutoForwardDialog(self.store, self._this_account_id(), self).exec()

    def on_shortcuts(self):
        win = self.window()
        ShortcutsDialog(win if hasattr(win, "_key_actions") else self, self).exec()

    def _reload_hint(self):
        self.status.setText("设置已更新（列表下次刷新时生效）")

    def on_save(self):
        data = self.values()
        err = self._validate(data)
        if err:
            self.status.setText(f"⚠ {err}")
            return
        if self._task is not None:
            pass
        data.pop("password", None)
        # 授权登录页里改的客户端 ID 也随这次保存一起落盘；填错就别继续，退回那一页让人改
        if not self.oauth_panel.save():
            self.tabs.setCurrentIndex(self.tabs.count() - 1)
            self.status.setText("⚠ 授权登录页里的客户端 ID 有问题，先改好再保存")
            return
        acc_id = self.store.save_account(data)
        self.accepted_id = acc_id
        # 写信 / 收信 / 其他 三个 tab 里不用按保存也生效的开关，这里顺手落库
        self.store.set_setting("reply_quote", "1" if self.reply_quote.isChecked() else "0")
        self.store.set_setting("send_toast", "1" if self.send_confirm.isChecked() else "0")
        self.store.set_setting("auto_load_images", "1" if self.auto_images.isChecked() else "0")
        self.store.set_setting("auto_load_attachments", "1" if self.auto_attach.isChecked() else "0")
        self.store.set_setting("notify_tray", "1" if self.notify.isChecked() else "0")
        self.store.set_setting("todo_remind_before", str(int(self.todo_before.currentData() or 0)))
        if self.embedded:
            self.status.setText(f"✅ 已保存：{data['email']}")
            self.saved.emit(int(acc_id))
        else:
            self.accept()


# ------------------------------------------------------------------ 多账户设置
class AccountsDialog(QDialog):
    """邮箱设置：左边一列账户，右边是这个账户的设置（多个账户一个窗口里改完）。"""

    changed = pyqtSignal()

    def __init__(self, store, current_id: int | None = None, parent=None):
        super().__init__(parent)
        self.store = store
        self.setWindowTitle(f"邮箱设置 · {APP_NAME}")
        # 右边是「账号/写信/收信/其他/授权登录」五个分页，窗口太窄时分页会被切掉、
        # 端口输入框也露出半截，所以给一个够放下全部分页的默认宽度和下限。
        self.setMinimumWidth(1040)
        self.resize(1130, 700)
        self._panels: list[AccountDialog] = []
        self._build()
        self.reload_list(current_id)

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(12)

        title_row = QHBoxLayout()
        title = QLabel("邮箱设置")
        title.setObjectName("h1")
        title_row.addWidget(title)
        title_row.addStretch(1)
        btn_close = QPushButton("完成")
        btn_close.clicked.connect(self.accept)
        title_row.addWidget(btn_close)
        root.addLayout(title_row)

        body = QHBoxLayout()
        body.setSpacing(14)

        left = QVBoxLayout()
        left.setSpacing(8)
        self.list = QListWidget()
        self.list.setFixedWidth(244)
        self.list.setIconSize(QSize(14, 14))
        self.list.currentRowChanged.connect(self._on_row)
        left.addWidget(self.list, 1)
        btn_add = QPushButton("＋ 添加邮箱")
        btn_add.setObjectName("primary")
        btn_add.clicked.connect(self._add_account)
        left.addWidget(btn_add)
        body.addLayout(left)

        self.stack = QStackedWidget()
        body.addWidget(self.stack, 1)
        root.addLayout(body, 1)

    # --- 列表 <-> 右侧面板
    @staticmethod
    def _label_of(acc) -> str:
        """列表里只放名字（有备注名用备注名，否则用邮箱地址），太长的中间省略，完整地址进 tooltip。"""
        acc = dict(acc)
        name = (acc.get("display_name") or "").strip()
        text = name or (acc.get("email") or "")
        return text if len(text) <= 24 else text[:22] + "…"

    def reload_list(self, select_id: int | None = None):
        self.list.clear()
        for i in reversed(range(self.stack.count())):
            w = self.stack.widget(i)
            self.stack.removeWidget(w)
            w.setParent(None)
            w.deleteLater()
        self._panels = []
        keep_row = -1
        for acc in self.store.accounts():
            acc = dict(acc)
            item = QListWidgetItem(dot_icon(acc["color"] or DEFAULT_COLORS[0]), self._label_of(acc))
            item.setData(Qt.ItemDataRole.UserRole, int(acc["id"]))
            tip = acc.get("email") or ""
            name = (acc.get("display_name") or "").strip()
            if name and name != tip:
                tip = f"{name}\n{tip}"
            item.setToolTip(tip)
            self.list.addItem(item)
            panel = AccountDialog(self.store, dict(acc), self, embedded=True)
            panel.saved.connect(self._on_saved)
            self.stack.addWidget(panel)
            self._panels.append(panel)
            if select_id and int(acc["id"]) == int(select_id):
                keep_row = self.list.count() - 1
        if self.list.count() == 0:
            empty = QLabel("还没有邮箱账户。\n点下面的「＋ 添加邮箱」加一个，"
                           "支持 Gmail / Outlook / Live / QQ / 163 / iCloud 和自定义 IMAP。")
            empty.setObjectName("sub")
            empty.setWordWrap(True)
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.stack.addWidget(empty)
            self.stack.setCurrentIndex(0)
            return
        self.list.setCurrentRow(keep_row if keep_row >= 0 else 0)

    def _on_row(self, row: int):
        if 0 <= row < self.stack.count():
            self.stack.setCurrentIndex(row)

    def _on_saved(self, acc_id: int):
        acc = self.store.account(int(acc_id))
        if acc is not None:
            for i in range(self.list.count()):
                if int(self.list.item(i).data(Qt.ItemDataRole.UserRole)) == int(acc_id):
                    self.list.item(i).setText(self._label_of(dict(acc)))
                    break
        self.changed.emit()

    def _add_account(self):
        dlg = AccountDialog(self.store, None, self)
        if dlg.exec():
            self.reload_list(getattr(dlg, "accepted_id", None))
            self.changed.emit()


# ------------------------------------------------------------------ 规则
class ConditionRow(QWidget):
    changed = pyqtSignal()
    removed = pyqtSignal(object)

    def __init__(self, cond: dict | None = None, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.field = QComboBox()
        for key, label in FIELDS.items():
            self.field.addItem(label, key)
        self.op = QComboBox()
        for key, label in OPS.items():
            self.op.addItem(label, key)
        self.value = QLineEdit()
        self.value.setPlaceholderText("要匹配的内容")
        self.attach_value = QComboBox()
        self.attach_value.addItems(["有附件", "无附件"])
        self.attach_value.hide()
        btn = QPushButton("✕")
        btn.setObjectName("ghost")
        btn.setFixedWidth(32)
        btn.clicked.connect(lambda: self.removed.emit(self))
        lay.addWidget(self.field, 2)
        lay.addWidget(self.op, 2)
        lay.addWidget(self.value, 3)
        lay.addWidget(self.attach_value, 3)
        lay.addWidget(btn)

        if cond:
            idx = self.field.findData(cond.get("field"))
            if idx >= 0:
                self.field.setCurrentIndex(idx)
            idx = self.op.findData(cond.get("op"))
            if idx >= 0:
                self.op.setCurrentIndex(idx)
            if cond.get("field") == "has_attachment":
                self.attach_value.setCurrentIndex(0 if str(cond.get("value")).lower() in ("1", "true", "yes", "是", "有") else 1)
            else:
                self.value.setText(str(cond.get("value") or ""))
        self.field.currentIndexChanged.connect(self._sync_mode)
        self.op.currentIndexChanged.connect(lambda *_: self.changed.emit())
        self.value.textChanged.connect(lambda *_: self.changed.emit())
        self.attach_value.currentIndexChanged.connect(lambda *_: self.changed.emit())
        self._sync_mode()

    def _sync_mode(self, *args):
        is_attach = self.field.currentData() == "has_attachment"
        is_num = self.field.currentData() == "size"
        self.value.setVisible(not is_attach)
        self.attach_value.setVisible(is_attach)
        self.op.setEnabled(not is_attach)
        if is_attach:
            self.op.setCurrentIndex(self.op.findData("equals"))
        self.value.setPlaceholderText("KB，例如 500" if is_num else "要匹配的内容")
        self.changed.emit()

    def value_dict(self) -> dict:
        field = self.field.currentData()
        if field == "has_attachment":
            return {"field": field, "op": "equals", "value": "1" if self.attach_value.currentIndex() == 0 else "0"}
        return {"field": field, "op": self.op.currentData(), "value": self.value.text().strip()}


class ActionRow(QWidget):
    changed = pyqtSignal()
    removed = pyqtSignal(object)

    def __init__(self, action: dict | None = None, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.kind = QComboBox()
        for key, label in ACTIONS.items():
            self.kind.addItem(label, key)
        self.value = QLineEdit()
        self.value.setPlaceholderText("文件夹名或标签名")
        btn = QPushButton("✕")
        btn.setObjectName("ghost")
        btn.setFixedWidth(32)
        btn.clicked.connect(lambda: self.removed.emit(self))
        lay.addWidget(self.kind, 2)
        lay.addWidget(self.value, 4)
        lay.addWidget(btn)
        if action:
            idx = self.kind.findData(action.get("type"))
            if idx >= 0:
                self.kind.setCurrentIndex(idx)
            self.value.setText(str(action.get("value") or ""))
        self.kind.currentIndexChanged.connect(self._sync)
        self.value.textChanged.connect(lambda *_: self.changed.emit())
        self._sync()

    def _sync(self, *args):
        need = self.kind.currentData() in ("label", "move")
        self.value.setVisible(need)
        self.changed.emit()

    def value_dict(self) -> dict:
        kind = self.kind.currentData()
        out = {"type": kind}
        if kind in ("label", "move"):
            out["value"] = self.value.text().strip()
        return out


class RuleEditDialog(QDialog):
    def __init__(self, store, rule: dict | None = None, parent=None):
        super().__init__(parent)
        self.store = store
        self.rule = rule
        self.setWindowTitle("过滤规则")
        self.setMinimumWidth(680)
        self.setMinimumHeight(560)
        self._build()
        if rule:
            self._load(rule)
        self._refresh_preview()

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(10)

        head = QHBoxLayout()
        self.name = QLineEdit()
        self.name.setPlaceholderText("规则名称，例如「老板的邮件加星」")
        self.enabled = QCheckBox("启用")
        self.enabled.setChecked(True)
        head.addWidget(QLabel("名称"))
        head.addWidget(self.name, 1)
        head.addWidget(self.enabled)
        root.addLayout(head)

        row = QHBoxLayout()
        self.account = QComboBox()
        self.account.addItem("全部账户", None)
        for acc in self.store.accounts():
            self.account.addItem(acc["email"], acc["id"])
        self.match_all = QComboBox()
        self.match_all.addItems(["满足全部条件", "满足任一条件"])
        self.priority = QSpinBox()
        self.priority.setRange(1, 999)
        self.priority.setValue(100)
        row.addWidget(QLabel("适用账户"))
        row.addWidget(self.account, 1)
        row.addWidget(self.match_all)
        row.addWidget(QLabel("优先级"))
        row.addWidget(self.priority)
        root.addLayout(row)

        root.addWidget(self._section("条件"))
        self.cond_box = QVBoxLayout()
        self.cond_box.setSpacing(6)
        cond_holder = QWidget()
        cond_holder.setLayout(self.cond_box)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(cond_holder)
        scroll.setMinimumHeight(120)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        root.addWidget(scroll, 2)
        add_cond = QPushButton("+ 添加条件")
        add_cond.setObjectName("ghost")
        add_cond.clicked.connect(lambda: self.add_condition())
        root.addWidget(add_cond, alignment=Qt.AlignmentFlag.AlignLeft)

        root.addWidget(self._section("动作"))
        self.act_box = QVBoxLayout()
        self.act_box.setSpacing(6)
        act_holder = QWidget()
        act_holder.setLayout(self.act_box)
        root.addWidget(act_holder)
        add_act = QPushButton("+ 添加动作")
        add_act.setObjectName("ghost")
        add_act.clicked.connect(lambda: self.add_action())
        root.addWidget(add_act, alignment=Qt.AlignmentFlag.AlignLeft)

        self.preview = QLabel("")
        self.preview.setObjectName("sub")
        self.preview.setWordWrap(True)
        root.addWidget(self.preview)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        save = QPushButton("保存规则")
        save.setObjectName("primary")
        save.clicked.connect(self.on_save)
        btns.addWidget(cancel)
        btns.addWidget(save)
        root.addLayout(btns)

        self.name.textChanged.connect(lambda *_: self._refresh_preview())
        self.match_all.currentIndexChanged.connect(lambda *_: self._refresh_preview())
        self.account.currentIndexChanged.connect(lambda *_: self._refresh_preview())

    @staticmethod
    def _section(text: str) -> QLabel:
        lb = QLabel(text)
        lb.setObjectName("section")
        return lb

    def _load(self, rule: dict):
        self.name.setText(rule.get("name") or "")
        self.enabled.setChecked(bool(rule.get("enabled", 1)))
        self.match_all.setCurrentIndex(0 if rule.get("match_all", 1) else 1)
        self.priority.setValue(int(rule.get("priority") or 100))
        if rule.get("account_id"):
            idx = self.account.findData(rule["account_id"])
            if idx >= 0:
                self.account.setCurrentIndex(idx)
        for cond in rule.get("conditions") or []:
            self.add_condition(cond)
        for act in rule.get("actions") or []:
            self.add_action(act)

    def add_condition(self, cond: dict | None = None):
        row = ConditionRow(cond)
        row.changed.connect(self._refresh_preview)
        row.removed.connect(lambda w: self._remove_row(w, self.cond_box))
        self._append_row(self.cond_box, row)
        self._refresh_preview()

    def add_action(self, action: dict | None = None):
        row = ActionRow(action)
        row.changed.connect(self._refresh_preview)
        row.removed.connect(lambda w: self._remove_row(w, self.act_box))
        self._append_row(self.act_box, row)
        self._refresh_preview()

    @staticmethod
    def _append_row(layout, widget):
        """行贴着顶部排，末尾留 stretch——不然一行条件会在高度很高的框里垂直居中，看着像错位。"""
        count = layout.count()
        if count and layout.itemAt(count - 1).spacerItem() is not None:
            layout.insertWidget(count - 1, widget)
        else:
            layout.addWidget(widget)
            layout.addStretch(1)

    def _remove_row(self, widget, layout):
        layout.removeWidget(widget)
        widget.setParent(None)
        widget.deleteLater()
        self._refresh_preview()

    def conditions(self) -> list[dict]:
        out = []
        for i in range(self.cond_box.count()):
            item = self.cond_box.itemAt(i).widget()
            if isinstance(item, ConditionRow):
                out.append(item.value_dict())
        return out

    def actions(self) -> list[dict]:
        out = []
        for i in range(self.act_box.count()):
            item = self.act_box.itemAt(i).widget()
            if isinstance(item, ActionRow):
                d = item.value_dict()
                if d.get("type") == "move" and not d.get("value"):
                    continue
                out.append(d)
        return out

    def current_rule(self) -> dict:
        return {
            "id": (self.rule or {}).get("id"),
            "name": self.name.text().strip() or "未命名规则",
            "enabled": 1 if self.enabled.isChecked() else 0,
            "priority": self.priority.value(),
            "match_all": 0 if self.match_all.currentIndex() == 1 else 1,
            "account_id": self.account.currentData(),
            "conditions": self.conditions(),
            "actions": self.actions(),
        }

    def _refresh_preview(self, *args):
        self.preview.setText("预览：" + describe_rule(self.current_rule()))

    def on_save(self):
        rule = self.current_rule()
        if not rule["conditions"]:
            QMessageBox.warning(self, "缺少条件", "至少添加一个条件。")
            return
        if not rule["actions"]:
            QMessageBox.warning(self, "缺少动作", "至少添加一个动作。")
            return
        self.store.save_rule(rule)
        self.accept()


class RulesDialog(QDialog):
    applied = pyqtSignal()

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store
        self.setWindowTitle("邮件过滤规则")
        self.setMinimumSize(720, 460)
        self._build()
        self.reload()

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(10)
        title = QLabel("邮件过滤规则")
        title.setObjectName("h1")
        root.addWidget(title)
        tip = QLabel("收取新邮件时自动执行；也可以点「立即应用到收件箱」跑一遍历史邮件。规则按优先级从上到下匹配。")
        tip.setObjectName("sub")
        tip.setWordWrap(True)
        root.addWidget(tip)

        self.list = QListWidget()
        self.list.itemDoubleClicked.connect(lambda *_: self.edit())
        root.addWidget(self.list, 1)

        row = QHBoxLayout()
        for text, slot in (("新建规则", self.add), ("编辑", self.edit), ("删除", self.remove),
                           ("上移", lambda: self.move(-1)), ("下移", lambda: self.move(1))):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        packs_btn = QPushButton("规则包…")
        packs_btn.setObjectName("ghost")
        packs_btn.clicked.connect(self.open_packs)
        row.addWidget(packs_btn)
        row.addStretch(1)
        apply_btn = QPushButton("立即应用到收件箱")
        apply_btn.clicked.connect(self.apply_existing)
        close = QPushButton("关闭")
        close.setObjectName("primary")
        close.clicked.connect(self.accept)
        row.addWidget(apply_btn)
        row.addWidget(close)
        root.addLayout(row)

    def reload(self):
        self.list.clear()
        rules = self.store.rules()
        fg = dialog_text_color(self.parent())
        if not rules:
            item = QListWidgetItem("（还没有规则，点「新建规则」开始）")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            item.setForeground(fg)
            self.list.addItem(item)
            return
        for i, rule in enumerate(rules, 1):
            state = "" if rule.get("enabled") else "  （已停用）"
            src = rule.get("source") or ""
            tag = f"  [{src.split(':', 1)[-1]}]" if src.startswith("pack:") else ""
            text = f"{i}. {rule.get('name')}{tag}{state}\n      {describe_rule(rule)}"
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, rule["id"])
            item.setForeground(fg)
            item.setFont(QFont("Microsoft YaHei UI", 10))
            self.list.addItem(item)

    def open_packs(self):
        dlg = RulePacksDialog(self.store, self)
        dlg.changed.connect(self.reload)
        dlg.exec()
        self.reload()

    def _current_rule(self) -> dict | None:
        item = self.list.currentItem()
        if item is None:
            return None
        rid = item.data(Qt.ItemDataRole.UserRole)
        for rule in self.store.rules():
            if rule["id"] == rid:
                return rule
        return None

    def add(self):
        dlg = RuleEditDialog(self.store, None, self)
        if dlg.exec():
            self.reload()

    def edit(self):
        rule = self._current_rule()
        if not rule:
            return
        if (rule.get("source") or "").startswith("pack:"):
            QMessageBox.information(self, "规则包里的规则",
                                    "这条来自规则包，改动会在下次更新时被覆盖。\n"
                                    "要调整请先「规则包…」里把整个包停用，再自己新建规则。")
            return
        dlg = RuleEditDialog(self.store, rule, self)
        if dlg.exec():
            self.reload()

    def remove(self):
        rule = self._current_rule()
        if not rule:
            return
        if (rule.get("source") or "").startswith("pack:"):
            QMessageBox.information(self, "规则包里的规则",
                                    "这条来自规则包，请在「规则包…」里停用整个包，或等下次更新。")
            return
        if QMessageBox.question(self, "删除规则", f"确定删除「{rule['name']}」？") == QMessageBox.StandardButton.Yes:
            self.store.delete_rule(rule["id"])
            self.reload()

    def move(self, delta: int):
        rule = self._current_rule()
        if not rule:
            return
        rules = self.store.rules()
        idx = next((i for i, r in enumerate(rules) if r["id"] == rule["id"]), None)
        if idx is None:
            return
        new_idx = max(0, min(len(rules) - 1, idx + delta))
        if new_idx == idx:
            return
        rules[idx], rules[new_idx] = rules[new_idx], rules[idx]
        for i, r in enumerate(rules):
            r["priority"] = (i + 1) * 10
            self.store.save_rule(r)
        self.reload()

    def apply_existing(self):
        from ..rules import match_rule

        rules = self.store.rules()
        if not rules:
            QMessageBox.information(self, "没有规则", "先建一条规则。")
            return
        rows = self.store.query_messages(view="inbox_all", limit=2000)
        hit = 0
        for row in rows:
            for rule in rules:
                if match_rule(rule, row):
                    hit += 1
                    for act in rule.get("actions") or []:
                        kind = act.get("type")
                        if kind == "mark_read":
                            self.store.set_flags(row["id"], seen=1)
                        elif kind == "mark_unread":
                            self.store.set_flags(row["id"], seen=0)
                        elif kind == "star":
                            self.store.set_flags(row["id"], flagged=1)
                        elif kind == "unstar":
                            self.store.set_flags(row["id"], flagged=0)
                        elif kind == "label" and act.get("value"):
                            labels = [x for x in (row.get("labels") or "").split(",") if x]
                            if act["value"] not in labels:
                                labels.append(act["value"])
                            self.store.set_flags(row["id"], labels=",".join(labels))
                    break
        self.store.refresh_counts()
        self.applied.emit()
        QMessageBox.information(self, "执行完成", f"已对 {hit} 封邮件命中规则并执行动作。")


# ------------------------------------------------------------------ 规则包
class RulePacksDialog(QDialog):
    """规则包：内容来自仓库 rules/*.json，可一键更新、可整体停用。"""

    changed = pyqtSignal()

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store
        self._task = None
        self.setWindowTitle("规则包")
        self.setMinimumSize(680, 420)
        self._build()
        self.reload()

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(10)
        title = QLabel("规则包")
        title.setObjectName("h1")
        root.addWidget(title)
        tip = QLabel("规则内容放在仓库的 rules 目录，程序按需下载后装进本地规则表；"
                     "装了就是普通规则，收新信时照常执行。停用某个包只会关掉它带来的那些规则。")
        tip.setObjectName("sub")
        tip.setWordWrap(True)
        root.addWidget(tip)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["规则包", "版本", "规则条数", "状态"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        head = self.table.horizontalHeader()
        head.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        head.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        head.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        head.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(1, 104)
        self.table.setColumnWidth(2, 84)
        self.table.setColumnWidth(3, 104)
        root.addWidget(self.table, 1)

        self.hint = QLabel("")
        self.hint.setObjectName("sub")
        self.hint.setWordWrap(True)
        root.addWidget(self.hint)

        row = QHBoxLayout()
        self.auto_box = QCheckBox("每 3 天自动检查一次更新")
        self.auto_box.stateChanged.connect(self._on_auto_changed)
        row.addWidget(self.auto_box)
        row.addStretch(1)
        self.toggle_btn = QPushButton("停用选中包")
        self.toggle_btn.clicked.connect(self.toggle_pack)
        self.update_btn = QPushButton("检查更新")
        self.update_btn.clicked.connect(self.check_updates)
        close = QPushButton("关闭")
        close.setObjectName("primary")
        close.clicked.connect(self.accept)
        row.addWidget(self.toggle_btn)
        row.addWidget(self.update_btn)
        row.addWidget(close)
        root.addLayout(row)

    # ---------------------------------------------------------- 展示
    def _packs(self) -> list[dict]:
        cache = rulepack.load_cache()
        packs = list((cache.get("index") or {}).get("packs") or [])
        if packs:
            return packs
        meta = rulepack.meta(self.store)
        return [{"id": pid, "name": pid, "version": info.get("version", ""), "desc": ""}
                for pid, info in meta.items()]

    def reload(self):
        self.auto_box.blockSignals(True)
        self.auto_box.setChecked(rulepack.auto_enabled(self.store))
        self.auto_box.blockSignals(False)

        packs = self._packs()
        meta = rulepack.meta(self.store)
        errs = rulepack.errors(self.store)
        self.table.setRowCount(len(packs))
        for i, item in enumerate(packs):
            pid = item["id"]
            state = rulepack.pack_state(self.store, pid)
            info = meta.get(pid) or {}
            err = errs.get(pid) or ""
            self.table.setItem(i, 0, QTableWidgetItem(f"{item.get('name')}（{pid}）"))
            self.table.setItem(i, 1, QTableWidgetItem(info.get("version") or item.get("version") or "—"))
            self.table.setItem(i, 2, QTableWidgetItem(str(state["count"]) if state["count"] else "未安装"))
            if not state["count"]:
                text = "未安装" + ("（拉取失败）" if err else "")
            elif state["enabled"] == state["count"]:
                text = "已启用"
            elif state["enabled"] == 0:
                text = "已停用"
            else:
                text = f"部分启用（{state['enabled']}/{state['count']}）"
            self.table.setItem(i, 3, QTableWidgetItem(text))
            if err:
                for col in range(4):
                    cell = self.table.item(i, col)
                    if cell is not None:
                        cell.setToolTip(f"{pid} 上次拉取失败：{err}")
        self.table.resizeRowsToContents()

        last = rulepack.last_check(self.store)
        bad = list(errs.items())
        if last:
            text = f"上次检查：{time.strftime('%Y-%m-%d %H:%M', time.localtime(last))}"
        elif packs:
            text = "还没检查过更新，点「检查更新」从仓库拉一次。"
        else:
            text = "还没有任何规则包。点「检查更新」从仓库（GitHub / Gitee）下载。"
        if bad:
            first_id, first_err = bad[0]
            text += f"\n{first_id} 上次失败：{first_err[:120]}（点「检查更新」重试）"
        self.hint.setText(text)

    def _selected_pid(self) -> str:
        row = self.table.currentRow()
        if row < 0 or row >= len(self._packs()):
            return ""
        return self._packs()[row]["id"]

    # ---------------------------------------------------------- 动作
    def _on_auto_changed(self, flag):
        self.store.set_setting(rulepack.AUTO_KEY, "1" if flag else "0")

    def toggle_pack(self):
        pid = self._selected_pid()
        if not pid:
            QMessageBox.information(self, "先选一个规则包", "在上面的表里点一行。")
            return
        rows = rulepack.installed(self.store, pid)
        if not rows:
            QMessageBox.information(self, "还没装", "这个包还没下载，先点「检查更新」。")
            return
        enable = 0 if any(r.get("enabled") for r in rows) else 1
        for rule in rows:
            rule["enabled"] = enable
            self.store.save_rule(rule)
        self.reload()
        self.changed.emit()
        self.hint.setText(("已启用" if enable else "已停用") + f"「{pid}」的 {len(rows)} 条规则。")

    def check_updates(self):
        if self._task is not None:
            return
        self.update_btn.setEnabled(False)
        self.toggle_btn.setEnabled(False)
        self.hint.setText("正在从仓库拉取规则包…")
        self._task = workers.submit(workers.rulepack_sync, self.store)
        self._task.signals.done.connect(self._on_synced)
        self._task.signals.failed.connect(self._on_sync_failed)

    def _on_synced(self, result: dict):
        self._task = None
        self.update_btn.setEnabled(True)
        self.toggle_btn.setEnabled(True)
        self.reload()
        self.changed.emit()
        if not result.get("ok"):
            QMessageBox.warning(self, "没拉到规则包",
                                f"{result.get('error') or '网络不可用'}\n\n"
                                "已装的规则不受影响，过会儿再试。")
            return
        total = sum(int(p.get("count") or 0) for p in result.get("packs") or [])
        bad = [p for p in result.get("packs") or [] if not p.get("ok")]
        msg = f"已更新 {len(result.get('packs') or [])} 个规则包，共 {total} 条规则。"
        if bad:
            msg += "\n失败：" + "、".join(p["id"] for p in bad)
        self.hint.setText(msg)

    def _on_sync_failed(self, text: str):
        self._task = None
        self.update_btn.setEnabled(True)
        self.toggle_btn.setEnabled(True)
        QMessageBox.warning(self, "更新失败", text)
        self.reload()


# ------------------------------------------------------------------ 写信
class ComposeDialog(QDialog):
    sent = pyqtSignal()

    def __init__(self, store, account_id: int | None = None, draft: dict | None = None, parent=None):
        super().__init__(parent)
        self.store = store
        self.draft = draft or {}
        self.attachments: list[tuple[str, bytes, str]] = []
        self._task = None
        self.setWindowTitle("写邮件 · " + APP_NAME)
        self.setMinimumSize(760, 620)
        self._build(account_id)
        self._apply_draft()

    def _build(self, account_id):
        from PyQt6.QtWidgets import QSplitter  # 局部引用避免顶部导入过重

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(8)

        head = QHBoxLayout()
        head.addWidget(QLabel("发件人"))
        self.from_combo = QComboBox()
        for acc in self.store.accounts():
            self.from_combo.addItem(f"{acc['display_name'] or acc['email']}  <{acc['email']}>", acc["id"])
        if account_id:
            idx = self.from_combo.findData(account_id)
            if idx >= 0:
                self.from_combo.setCurrentIndex(idx)
        head.addWidget(self.from_combo, 2)
        head.addWidget(QLabel("收件人"))
        self.to_edit = QLineEdit()
        self.to_edit.setPlaceholderText("多个地址用逗号分隔")
        head.addWidget(self.to_edit, 4)
        root.addLayout(head)

        row2 = QHBoxLayout()
        row2.addWidget(QLabel("抄送"))
        self.cc_edit = QLineEdit()
        row2.addWidget(self.cc_edit, 1)
        row2.addWidget(QLabel("主题"))
        self.subject_edit = QLineEdit()
        row2.addWidget(self.subject_edit, 2)
        root.addLayout(row2)

        fmt = QHBoxLayout()
        for label, slot in (("B", lambda: self._fmt("bold")), ("I", lambda: self._fmt("italic")),
                            ("U", lambda: self._fmt("underline"))):
            b = QPushButton(label)
            b.setObjectName("ghost")
            b.setFixedWidth(34)
            b.clicked.connect(slot)
            fmt.addWidget(b)
        self.attach_btn = QPushButton("添加附件")
        self.attach_btn.setObjectName("ghost")
        self.attach_btn.clicked.connect(self.add_files)
        fmt.addWidget(self.attach_btn)
        self.attach_list = QListWidget()
        self.attach_list.setFixedHeight(58)
        self.attach_list.hide()
        fmt.addWidget(self.attach_list, 1)
        root.addLayout(fmt)

        self.body = QTextEdit()
        self.body.setAcceptRichText(True)
        self.body.setPlaceholderText("正文…")
        root.addWidget(self.body, 1)

        self.status = QLabel("")
        self.status.setObjectName("sub")
        root.addWidget(self.status)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        self.send_btn = QPushButton("发送")
        self.send_btn.setObjectName("primary")
        self.send_btn.clicked.connect(self.on_send)
        self.undo_btn = QPushButton("撤销发送")
        self.undo_btn.setObjectName("ghost")
        self.undo_btn.clicked.connect(self.cancel_pending_send)
        self.undo_btn.hide()
        btns.addWidget(self.undo_btn)
        btns.addWidget(cancel)
        btns.addWidget(self.send_btn)
        root.addLayout(btns)

        # 撤销发送：按偏好设置延迟几秒再真正连服务器
        self._pending = None
        self._undo_left = 0
        self._undo_timer = QTimer(self)
        self._undo_timer.setInterval(1000)
        self._undo_timer.timeout.connect(self._tick_undo)
        _ = QSplitter  # 保留引用，避免 lint 报警

    def _fmt(self, kind: str):
        cursor = self.body.textCursor()
        fmt = cursor.charFormat()
        if kind == "bold":
            fmt.setFontWeight(QFont.Weight.Normal if fmt.fontWeight() > QFont.Weight.Normal else QFont.Weight.Bold)
        elif kind == "italic":
            fmt.setFontItalic(not fmt.fontItalic())
        elif kind == "underline":
            fmt.setFontUnderline(not fmt.fontUnderline())
        cursor.mergeCharFormat(fmt)
        self.body.mergeCurrentCharFormat(fmt)

    def add_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "选择附件")
        for path in paths:
            try:
                data = open(path, "rb").read()
            except OSError as exc:
                QMessageBox.warning(self, "读取失败", str(exc))
                continue
            name = os.path.basename(path)
            mime = "application/octet-stream"
            if name.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp")):
                mime = "image/" + name.rsplit(".", 1)[-1].lower().replace("jpg", "jpeg")
            elif name.lower().endswith(".pdf"):
                mime = "application/pdf"
            elif name.lower().endswith(".txt"):
                mime = "text/plain"
            self.attachments.append((name, data, mime))
            self.attach_list.addItem(f"{name}   {len(data) / 1024:.1f} KB")
            self.attach_list.show()

    def _apply_draft(self):
        d = self.draft
        if d.get("to"):
            self.to_edit.setText(d["to"] if isinstance(d["to"], str) else ", ".join(d["to"]))
        if d.get("cc"):
            self.cc_edit.setText(d["cc"] if isinstance(d["cc"], str) else ", ".join(d["cc"]))
        if d.get("subject"):
            self.subject_edit.setText(d["subject"])
        if d.get("body_html"):
            self.body.setHtml(d["body_html"])
        elif d.get("body_text"):
            self.body.setPlainText(d["body_text"])

    @staticmethod
    def _split(text: str) -> list[str]:
        return [x.strip() for x in re.split(r"[,;，；\s]+", text or "") if x.strip()]

    def on_send(self):
        to_list = self._split(self.to_edit.text())
        if not to_list:
            self.status.setText("⚠ 请填写收件人")
            return
        if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", to_list[0]):
            self.status.setText("⚠ 收件人地址格式不对")
            return
        account_id = self.from_combo.currentData()
        if not account_id:
            self.status.setText("⚠ 先添加一个邮箱账户")
            return
        body_html = self.body.toHtml()
        body_text = self.body.toPlainText()
        if not body_text.strip():
            self.status.setText("⚠ 正文是空的")
            return
        sig_raw = ""
        acc = self.store.account(account_id)
        if acc is not None and (acc["signature"] or "").strip():
            sig_raw = acc["signature"].strip()
        # 签名可能是可视化编辑器存的 HTML：纯文本那份把标签去掉，HTML 那份原样插
        if "<" in sig_raw and ">" in sig_raw:
            sig_text = re.sub(r"<[^>]+>", "", sig_raw).replace("&nbsp;", " ").strip()
            signature = "\n\n" + sig_text if sig_text else ""
        else:
            signature = "\n\n" + sig_raw if sig_raw else ""
        draft = {
            "to": to_list,
            "cc": self._split(self.cc_edit.text()),
            "subject": self.subject_edit.text().strip() or "（无主题）",
            "body_text": body_text + signature,
            "body_html": self._with_signature(body_html, sig_raw),
            "attachments": self.attachments,
            "in_reply_to": self.draft.get("in_reply_to", ""),
            "references": self.draft.get("references", ""),
        }
        self.send_btn.setEnabled(False)
        self._draft_ready = (account_id, draft)
        seconds = self._undo_seconds()
        if seconds > 0:
            self._pending = (account_id, draft)
            self._undo_left = seconds
            self.undo_btn.show()
            self.undo_btn.setEnabled(True)
            self.status.setText(f"⏳ {seconds} 秒后发送，这期间可以点「撤销发送」")
            self._undo_timer.start()
            return
        self.status.setText("正在发送…")
        self._start_send(account_id, draft)

    def _undo_seconds(self) -> int:
        try:
            return max(0, min(30, int(self.store.get_setting("undo_send_seconds", "5") or 0)))
        except (TypeError, ValueError):
            return 5

    def _tick_undo(self):
        self._undo_left -= 1
        if self._undo_left > 0:
            self.status.setText(f"⏳ {self._undo_left} 秒后发送，这期间可以点「撤销发送」")
            return
        self._undo_timer.stop()
        self.undo_btn.hide()
        if self._pending is None:
            return
        account_id, draft = self._pending
        self._pending = None
        self.status.setText("正在发送…")
        self._start_send(account_id, draft)

    def cancel_pending_send(self):
        """撤销：不发了，内容留在窗口里，可以改完再发。"""
        if self._pending is None:
            return
        self._undo_timer.stop()
        self._pending = None
        self.undo_btn.hide()
        self.send_btn.setEnabled(True)
        self.status.setText("已撤销发送，内容还在，改完可以再点「发送」")

    def _start_send(self, account_id, draft):
        self._task = workers.submit(workers.send_mail, self.store, account_id, draft)
        self._task.signals.done.connect(self._on_sent)
        self._task.signals.failed.connect(self._on_fail)

    def reject(self):  # noqa: N802
        if self._pending is not None:
            self.status.setText("还在等待发送，先点「撤销发送」或等它发出去")
            return
        super().reject()

    @staticmethod
    def _with_signature(html: str, signature: str) -> str:
        if not signature:
            return html
        if "<" in signature and ">" in signature:
            # 可视化编辑器存的富文本签名：直接用，别把标签转义掉
            return html + f"<div style='margin-top:18px'>{signature}</div>"
        esc = (signature.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
               .replace("\n", "<br>"))
        return html + f"<div style='color:#8a94a6;margin-top:18px'>{esc}</div>"

    def _on_sent(self, result: dict):
        self.sent.emit()
        QMessageBox.information(self, "已发送", f"邮件已发送给 {result.get('to','')}。")
        self.accept()

    def _on_fail(self, message: str):
        self.send_btn.setEnabled(True)
        self.status.setText("❌ " + message)


# ------------------------------------------------------------------ 偏好设置
class PreferencesDialog(QDialog):
    """系统设置：收信节奏、通知、撤销发送，以及 WebDAV 同步。"""

    applied = pyqtSignal()

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store
        self.setWindowTitle("系统设置 · " + APP_NAME)
        self.setMinimumWidth(560)
        self.resize(640, 720)
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(10)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea{background:transparent;border:none;}"
                             "QScrollArea > QWidget > QWidget{background:transparent;}")
        self._holder = QWidget()
        holder_layout = QVBoxLayout(self._holder)
        holder_layout.setContentsMargins(0, 0, 8, 0)
        holder_layout.setSpacing(10)

        form = QFormLayout()
        form.setSpacing(8)

        self.minutes = self._combo(
            [(0, "不自动收"), (1, "1 分钟"), (3, "3 分钟"), (5, "5 分钟"), (10, "10 分钟"),
             (15, "15 分钟"), (30, "30 分钟"), (60, "1 小时"), (120, "2 小时")],
            self._int("auto_sync_min", 5))
        form.addRow("自动收信间隔", self.minutes)

        self.undo = self._combo(
            [(0, "不延迟，点了就发"), (3, "3 秒"), (5, "5 秒"), (10, "10 秒"),
             (15, "15 秒"), (30, "30 秒")],
            self._int("undo_send_seconds", 5))
        form.addRow("撤销发送窗口", self.undo)

        self.notify = QCheckBox("收到新邮件时弹托盘气泡")
        self.notify.setChecked(self.store.get_setting("notify_tray", "1") == "1")
        form.addRow("通知", self.notify)

        self.paused = QCheckBox("暂停自动收信（手动收取不受影响）")
        self.paused.setChecked(self.store.get_setting("sync_paused", "0") == "1")
        form.addRow("暂停", self.paused)

        self.sync_start = QCheckBox("启动后立即收取一次")
        self.sync_start.setChecked(self.store.get_setting("sync_on_start", "0") == "1")
        form.addRow("启动", self.sync_start)

        # 默认邮箱客户端：只有用户自己勾了才去接管 mailto:，默认一律不碰
        self.default_mail = QCheckBox("设为默认邮箱客户端（网页 / 其它程序里的邮件链接用本程序打开）")
        self.default_mail.setChecked(mailto_mod.enabled())
        self.default_mail.setToolTip(
            "勾上：登记 mailto: 协议，并在 Windows「设置 → 默认应用」里出现本程序。\n"
            "不勾：不动注册表，系统原来的邮件客户端照旧。")
        self.default_mail_row = QWidget()
        row = QHBoxLayout(self.default_mail_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        row.addWidget(self.default_mail)
        self.default_mail_btn = QPushButton("打开 Windows 默认应用设置")
        self.default_mail_btn.setToolTip(
            "Windows 不允许程序偷偷改「邮件」的默认应用，别的客户端占着时只能在这里手动选一次。")
        self.default_mail_btn.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl("ms-settings:defaultapps")))
        row.addWidget(self.default_mail_btn)
        row.addStretch(1)
        form.addRow("默认邮件", self.default_mail_row)

        self.remember_window = QCheckBox("记住手动调整窗口状态（大小 / 位置 / 最大化）")
        self.remember_window.setChecked(self.store.get_setting("remember_window", "1") == "1")
        self.remember_window.setToolTip(
            "勾上：关窗口时把当前大小、位置、是否最大化记下来，下次启动照原样开。\n"
            "不勾：每次启动都用默认的 1320×820 居中。")
        form.addRow("窗口记忆", self.remember_window)

        # 配色方案（网易那位「自定义皮肤」卖的就是这个，本地零成本）
        self.variant = QComboBox()
        for key, label, _color in theme.VARIANTS:
            self.variant.addItem(label, key)
        current_variant = theme.normalize_variant(
            self.store.get_setting("theme_variant", theme.DEFAULT_VARIANT))
        index = self.variant.findData(current_variant)
        self.variant.setCurrentIndex(max(0, index))
        form.addRow("配色方案", self.variant)

        # 链接安全检查：本地规则免费；填了 key 才联网查恶意站（VirusTotal）/ 是否被墙（BOCE）
        self.urlsafe_local = QCheckBox("启用本地规则（不联网）")
        self.urlsafe_local.setChecked(self.store.get_setting("urlsafe_enabled", "1") == "1")
        self.urlsafe_cloud = QCheckBox("再查云端威胁情报（恶意 / 钓鱼网站）")
        self.urlsafe_cloud.setChecked(self.store.get_setting("urlsafe_cloud", "0") == "1")
        self.urlsafe_cloud.setToolTip(
            "填了 VirusTotal 的 key：按域名查 70+ 家引擎有没有判它恶意/钓鱼（免费 key 每分钟 4 次）。\n"
            "填了 BOCE 的 key：再看它有没有被运营商/防火墙拦掉、在不在工信部备案黑名单。\n"
            "两个都填就一起查；不勾这一项就只跑本地规则，一个字都不往外发。")
        form.addRow("链接安全检查", self.urlsafe_local)
        form.addRow("", self.urlsafe_cloud)
        self.vt_key = QLineEdit(self.store.get_setting("vt_key", ""))
        self.vt_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.vt_key.setPlaceholderText("可选：virustotal.com 免费申请（判恶意/钓鱼）")
        self.vt_key.setToolTip("VirusTotal 的 API Key（virustotal.com → 头像 → API key，免费注册即得）。\n"
                               "填了才会把邮件里的域名送去查「多少个引擎判它恶意」，这是真正的恶意网站拦截。")
        form.addRow("VirusTotal key", self.vt_key)
        self.boce_key = QLineEdit(self.store.get_setting("boce_key", ""))
        self.boce_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.boce_key.setPlaceholderText("可选：boce.com 的 key（只看被墙/备案）")
        self.boce_key.setToolTip("BOCE（拨测）的 API Key。勾了上面那项才会把域名送去查"
                                 "「是否被墙 / 是否在备案黑名单」，按次扣波点；它没有钓鱼/木马查杀能力。")
        form.addRow("BOCE key", self.boce_key)

        # 云附件
        self.cloud_note = QCheckBox("上传后把链接自动写进邮件备注")
        self.cloud_note.setChecked(self.store.get_setting("cloud_note_auto", "1") == "1")
        form.addRow("云附件", self.cloud_note)

        # 通知细分
        self.notify_inbox = QCheckBox("只通知「常用收件箱」里的新邮件")
        self.notify_inbox.setChecked(self.store.get_setting("notify_only_inbox", "1") == "1")
        form.addRow("通知范围", self.notify_inbox)
        self.notify_sound = QCheckBox("新邮件提示音")
        self.notify_sound.setChecked(self.store.get_setting("notify_sound", "1") == "1")
        form.addRow("", self.notify_sound)
        self.dnd = QCheckBox("勿扰模式（临时全静：不弹新邮件提示、也不响）")
        self.dnd.setChecked(self.store.get_setting("dnd", "0") == "1")
        self.dnd.setToolTip("托盘右键菜单里也能直接开关")
        form.addRow("勿扰", self.dnd)
        self.quiet_from = QLineEdit(self.store.get_setting("notify_quiet_from", ""))
        self.quiet_from.setPlaceholderText("如 22:00，留空不启用")
        self.quiet_to = QLineEdit(self.store.get_setting("notify_quiet_to", ""))
        self.quiet_to.setPlaceholderText("如 07:00")
        quiet_row = QHBoxLayout()
        quiet_row.setSpacing(8)
        quiet_row.addWidget(self.quiet_from, 1)
        quiet_row.addWidget(QLabel("到"))
        quiet_row.addWidget(self.quiet_to, 1)
        form.addRow("勿扰时段", self._wrap(quiet_row))

        # 网络代理（只作用于 HTTP 类请求：WebDAV、翻译、链接检测、OAuth）
        self.proxy = QLineEdit(self.store.get_setting("proxy_url", ""))
        self.proxy.setPlaceholderText("http://127.0.0.1:7890，留空直连")
        self.proxy.setToolTip("只影响 HTTP(S) 请求（WebDAV、翻译、链接安全检测、OAuth）。"
                              "收信/发信走系统网络，要用代理得在系统或路由器上设。")
        form.addRow("网络代理", self.proxy)

        # 应用安全锁
        lock_row = QHBoxLayout()
        lock_row.setSpacing(8)
        self.lock_btn = QPushButton("设置启动 PIN…")
        self.lock_btn.setMinimumHeight(32)
        self.lock_btn.clicked.connect(self.on_lock_pin)
        lock_row.addWidget(self.lock_btn)
        self.lock_state = QLabel("")
        self.lock_state.setObjectName("sub")
        lock_row.addWidget(self.lock_state, 1)
        self._refresh_lock_state()
        form.addRow("应用安全锁", self._wrap(lock_row))

        holder_layout.addLayout(form)
        tip = QLabel("提示：撤销发送只在本机生效——延迟期间邮件还没连服务器，点「撤销」等于没发。")
        tip.setObjectName("sub")
        tip.setWordWrap(True)
        holder_layout.addWidget(tip)

        oauth_row = QHBoxLayout()
        webdav_btn = QPushButton("WebDAV 同步…")
        webdav_btn.setMinimumHeight(32)
        webdav_btn.setToolTip("把账号、邮件、设置备份到你自己的 WebDAV 服务器，或从上面恢复")
        webdav_btn.clicked.connect(self.on_webdav)
        oauth_row.addWidget(webdav_btn)
        oauth_tip = QLabel("同步到你自己的网盘 / NAS（WebDAV），不上任何第三方服务器")
        oauth_tip.setObjectName("sub")
        oauth_tip.setWordWrap(True)
        oauth_row.addWidget(oauth_tip, 1)
        holder_layout.addLayout(oauth_row)
        holder_layout.addStretch(1)

        scroll.setWidget(self._holder)
        root.addWidget(scroll, 1)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        ok = QPushButton("保存")
        ok.setObjectName("primary")
        ok.clicked.connect(self.on_save)
        btns.addWidget(cancel)
        btns.addWidget(ok)
        root.addLayout(btns)
        # 窗口按内容高度撑开，别一打开就顶着一根滚动条（屏幕真装不下才滚）
        QTimer.singleShot(0, self._fit_height)

    def _fit_height(self):
        holder_h = self._holder.sizeHint().height()
        need = holder_h + 170          # 上下边距 + 底部提示 + 按钮行
        screen = self.screen()
        avail = (screen.availableGeometry().height() - 60) if screen else need
        target = int(min(max(need, 640), avail))
        self.setMinimumHeight(min(target, avail))
        self.resize(self.width(), target)

    @staticmethod
    def _wrap(layout) -> QWidget:
        box = QWidget()
        box.setLayout(layout)
        layout.setContentsMargins(0, 0, 0, 0)
        return box

    # --- 应用安全锁
    def _refresh_lock_state(self):
        on = lock.enabled(self.store)
        self.lock_state.setText("已开启：启动时要输 PIN" if on else "未开启")
        self.lock_btn.setText("修改 / 关闭 PIN…" if on else "设置启动 PIN…")

    def on_lock_pin(self):
        if lock.enabled(self.store):
            pin, ok = QInputDialog.getText(self, "关闭 / 修改启动 PIN",
                                           "先输当前 PIN（留空＝直接关闭）：",
                                           QLineEdit.EchoMode.Password)
            if not ok:
                return
            if not pin:
                lock.clear(self.store)
                self._refresh_lock_state()
                QMessageBox.information(self, "已关闭", "启动 PIN 已关闭，下次直接进主界面。")
                return
            if not lock.verify(self.store, pin):
                QMessageBox.warning(self, "PIN 不对", "当前 PIN 不正确，没做任何改动。")
                return
        pin, ok = QInputDialog.getText(self, "设置启动 PIN", "新的 PIN（至少 4 位）：",
                                       QLineEdit.EchoMode.Password)
        if not ok or not pin:
            return
        again, ok2 = QInputDialog.getText(self, "确认 PIN", "再输一遍：",
                                          QLineEdit.EchoMode.Password)
        if not ok2:
            return
        if pin != again:
            QMessageBox.warning(self, "两次不一致", "两次输入不一样，没保存。")
            return
        try:
            lock.set_pin(self.store, pin)
        except ValueError as exc:
            QMessageBox.warning(self, "PIN 太短", str(exc))
            return
        self._refresh_lock_state()
        QMessageBox.information(self, "已开启",
                                "下次启动要先输这个 PIN。忘了就在设置里用当前 PIN 关掉。")

    def _int(self, key: str, default: int) -> int:
        try:
            return int(self.store.get_setting(key, str(default)) or default)
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _combo(options, current: int) -> QComboBox:
        box = QComboBox()
        for value, label in options:
            box.addItem(label, value)
        index = box.findData(current)
        if index < 0:
            index = min(range(box.count()), key=lambda i: abs(box.itemData(i) - current))
        box.setCurrentIndex(index)
        return box

    def on_oauth_clients(self):
        OAuthClientsDialog(self).exec()

    def on_webdav(self):
        dlg = WebDavDialog(self.store, self)
        dlg.restored.connect(self.applied)
        dlg.exec()

    def on_save(self):
        self.store.set_setting("auto_sync_min", str(self.minutes.currentData()))
        self.store.set_setting("undo_send_seconds", str(self.undo.currentData()))
        self.store.set_setting("notify_tray", "1" if self.notify.isChecked() else "0")
        self.store.set_setting("sync_paused", "1" if self.paused.isChecked() else "0")
        self.store.set_setting("sync_on_start", "1" if self.sync_start.isChecked() else "0")
        self.store.set_setting("remember_window", "1" if self.remember_window.isChecked() else "0")
        self.store.set_setting("theme_variant", str(self.variant.currentData() or theme.DEFAULT_VARIANT))
        self.store.set_setting("vt_key", (self.vt_key.text() or "").strip())
        self.store.set_setting("boce_key", (self.boce_key.text() or "").strip())
        self.store.set_setting("urlsafe_enabled", "1" if self.urlsafe_local.isChecked() else "0")
        self.store.set_setting("urlsafe_cloud", "1" if self.urlsafe_cloud.isChecked() else "0")
        self.store.set_setting("cloud_note_auto", "1" if self.cloud_note.isChecked() else "0")
        self.store.set_setting("notify_only_inbox", "1" if self.notify_inbox.isChecked() else "0")
        self.store.set_setting("notify_sound", "1" if self.notify_sound.isChecked() else "0")
        self.store.set_setting("dnd", "1" if self.dnd.isChecked() else "0")
        self.store.set_setting("notify_quiet_from", (self.quiet_from.text() or "").strip())
        self.store.set_setting("notify_quiet_to", (self.quiet_to.text() or "").strip())
        self.store.set_setting("proxy_url", (self.proxy.text() or "").strip())
        netproxy.install(self.store)
        # 默认邮件客户端：注册表只在状态真的变了时才动，避免每次保存都写一遍
        want = bool(self.default_mail.isChecked())
        if want != mailto_mod.enabled():
            ok, message = mailto_mod.apply(want)
            self.store.set_setting("default_mail_ok", "1" if ok else "0")
            self.store.set_setting("default_mail_msg", message)
            if not ok:
                QMessageBox.warning(self, "默认邮箱客户端", message)
            elif want and mailto_mod.needs_confirm():
                # Windows 里邮件默认还指向别的客户端，得让用户自己点一下
                QMessageBox.information(self, "默认邮箱客户端", message)
        self.applied.emit()
        self.accept()


# ------------------------------------------------------------------ 快捷键
SHORTCUT_ROWS = [
    ("Ctrl+N", "写邮件"),
    ("Ctrl+R / Ctrl+Shift+R", "回复 / 回复全部"),
    ("Ctrl+Shift+F", "转发"),
    ("Ctrl+Enter", "快速回复选中邮件（光标在快速回复框）"),
    ("S", "星标切换"),
    ("Ctrl+U", "标为未读"),
    ("E", "归档"),
    ("Del", "删除（先移「已删除」）"),
    ("J / K", "下一封 / 上一封"),
    ("F5", "立即收取"),
    ("Ctrl+,", "偏好设置"),
    ("Ctrl+Shift+A", "附件中心"),
    ("F1", "本快捷键说明"),
]

SEARCH_ROWS = [
    ("from:张工", "发件人姓名或地址包含"),
    ("to:me@x.com", "收件人 / 抄送包含"),
    ("subject:\"环网 割接\"", "主题包含（带引号可含空格）"),
    ("has:attachment", "只看带附件"),
    ("is:unread / is:read", "只看未读 / 已读"),
    ("is:starred", "只看星标"),
    ("is:snoozed", "只看稍后处理中的"),
    ("label:财务", "按标签过滤"),
]


# ------------------------------------------------------------------ 标签管理
class LabelsDialog(QDialog):
    """邮箱设置 → 收信 → 标签：改名、删掉不要的标签。"""

    changed = pyqtSignal()

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store
        self.setWindowTitle("标签管理 · " + APP_NAME)
        self.resize(460, 480)
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(8)

        tip = QLabel("标签打在邮件上（右键邮件 → 添加标签）。这里改名字或删掉整个标签，都会作用到所有邮件。")
        tip.setObjectName("sub")
        tip.setWordWrap(True)
        root.addWidget(tip)

        self.list = QListWidget()
        root.addWidget(self.list, 1)

        row = QHBoxLayout()
        btn_rename = QPushButton("重命名…")
        btn_rename.clicked.connect(self.on_rename)
        btn_delete = QPushButton("删除标签")
        btn_delete.clicked.connect(self.on_delete)
        row.addWidget(btn_rename)
        row.addWidget(btn_delete)
        row.addStretch(1)
        btn_close = QPushButton("完成")
        btn_close.setObjectName("primary")
        btn_close.clicked.connect(self.accept)
        row.addWidget(btn_close)
        root.addLayout(row)
        self.reload()

    def reload(self):
        self.list.clear()
        labels = self.store.label_list()
        for name in labels:
            self.list.addItem(name)
        if not labels:
            item = QListWidgetItem("还没有标签。右键任意邮件 →「新建标签…」就能建一个。")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            item.setForeground(dialog_text_color(self.parent()))
            self.list.addItem(item)

    def _current(self) -> str:
        item = self.list.currentItem()
        if item is None or not (item.flags() & Qt.ItemFlag.ItemIsEnabled):
            return ""
        return item.text()

    def on_rename(self):
        old = self._current()
        if not old:
            return
        new, ok = QInputDialog.getText(self, "重命名标签", "新名字：", text=old)
        new = (new or "").strip()
        if not ok or not new or new == old:
            return
        n = self.store.rename_label(old, new)
        self.reload()
        self.changed.emit()
        QMessageBox.information(self, "已重命名", f"「{old}」→「{new}」，改了 {n} 封邮件。")

    def on_delete(self):
        name = self._current()
        if not name:
            return
        if QMessageBox.question(self, "删除标签", f"把所有邮件上的标签「{name}」都摘掉？",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        n = self.store.delete_label(name)
        self.reload()
        self.changed.emit()
        QMessageBox.information(self, "已删除", f"从 {n} 封邮件上摘掉了「{name}」。")


# ------------------------------------------------------------------ 黑白名单
class SenderListDialog(QDialog):
    """邮箱设置 → 收信 → 黑白名单。黑名单的邮件收下来直接进垃圾箱（不删），白名单永远不拦。"""

    changed = pyqtSignal()

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store
        self.setWindowTitle("黑白名单 · " + APP_NAME)
        self.resize(520, 560)
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(8)

        tip = QLabel("填完整地址（a@b.com）或域名（@b.com / b.com），一行一个，逗号也行。\n"
                     "黑名单：新收到的邮件直接放进「垃圾邮件」，不删；同时命中白名单的不拦。")
        tip.setObjectName("sub")
        tip.setWordWrap(True)
        root.addWidget(tip)

        self.black = QPlainTextEdit()
        self.black.setPlaceholderText("黑名单：spam@example.com\n@ad-domain.com")
        self.white = QPlainTextEdit()
        self.white.setPlaceholderText("白名单：boss@company.com\n@company.com")

        grid = QGridLayout()
        grid.addWidget(QLabel("黑名单"), 0, 0)
        grid.addWidget(QLabel("白名单"), 0, 1)
        grid.addWidget(self.black, 1, 0)
        grid.addWidget(self.white, 1, 1)
        root.addLayout(grid, 1)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        ok = QPushButton("保存")
        ok.setObjectName("primary")
        ok.clicked.connect(self.on_save)
        btns.addWidget(cancel)
        btns.addWidget(ok)
        root.addLayout(btns)

        self.black.setPlainText("\n".join(self._list("black_senders")))
        self.white.setPlainText("\n".join(self._list("white_senders")))

    def _list(self, key: str) -> list[str]:
        return [x.strip() for x in (self.store.get_setting(key, "") or "").split(",") if x.strip()]

    @staticmethod
    def _clean(text: str) -> str:
        items: list[str] = []
        for line in (text or "").replace("，", ",").splitlines():
            for part in line.split(","):
                part = part.strip().lower()
                if part and part not in items:
                    items.append(part)
        return ",".join(items)

    def on_save(self):
        self.store.set_setting("black_senders", self._clean(self.black.toPlainText()))
        self.store.set_setting("white_senders", self._clean(self.white.toPlainText()))
        self.changed.emit()
        self.accept()


# ------------------------------------------------------------------ 自动回复
class AutoReplyDialog(QDialog):
    def __init__(self, store, account_id: int, parent=None):
        super().__init__(parent)
        self.store = store
        self.account_id = int(account_id)
        self.setWindowTitle("自动回复 · " + APP_NAME)
        self.resize(520, 460)
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(8)

        self.on = QCheckBox("开启自动回复（只对新收到的邮件生效）")
        self.on.setChecked(self._get("autoreply_on", "0") == "1")
        root.addWidget(self.on)

        form = QFormLayout()
        form.setSpacing(8)
        self.subject = QLineEdit(self._get("autoreply_subject"))
        self.subject.setPlaceholderText("留空就用「自动回复：原主题」")
        self.body = QPlainTextEdit(self._get("autoreply_body"))
        self.body.setPlaceholderText("例如：我在休假，2 月 3 日回来，急事请打 1xx…")
        form.addRow("主题", self.subject)
        form.addRow("正文", self.body)
        root.addLayout(form, 1)

        tip = QLabel("同一个发件人 24 小时内只自动回一次，防止两边来回互回。\n"
                     "自己发给自己、以及被判进垃圾邮件的邮件不会自动回复。")
        tip.setObjectName("sub")
        tip.setWordWrap(True)
        root.addWidget(tip)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        ok = QPushButton("保存")
        ok.setObjectName("primary")
        ok.clicked.connect(self.on_save)
        btns.addWidget(cancel)
        btns.addWidget(ok)
        root.addLayout(btns)

    def _key(self, name: str) -> str:
        return f"{name}.{self.account_id}"

    def _get(self, name: str, default: str = "") -> str:
        return self.store.get_setting(self._key(name), default)

    def on_save(self):
        self.store.set_setting(self._key("autoreply_on"), "1" if self.on.isChecked() else "0")
        self.store.set_setting(self._key("autoreply_subject"), self.subject.text().strip())
        self.store.set_setting(self._key("autoreply_body"), self.body.toPlainText().strip())
        self.accept()


# ------------------------------------------------------------------ 自动转发
class AutoForwardDialog(QDialog):
    def __init__(self, store, account_id: int, parent=None):
        super().__init__(parent)
        self.store = store
        self.account_id = int(account_id)
        self.setWindowTitle("自动转发 · " + APP_NAME)
        self.resize(500, 340)
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(8)

        self.on = QCheckBox("开启自动转发（新收到的邮件转给下面的地址）")
        self.on.setChecked(self._get("auto_forward_on", "0") == "1")
        root.addWidget(self.on)

        form = QFormLayout()
        form.setSpacing(8)
        self.to = QLineEdit(self._get("auto_forward_to"))
        self.to.setPlaceholderText("a@b.com,c@d.com（逗号分隔）")
        form.addRow("转发到", self.to)
        root.addLayout(form)

        tip = QLabel("转发走这个账户自己的 SMTP，发出后在本机「已发送」里留一份。\n"
                     "被判进垃圾邮件的邮件不转发；自动转发不会转发自己发出的邮件。")
        tip.setObjectName("sub")
        tip.setWordWrap(True)
        root.addWidget(tip)
        root.addStretch(1)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        ok = QPushButton("保存")
        ok.setObjectName("primary")
        ok.clicked.connect(self.on_save)
        btns.addWidget(cancel)
        btns.addWidget(ok)
        root.addLayout(btns)

    def _key(self, name: str) -> str:
        return f"{name}.{self.account_id}"

    def _get(self, name: str, default: str = "") -> str:
        return self.store.get_setting(self._key(name), default)

    def on_save(self):
        self.store.set_setting(self._key("auto_forward_on"), "1" if self.on.isChecked() else "0")
        self.store.set_setting(self._key("auto_forward_to"), self.to.text().strip())
        self.accept()


# ------------------------------------------------------------------ WebDAV 同步
class WebDavDialog(QDialog):
    """系统设置 → WebDAV 同步：填自己的服务器、选远端目录、选要同步哪些数据。"""

    restored = pyqtSignal()

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store
        self.setWindowTitle("WebDAV 同步 · " + APP_NAME)
        self.resize(620, 730)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(10)

        tip = QLabel("同步到你自己能控制的服务器（坚果云、Nextcloud、群晖、宝塔都行），"
                     "不经过任何第三方。账号密码默认只存本机，勾了「连同密码一起备份」才会跟着备份走。")
        tip.setObjectName("sub")
        tip.setWordWrap(True)
        root.addWidget(tip)

        form = QFormLayout()
        form.setVerticalSpacing(9)
        self.url = QLineEdit(self.store.get_setting("webdav_url", ""))
        self.url.setPlaceholderText("https://dav.jianguoyun.com/dav/  或  http://192.168.1.10:5005/")
        self.user = QLineEdit(self.store.get_setting("webdav_user", ""))
        self.user.setPlaceholderText("用户名 / 邮箱")
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText("应用密码 / 密码（留空不改）")
        self.password.setToolTip("第一次填了就存本机；之后再改就重填，留空表示沿用已保存的那个。")
        saved_pass = self.store.get_setting("webdav_pass", "")
        if saved_pass:
            self.password.setPlaceholderText("已保存（留空不改）")
        self.no_password = QCheckBox("服务器不需要密码（同步时不发送认证信息）")
        self.no_password.setToolTip("勾上之后不再发 Authorization：适合局域网里开了匿名读写的 WebDAV，"
                                   "或者只想上传、不想在本机存密码的情况。")
        self.no_password.setChecked(self.store.get_setting("webdav_no_password", "0") == "1")
        self.folder = QLineEdit(self.store.get_setting("webdav_folder", "KikiMail"))
        self.folder.setPlaceholderText("远端目录，例如 KikiMail")
        folder_row = QHBoxLayout()
        folder_row.setSpacing(8)
        folder_row.addWidget(self.folder, 1)
        self.btn_mkdir = QPushButton("新建这个文件夹")
        self.btn_mkdir.setMinimumHeight(32)
        self.btn_mkdir.clicked.connect(self.on_mkdir)
        folder_row.addWidget(self.btn_mkdir)

        form.addRow("服务器地址", self.url)
        form.addRow("用户名", self.user)
        form.addRow("密码（可选）", self.password)
        form.addRow("", self.no_password)
        form.addRow("远端文件夹", self._wrap(folder_row))

        self.cloud_folder = QLineEdit(self.store.get_setting("webdav_cloud_folder", "cloud"))
        self.cloud_folder.setPlaceholderText("云附件放这里，留空就用 cloud")
        self.public_base = QLineEdit(self.store.get_setting("webdav_public_base", ""))
        self.public_base.setPlaceholderText("可选：别人也能打开的地址前缀；留空就用 WebDAV 地址本身")
        form.addRow("云附件子目录", self.cloud_folder)
        form.addRow("公开访问前缀", self.public_base)
        root.addLayout(form)

        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        root.addWidget(line)

        head = QLabel("同步哪些数据")
        head.setObjectName("section")
        root.addWidget(head)

        self.parts: dict[str, QCheckBox] = {}
        for key, label in backup.PART_LABELS.items():
            box = QCheckBox(label)
            box.setChecked(self.store.get_setting(f"webdav_part_{key}", "1" if key != "mail" else "0") == "1")
            self.parts[key] = box
            root.addWidget(box)

        # 账号那一行下面挂一个子选项：备份里要不要连密码一起走
        self.part_secret = QCheckBox("连同密码一起备份（还原后不用再逐个授权）")
        self.part_secret.setToolTip(
            "勾上：备份文件里会带账户密码的明文，换台机器恢复后能直接收信。\n"
            "不勾：只备份邮箱地址、服务器、显示名这些，恢复后要重新填密码。\n"
            "注意：带密码的备份就是一个「谁拿到谁能用」的文件，只放在自己信得过的服务器上。")
        self.part_secret.setChecked(self.store.get_setting("webdav_part_accounts_secret", "0") == "1")
        secret_row = QWidget()
        secret_layout = QHBoxLayout(secret_row)
        secret_layout.setContentsMargins(26, 0, 0, 0)
        secret_layout.addWidget(self.part_secret)
        root.addWidget(secret_row)
        acc_box = self.parts.get("accounts")
        if acc_box is not None:
            self.part_secret.setEnabled(acc_box.isChecked())
            acc_box.toggled.connect(self._sync_secret_row)

        line2 = QFrame()
        line2.setFrameShape(QFrame.Shape.HLine)
        root.addWidget(line2)

        head2 = QLabel("自动备份")
        head2.setObjectName("section")
        root.addWidget(head2)

        self.auto_on = QCheckBox("开启自动备份（到点自动把上面勾选的数据传上去）")
        self.auto_on.setChecked(self.store.get_setting("autobackup_on", "0") == "1")
        root.addWidget(self.auto_on)

        auto_row = QHBoxLayout()
        auto_row.setSpacing(10)
        self.auto_hours = QSpinBox()
        self.auto_hours.setRange(1, 168)
        self.auto_hours.setSuffix(" 小时")
        self.auto_hours.setValue(autobackup.hours_of(self.store))
        self.auto_hours.setMinimumWidth(110)
        self.auto_keep = QSpinBox()
        self.auto_keep.setRange(1, 50)
        self.auto_keep.setSuffix(" 份")
        self.auto_keep.setValue(autobackup.keep_of(self.store))
        self.auto_keep.setMinimumWidth(100)
        auto_row.addWidget(QLabel("每隔"))
        auto_row.addWidget(self.auto_hours)
        auto_row.addWidget(QLabel("云端只留最近"))
        auto_row.addWidget(self.auto_keep)
        auto_row.addStretch(1)
        root.addLayout(auto_row)

        self.auto_tip = QLabel("")
        self.auto_tip.setObjectName("sub")
        self.auto_tip.setWordWrap(True)
        root.addWidget(self.auto_tip)
        self.auto_on.toggled.connect(self._sync_auto_rows)
        self.auto_hours.valueChanged.connect(self._sync_auto_rows)
        self.auto_keep.valueChanged.connect(self._sync_auto_rows)
        self._sync_auto_rows()
        self._sync_secret_row()

        self.status = QLabel("")
        self.status.setObjectName("sub")
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        root.addStretch(1)

        btns = QHBoxLayout()
        self.btn_test = QPushButton("测试连接")
        self.btn_test.clicked.connect(self.on_test)
        self.btn_up = QPushButton("上传备份")
        self.btn_up.setObjectName("primary")
        self.btn_up.clicked.connect(self.on_upload)
        self.btn_down = QPushButton("从云端恢复…")
        self.btn_down.clicked.connect(self.on_restore)
        btns.addWidget(self.btn_test)
        btns.addStretch(1)
        btns.addWidget(self.btn_down)
        btns.addWidget(self.btn_up)
        close = QPushButton("关闭")
        close.clicked.connect(self.accept)
        btns.addWidget(close)
        root.addLayout(btns)

    def _wrap(self, layout) -> QWidget:
        box = QWidget()
        box.setLayout(layout)
        layout.setContentsMargins(0, 0, 0, 0)
        return box

    def _sync_secret_row(self, *_args):
        acc = self.parts.get("accounts")
        on = bool(acc and acc.isChecked())
        self.part_secret.setEnabled(on)
        if not on:
            self.part_secret.setChecked(False)

    def _sync_auto_rows(self, *_args):
        on = self.auto_on.isChecked()
        self.auto_hours.setEnabled(on)
        self.auto_keep.setEnabled(on)
        last = self.store.get_setting("webdav_last_upload", "")
        if on:
            when = ""
            try:
                if last:
                    when = "；上次上传 " + time.strftime("%Y-%m-%d %H:%M", time.localtime(int(last)))
            except ValueError:
                when = ""
            self.auto_tip.setText(
                f"开了之后每隔 {self.auto_hours.value()} 小时自动传一次，云端只保留最近 "
                f"{self.auto_keep.value()} 份，手机/另一台机器恢复时读 kikimail-latest.json.gz"
                f"{when}。上传走的是上面这个服务器，程序不在线时不会补传。")
        else:
            self.auto_tip.setText("不开也行，「上传备份」按钮随时可以手动传一次。")

    # --- 读取界面上的设置
    def _password(self) -> str:
        if self.no_password.isChecked():
            return ""
        typed = self.password.text()
        if typed:
            return typed
        return self.store.get_setting("webdav_pass", "")

    def _client(self):
        user = "" if self.no_password.isChecked() else self.user.text().strip()
        return WebDavClient(self.url.text().strip(), user, self._password())

    def _folder_path(self) -> str:
        return (self.folder.text() or "").strip().strip("/")

    def _selected_parts(self) -> list[str]:
        return [key for key, box in self.parts.items() if box.isChecked()]

    def _save_settings(self):
        self.store.set_setting("webdav_url", self.url.text().strip())
        self.store.set_setting("webdav_user", self.user.text().strip())
        skip = self.no_password.isChecked()
        self.store.set_setting("webdav_no_password", "1" if skip else "0")
        if skip:
            self.store.set_setting("webdav_pass", "")
        elif self.password.text():
            self.store.set_setting("webdav_pass", self.password.text())
        self.store.set_setting("webdav_folder", self._folder_path())
        self.store.set_setting("webdav_cloud_folder",
                               (self.cloud_folder.text() or "cloud").strip().strip("/") or "cloud")
        self.store.set_setting("webdav_public_base", (self.public_base.text() or "").strip().rstrip("/"))
        for key, box in self.parts.items():
            self.store.set_setting(f"webdav_part_{key}", "1" if box.isChecked() else "0")
        acc_on = bool(self.parts.get("accounts") and self.parts["accounts"].isChecked())
        self.store.set_setting("webdav_part_accounts_secret",
                               "1" if acc_on and self.part_secret.isChecked() else "0")
        self.store.set_setting("autobackup_on", "1" if self.auto_on.isChecked() else "0")
        self.store.set_setting("autobackup_hours", str(self.auto_hours.value()))
        self.store.set_setting("autobackup_keep", str(self.auto_keep.value()))

    # --- 三个动作
    def on_test(self):
        self._save_settings()
        try:
            msg = self._client().test()
        except WebDavError as exc:
            self.status.setText(f"⚠ {exc}")
            return
        names = []
        try:
            names = self._client().list_dir(self._folder_path())
        except WebDavError:
            names = []
        extra = f"；远端目录里有 {len(names)} 个文件" if self._folder_path() else ""
        self.status.setText(f"✅ {msg}{extra}")

    def on_mkdir(self):
        self._save_settings()
        folder = self._folder_path()
        if not folder:
            self.status.setText("⚠ 先填远端文件夹名，比如 KikiMail")
            return
        try:
            self._client().mkcol(folder)
        except WebDavError as exc:
            self.status.setText(f"⚠ 新建失败：{exc}")
            return
        self.status.setText(f"✅ 远端文件夹「{folder}」已就绪")

    def on_upload(self):
        self._save_settings()
        parts = self._selected_parts()
        if not parts:
            self.status.setText("⚠ 至少勾一项要同步的数据")
            return
        try:
            out = autobackup.upload(self.store, parts=parts,
                                    with_secret=self.part_secret.isChecked(),
                                    keep=self.auto_keep.value())
        except (WebDavError, OSError, ValueError) as exc:
            self.status.setText(f"⚠ 上传失败：{exc}")
            return
        extra = f"；顺手删了 {out['pruned']} 份旧备份" if out.get("pruned") else ""
        self.status.setText(
            f"✅ 已上传 {out['size'] // 1024} KB（{out['target']}，同时更新 {autobackup.LATEST_NAME}）{extra}")
        self._sync_auto_rows()

    def on_restore(self):
        self._save_settings()
        folder = self._folder_path()
        latest = f"{folder}/kikimail-latest.json.gz" if folder else "kikimail-latest.json.gz"
        try:
            data = self._client().get(latest)
            payload = backup.parse_payload(data)
        except (WebDavError, ValueError, OSError) as exc:
            self.status.setText(f"⚠ 读取云端备份失败：{exc}")
            return
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(int(payload.get("exported_at") or 0)))
        parts = self._selected_parts() or (payload.get("parts") or [])
        names = "、".join(backup.PART_LABELS.get(p, p) for p in parts)
        has_pass = bool(payload.get("with_secret"))
        answer = QMessageBox.question(
            self, "从云端恢复",
            f"云端备份时间：{when}\n要恢复：{names}\n"
            f"备份里{'带' if has_pass else '不带'}账户密码\n\n"
            "恢复规则：账户按邮箱地址认（已存在就只补空字段，不动本机密码；"
            "本机没密码而这个备份带密码时才用备份里的）；"
            "邮件按 Message-ID 认，已有的跳过，不会重复。\n\n继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            stat = backup.restore(self.store, payload, parts)
        except Exception as exc:      # 恢复失败要说清哪一步，不吞
            self.status.setText(f"⚠ 恢复失败：{exc}")
            return
        detail = "，".join(f"{k} {v}" for k, v in stat.items() if v)
        tail = "" if has_pass else "；备份里没带密码，账户要重新授权一次"
        self.status.setText(f"✅ 恢复完成：{detail or '没有可恢复的内容'}{tail}")
        self.restored.emit()


# ------------------------------------------------------------------ 快捷键
class ShortcutsDialog(QDialog):
    """快捷键可以改：点按键格直接按新组合，冲突的当场标红，保存写库。"""

    def __init__(self, win, parent=None):
        super().__init__(parent or win)
        self.win = win
        self.store = getattr(win, "store", None)
        self.setWindowTitle("快捷键与搜索语法 · " + APP_NAME)
        self.setMinimumSize(620, 680)
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(8)

        head = QLabel("快捷键（点右边按键格，直接按新的组合；按 Backspace 清空）")
        f = QFont(head.font())
        f.setBold(True)
        head.setFont(f)
        root.addWidget(head)

        entries = list(getattr(win, "_key_actions", []) or [])
        # 同一个动作只留一行（菜单和托盘可能重复挂了同一个快捷键）
        uniq: dict[str, tuple] = {}
        for act, default in entries:
            uniq.setdefault(act.text(), (act, default))
        rows = sorted(uniq.items(), key=lambda kv: kv[0])

        # 两列排版：先铺满左列，再铺右列，一屏放得下就不用滚动条
        half = (len(rows) + 1) // 2
        self.editors: list[QKeySequenceEdit] = []
        self.defaults: list[str] = []
        self.labels: list[QLabel] = []
        grid = QGridLayout()
        grid.setContentsMargins(0, 4, 0, 4)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(8)
        for col, chunk in ((0, rows[:half]), (1, rows[half:])):
            for r, (text, (act, default)) in enumerate(chunk):
                lab = QLabel(text)
                editor = QKeySequenceEdit()
                editor.setKeySequence(QKeySequence(act.shortcut().toString() or default))
                editor.setClearButtonEnabled(True)
                editor.setMaximumWidth(200)
                editor.editingFinished.connect(self.check_conflicts)
                grid.addWidget(lab, r, col * 2)
                grid.addWidget(editor, r, col * 2 + 1)
                self.editors.append(editor)
                self.defaults.append(default)
                self.labels.append(lab)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        root.addLayout(grid, 2)

        self.tip = QLabel("")
        self.tip.setObjectName("sub")
        self.tip.setWordWrap(True)
        root.addWidget(self.tip)

        head2 = QLabel("搜索语法（输入框里可以直接用）")
        head2.setFont(f)
        root.addWidget(head2)
        table2 = QTableWidget(len(SEARCH_ROWS), 2)
        table2.setHorizontalHeaderLabels(["写法", "含义"])
        table2.verticalHeader().setVisible(False)
        table2.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table2.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        table2.horizontalHeader().setStretchLastSection(True)
        for i, (key, text) in enumerate(SEARCH_ROWS):
            table2.setItem(i, 0, QTableWidgetItem(key))
            table2.setItem(i, 1, QTableWidgetItem(text))
        table2.resizeColumnsToContents()
        root.addWidget(table2, 1)

        btns = QHBoxLayout()
        btn_reset = QPushButton("恢复默认")
        btn_reset.clicked.connect(self.on_reset)
        btns.addWidget(btn_reset)
        btns.addStretch(1)
        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(self.reject)
        btns.addWidget(btn_cancel)
        self.btn_save = QPushButton("保存")
        self.btn_save.setObjectName("primary")
        self.btn_save.clicked.connect(self.on_save)
        btns.addWidget(self.btn_save)
        root.addLayout(btns)
        self.check_conflicts()

    # --- 冲突检测
    def _keys(self) -> list[str]:
        return [ed.keySequence().toString().strip() for ed in self.editors]

    def _conflicts(self) -> dict[str, list[int]]:
        seen: dict[str, list[int]] = {}
        for i, key in enumerate(self._keys()):
            if key:
                seen.setdefault(key.lower(), []).append(i)
        return {k: v for k, v in seen.items() if len(v) > 1}

    def check_conflicts(self):
        color = QColor("#e5484d")
        bad = self._conflicts()
        for i, lab in enumerate(self.labels):
            lab.setStyleSheet(f"color: {color.name()}" if any(i in v for v in bad.values()) else "")
        if bad:
            first = sorted(bad.items(), key=lambda kv: kv[0])[0]
            names = "、".join(self.labels[i].text() for i in first[1])
            self.tip.setText(f"⚠ 快捷键 {first[0]} 被多个动作占用：{names}（保存前先改掉）")
        else:
            self.tip.setText("")
        self.btn_save.setEnabled(not bad)
        return not bad

    def on_reset(self):
        for editor, default in zip(self.editors, self.defaults):
            editor.setKeySequence(QKeySequence(default))
        self.check_conflicts()

    def on_save(self):
        if not self.check_conflicts():
            return
        if self.store is None:
            self.accept()
            return
        for i, editor in enumerate(self.editors):
            text = self.labels[i].text() or ""
            key = editor.keySequence().toString().strip()
            default = self.defaults[i]
            # 和内置一致就不占库，删掉自定义项
            if key == default:
                self.store.set_setting(f"keymap.{text}", "")
            else:
                self.store.set_setting(f"keymap.{text}", key)
        if hasattr(self.win, "apply_shortcuts"):
            self.win.apply_shortcuts()
        self.accept()


# ------------------------------------------------------------------ 附件中心
class AttachmentsDialog(QDialog):
    open_message = pyqtSignal(int)

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store
        self.rows = store.attachment_messages()
        self.setWindowTitle("附件中心 · " + APP_NAME)
        self.setMinimumSize(760, 520)
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(8)

        total = sum(len(parse_attach_names(r.get("attach_names"))) for r in self.rows)
        tip = QLabel(f"共 {len(self.rows)} 封带附件邮件、{total} 个附件；双击一行跳到那封邮件。")
        tip.setObjectName("sub")
        root.addWidget(tip)

        self.table = QTableWidget(len(self.rows), 4)
        self.table.setHorizontalHeaderLabels(["附件", "主题", "发件人", "时间"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setWordWrap(False)
        for i, row in enumerate(self.rows):
            names = parse_attach_names(row.get("attach_names")) or ["（未知附件）"]
            self.table.setItem(i, 0, QTableWidgetItem("、".join(names)))
            self.table.setItem(i, 1, QTableWidgetItem(row.get("subject") or "（无主题）"))
            who = row.get("from_name") or row.get("from_addr") or ""
            self.table.setItem(i, 2, QTableWidgetItem(who))
            self.table.setItem(i, 3, QTableWidgetItem(
                time.strftime("%Y-%m-%d %H:%M", time.localtime(int(row.get("date_ts") or 0)))))
        self.table.cellDoubleClicked.connect(self._on_open)
        root.addWidget(self.table, 1)

        btns = QHBoxLayout()
        btns.addStretch(1)
        close = QPushButton("关闭")
        close.clicked.connect(self.accept)
        btns.addWidget(close)
        root.addLayout(btns)

    def _on_open(self, row_index: int, _col: int):
        if 0 <= row_index < len(self.rows):
            self.open_message.emit(int(self.rows[row_index]["id"]))
            self.accept()


def parse_attach_names(value) -> list[str]:
    """attach_names 用 | 分隔存的（也兼容换行/逗号），拆成文件名列表。"""
    text = (value or "").strip()
    if not text:
        return []
    parts = re.split(r"[|\n,;]+", text)
    return [x.strip() for x in parts if x.strip()]


# ------------------------------------------------------------------ 最近查看
class RecentDialog(QDialog):
    """最近查看的邮件：本机记的浏览记录（最多 80 条），双击一行跳回那封。"""

    open_message = pyqtSignal(int)

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store
        self.rows = store.recent_viewed(80)
        self.setWindowTitle("最近查看的邮件 · " + APP_NAME)
        self.setMinimumSize(760, 520)
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(8)

        tip = QLabel(f"最近看过 {len(self.rows)} 封（只在本机记，最多留 80 条）；双击一行跳到那封邮件。")
        tip.setObjectName("sub")
        root.addWidget(tip)

        self.table = QTableWidget(len(self.rows), 5)
        self.table.setHorizontalHeaderLabels(["查看时间", "主题", "发件人", "邮箱", "备注"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setWordWrap(False)
        for i, row in enumerate(self.rows):
            self.table.setItem(i, 0, QTableWidgetItem(
                time.strftime("%m-%d %H:%M", time.localtime(int(row.get("viewed_at") or 0)))))
            self.table.setItem(i, 1, QTableWidgetItem(row.get("subject") or "（无主题）"))
            who = row.get("from_name") or row.get("from_addr") or ""
            self.table.setItem(i, 2, QTableWidgetItem(who))
            self.table.setItem(i, 3, QTableWidgetItem(row.get("account_email") or ""))
            note = (row.get("note") or "").replace("\n", " ")
            self.table.setItem(i, 4, QTableWidgetItem(note))
        self.table.cellDoubleClicked.connect(self._on_open)
        root.addWidget(self.table, 1)

        btns = QHBoxLayout()
        clear = QPushButton("清空记录")
        clear.setToolTip("把所有邮件的「查看时间」清掉，不影响邮件本身")
        clear.clicked.connect(self.on_clear)
        btns.addWidget(clear)
        btns.addStretch(1)
        close = QPushButton("关闭")
        close.clicked.connect(self.accept)
        btns.addWidget(close)
        root.addLayout(btns)

    def _on_open(self, row_index: int, _col: int):
        if 0 <= row_index < len(self.rows):
            self.open_message.emit(int(self.rows[row_index]["id"]))
            self.accept()

    def on_clear(self):
        if not self.rows:
            return
        if QMessageBox.question(
            self, "清空最近查看",
            f"清掉本机记下的 {len(self.rows)} 条查看记录？邮件本身不受影响。",
        ) != QMessageBox.StandardButton.Yes:
            return
        self.store.clear_viewed()
        self.table.setRowCount(0)
        self.rows = []
        self.accept()


# ------------------------------------------------------------------ 关于
class AboutDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("关于 " + APP_NAME)
        self.setFixedWidth(460)
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 18)
        root.setSpacing(10)
        title = QLabel(f"{APP_NAME_CN} · {APP_NAME}")
        title.setObjectName("h1")
        root.addWidget(title)
        ver = QLabel(f"版本 {APP_VERSION}（构建 {APP_BUILD}）")
        ver.setObjectName("sub")
        root.addWidget(ver)
        body = QLabel(
            "一个本地优先的多账户邮件客户端：\n"
            "• 多邮箱聚合收件箱（Gmail / Outlook·Live / QQ / 163 / iCloud / 自定义 IMAP）\n"
            "• 会话聚合、未读/星标/附件分类、全文搜索\n"
            "• 过滤规则：按发件人/主题/正文/附件自动分类、加星、加标签、移动\n"
            "• 密码用 Windows DPAPI 本机加密，不上传任何第三方服务器\n"
        )
        body.setWordWrap(True)
        root.addWidget(body)
        close = QPushButton("关闭")
        close.setObjectName("primary")
        close.clicked.connect(self.accept)
        root.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)


# ------------------------------------------------------------------ 云附件空间
def _human_size(n: int) -> str:
    size = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


class CloudFilesDialog(QDialog):
    """工具 → 云附件空间：哪些附件已经传到自己的 WebDAV 了。"""

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store
        self.setWindowTitle("云附件空间 · " + APP_NAME)
        self.resize(900, 560)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(10)

        count, total = store.cloud_usage()
        base = store.get_setting("webdav_url", "")
        folder = workers.cloud_dir(store)
        tip = QLabel(
            f"已上传 {count} 个附件，共 {_human_size(total)}。存放位置：{folder}"
            if base else "还没配 WebDAV。先到「系统设置 → WebDAV 同步」填服务器和账号。"
        )
        tip.setObjectName("sub")
        tip.setWordWrap(True)
        root.addWidget(tip)

        self.quota_label = QLabel("")
        self.quota_label.setObjectName("sub")
        self.quota_label.setWordWrap(True)
        root.addWidget(self.quota_label)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["上传时间", "文件", "大小", "来自哪封邮件", "链接"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        head = self.table.horizontalHeader()
        head.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        head.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        head.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        head.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        head.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(0, 130)
        self.table.setColumnWidth(1, 190)
        self.table.setColumnWidth(2, 80)
        self.table.doubleClicked.connect(lambda *_: self.on_open())
        root.addWidget(self.table, 1)

        btns = QHBoxLayout()
        b_copy = QPushButton("复制链接")
        b_copy.clicked.connect(self.on_copy)
        b_open = QPushButton("打开链接")
        b_open.clicked.connect(self.on_open)
        b_down = QPushButton("下载到本机…")
        b_down.clicked.connect(self.on_download)
        b_quota = QPushButton("查服务器空间")
        b_quota.clicked.connect(self.on_quota)
        b_del = QPushButton("从云端删除")
        b_del.clicked.connect(self.on_delete)
        btns.addWidget(b_copy)
        btns.addWidget(b_open)
        btns.addWidget(b_down)
        btns.addWidget(b_quota)
        btns.addStretch(1)
        btns.addWidget(b_del)
        close = QPushButton("关闭")
        close.setObjectName("primary")
        close.clicked.connect(self.accept)
        btns.addWidget(close)
        root.addLayout(btns)

        self.reload()

    # --- 数据
    def reload(self):
        self.rows = self.store.cloud_files(limit=500)
        self.table.setRowCount(len(self.rows))
        for i, rec in enumerate(self.rows):
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(int(rec.get("created_at") or 0)))
            self.table.setItem(i, 0, QTableWidgetItem(when))
            self.table.setItem(i, 1, QTableWidgetItem(rec.get("name") or ""))
            self.table.setItem(i, 2, QTableWidgetItem(_human_size(int(rec.get("size") or 0))))
            subject = rec.get("subject") or ""
            who = rec.get("from_addr") or ""
            label = f"{subject}　{who}".strip() or "（原邮件已删）"
            self.table.setItem(i, 3, QTableWidgetItem(label))
            self.table.setItem(i, 4, QTableWidgetItem(rec.get("url") or ""))

    def _current(self) -> dict:
        idx = self.table.currentRow()
        if idx < 0 or idx >= len(getattr(self, "rows", [])):
            return {}
        return self.rows[idx]

    def on_quota(self):
        """查远端空间：放到后台跑，别把界面卡住。"""
        if self.store.get_setting("webdav_url", "") == "":
            self.quota_label.setText("⚠ 还没配 WebDAV，先在「系统设置 → WebDAV 同步」填服务器")
            return
        self.quota_label.setText("正在查服务器空间…")
        task = workers.submit(workers.dav_quota, self.store)
        self._quota_task = task

        def on_done(info):
            self.quota_label.setText(
                f"服务器空间：已用 {_human_size(int(info.get('used') or 0))}，"
                f"剩余 {_human_size(int(info.get('available') or 0))}，"
                f"共 {_human_size(int(info.get('total') or 0))}")
            self._quota_task = None

        def on_fail(msg):
            self.quota_label.setText(f"⚠ 查不到服务器空间：{msg}")
            self._quota_task = None

        task.signals.done.connect(on_done)
        task.signals.failed.connect(on_fail)

    # --- 动作
    def on_copy(self):
        rec = self._current()
        if not rec:
            return
        from PyQt6.QtWidgets import QApplication

        QApplication.clipboard().setText(rec.get("url") or "")

    def on_open(self):
        rec = self._current()
        if not rec:
            return
        from PyQt6.QtGui import QDesktopServices

        QDesktopServices.openUrl(QUrl(rec.get("url") or ""))

    def on_download(self):
        rec = self._current()
        if not rec:
            return
        from PyQt6.QtWidgets import QFileDialog

        target, _ = QFileDialog.getSaveFileName(self, "下载到本机", rec.get("name") or "附件")
        if not target:
            return
        try:
            client = workers.dav_client(self.store)
            data = client.get(rec.get("remote") or "")
            with open(target, "wb") as fh:
                fh.write(data)
        except Exception as exc:      # noqa: BLE001 - 前端只要一句人话
            QMessageBox.warning(self, "下载失败", str(exc))
            return
        QMessageBox.information(self, "下载完成", f"已保存到：{target}")

    def on_delete(self):
        rec = self._current()
        if not rec:
            return
        if QMessageBox.question(self, "从云端删除",
                                f"确定把「{rec.get('name')}」从你的 WebDAV 上删掉？") \
                != QMessageBox.StandardButton.Yes:
            return
        try:
            result = workers.delete_cloud_attachment(self.store, int(rec["id"]))
        except Exception as exc:
            QMessageBox.warning(self, "删除失败", str(exc))
            return
        if result.get("error"):
            QMessageBox.information(self, "本地记录已清掉",
                                    f"服务器那边没删成：{result['error']}\n（需要的话去网盘里手动删）")
        self.reload()


# ------------------------------------------------------------------ 链接安全检查
class LinkCheckDialog(QDialog):
    """工具 → 链接安全检查：这封邮件里的链接逐条给结论。"""

    def __init__(self, rows, parent=None):
        super().__init__(parent)
        self.rows = list(rows or [])
        self.setWindowTitle("链接安全检查 · " + APP_NAME)
        self.resize(1040, 560)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(10)

        head = QLabel(urlsafe.summarize(self.rows))
        head.setObjectName("section")
        root.addWidget(head)

        note = QLabel("本地规则不联网：看 punycode 仿冒、IP 直连、「@」混淆、短链、可疑后缀、"
                      "登录关键词这些。填了 VirusTotal 的 key 再查「多少引擎判它恶意/钓鱼」，"
                      "填了 BOCE 的 key 再查「是否被墙 / 备案黑名单」。")
        note.setObjectName("sub")
        note.setWordWrap(True)
        root.addWidget(note)

        self.table = QTableWidget(len(self.rows), 3)
        self.table.setHorizontalHeaderLabels(["结论", "域名 / 链接", "为什么"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        vhead = self.table.horizontalHeader()
        vhead.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        vhead.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        vhead.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(0, 104)
        self.table.setColumnWidth(1, 280)
        self.table.setWordWrap(True)
        self.table.setTextElideMode(Qt.TextElideMode.ElideNone)
        for i, row in enumerate(self.rows):
            level = row.get("level") or urlsafe.UNKNOWN
            mark = {urlsafe.RISK: "⚠ 有风险", urlsafe.WARN: "可疑"}.get(level, "正常")
            self.table.setItem(i, 0, QTableWidgetItem(mark))
            self.table.setItem(i, 1, QTableWidgetItem(row.get("host") or row.get("url") or ""))
            # 一条理由一行，宁可把行拉高也不把理由截成省略号
            reasons = list(row.get("reasons") or []) or ["—"]
            item = QTableWidgetItem("\n".join(f"· {r}" for r in reasons))
            item.setToolTip("；".join(reasons))
            self.table.setItem(i, 2, item)
            self.table.setRowHeight(i, self.table.fontMetrics().lineSpacing() * len(reasons) + 14)
        self.table.resizeRowsToContents()
        QTimer.singleShot(0, self.table.resizeRowsToContents)
        self.table.doubleClicked.connect(lambda *_: self.on_open())
        root.addWidget(self.table, 1)

        btns = QHBoxLayout()
        b_open = QPushButton("在浏览器里打开")
        b_open.clicked.connect(self.on_open)
        b_copy = QPushButton("复制完整链接")
        b_copy.clicked.connect(self.on_copy)
        btns.addWidget(b_open)
        btns.addWidget(b_copy)
        btns.addStretch(1)
        close = QPushButton("关闭")
        close.setObjectName("primary")
        close.clicked.connect(self.accept)
        btns.addWidget(close)
        root.addLayout(btns)

    def _current(self) -> dict:
        idx = self.table.currentRow()
        if idx < 0 or idx >= len(self.rows):
            return {}
        return self.rows[idx]

    def on_open(self):
        row = self._current()
        if not row:
            return
        from PyQt6.QtGui import QDesktopServices

        if row.get("level") == urlsafe.RISK:
            if QMessageBox.question(self, "这个链接有风险",
                                    "检测结果说这个链接有风险，还要在浏览器里打开吗？") \
                    != QMessageBox.StandardButton.Yes:
                return
        QDesktopServices.openUrl(QUrl(row.get("url") or ""))

    def on_copy(self):
        row = self._current()
        if not row:
            return
        from PyQt6.QtWidgets import QApplication

        QApplication.clipboard().setText(row.get("url") or "")


