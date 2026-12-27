"""出「邮箱设置」多账户窗口的图（左边账户列表 + 右边该账户的设置），明亮 / 暗黑各一张。

只是给文档出图用的小工具：
    python tools\\shot_settings.py
"""

from __future__ import annotations

import os
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["KIKIMAIL_HOME"] = tempfile.mkdtemp(prefix="kikimail-settings-")

from PyQt6.QtCore import QCoreApplication, Qt, QTimer  # noqa: E402
from PyQt6.QtGui import QFont  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from kikimail.db import Store  # noqa: E402
from kikimail.demo import seed  # noqa: E402
from kikimail.ui import theme  # noqa: E402
from kikimail.ui.dialogs import AccountsDialog  # noqa: E402
from kikimail.ui.main_window import MainWindow  # noqa: E402

OUT = ROOT / "docs" / "screenshots"


def pump(n=10):
    for _ in range(n):
        QCoreApplication.processEvents()


def main():
    app = QApplication(sys.argv[:1])
    app.setFont(QFont("Microsoft YaHei UI", 9))
    store = Store()
    seed(store)
    accs = store.accounts()
    target = int(accs[1]["id"]) if len(accs) > 1 else int(accs[0]["id"])

    for mode, name in (("light", "windows-settings.png"), ("dark", "windows-settings-dark.png")):
        win = MainWindow(store, mode=mode)
        win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        win.resize(1360, 840)
        win.show()
        pump(20)
        dlg = AccountsDialog(store, target, win)
        dlg.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        dlg.setStyleSheet(win.styleSheet())
        dlg.resize(880, 600)
        dlg.show()
        pump(30)
        pix = dlg.grab()
        pix.save(str(OUT / name))
        print("saved", OUT / name, pix.width(), "x", pix.height())
        dlg.close()
        win.close()
        pump(5)

    QTimer.singleShot(0, app.quit)
    pump(5)


if __name__ == "__main__":
    main()
