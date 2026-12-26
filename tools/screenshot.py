"""离屏渲染截图，用于验收界面。python tools/screenshot.py"""

from __future__ import annotations

import os
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# 用真实 Windows 平台渲染（离屏平台没有字体库，文字会变方块），窗口不显示到屏幕上
os.environ["KIKIMAIL_HOME"] = tempfile.mkdtemp(prefix="kikimail-shot-")

from PyQt6.QtCore import QCoreApplication, Qt, QTimer  # noqa: E402
from PyQt6.QtGui import QFont  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from kikimail.db import Store  # noqa: E402
from kikimail.demo import seed  # noqa: E402
from kikimail.ui import theme  # noqa: E402
from kikimail.ui.dialogs import AccountDialog, ComposeDialog, OAuthClientsDialog, RulesDialog  # noqa: E402
from kikimail.ui.main_window import MainWindow  # noqa: E402

OUT = ROOT / "docs" / "screenshots"
OUT.mkdir(parents=True, exist_ok=True)


def pump(times: int = 8):
    for _ in range(times):
        QCoreApplication.processEvents()


def main():
    app = QApplication(sys.argv[:1])
    app.setFont(QFont("Microsoft YaHei UI", 9))

    store = Store()
    seed(store)

    win = MainWindow(store, mode="light")
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    win.resize(1360, 840)
    win.show()
    pump(30)

    model = win.list.model_
    for i, row in enumerate(model.rows):
        if "OTN" in (row.get("subject") or ""):
            win.list.setCurrentIndex(model.index(i, 0))
            break
    pump(20)
    win.grab().save(str(OUT / "windows-main.png"))
    print("saved", OUT / "windows-main.png")

    # 深色主题
    win.set_theme_mode("dark", persist=False)
    pump(20)
    win.grab().save(str(OUT / "windows-main-dark.png"))
    print("saved", OUT / "windows-main-dark.png")
    win.set_theme_mode("light", persist=False)
    pump(10)

    acc = AccountDialog(store, None, win)
    acc.email.setText("demo@example.com")
    acc._fill_provider()
    acc._refresh_oauth_label()
    acc.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    acc.show()
    pump(15)
    acc.grab().save(str(OUT / "windows-account.png"))
    print("saved", OUT / "windows-account.png")
    acc.close()

    clients = OAuthClientsDialog(win)
    clients.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    clients.show()
    pump(15)
    clients.grab().save(str(OUT / "windows-oauth-clients.png"))
    print("saved", OUT / "windows-oauth-clients.png")
    clients.close()

    rules_dlg = RulesDialog(store, win)
    rules_dlg.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    rules_dlg.show()
    pump(15)
    rules_dlg.grab().save(str(OUT / "windows-rules.png"))
    print("saved", OUT / "windows-rules.png")
    rules_dlg.close()

    accounts = store.accounts()
    compose = ComposeDialog(store, accounts[0]["id"], parent=win)
    compose.to_edit.setText("wang.gong@example.com")
    compose.subject_edit.setText("Re: OTN 环网割接窗口确认")
    compose.body.setPlainText("王工：\n\n口径没问题，我周三零点前把快照和回退脚本准备好。\n\n演示用户")
    compose.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    compose.show()
    pump(15)
    compose.grab().save(str(OUT / "windows-compose.png"))
    print("saved", OUT / "windows-compose.png")
    compose.close()

    win.close()
    QTimer.singleShot(0, app.quit)
    pump(5)


if __name__ == "__main__":
    main()
