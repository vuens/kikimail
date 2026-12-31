"""截两张菜单图：视图 →「外观风格」三态子菜单、文件菜单（含开机自动启动）。

只是给文档出图用的小工具：
    python tools\\shot_menu.py
"""

from __future__ import annotations

import os
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["KIKIMAIL_HOME"] = tempfile.mkdtemp(prefix="kikimail-menu-")

from PyQt6.QtCore import QCoreApplication, QPoint, Qt, QTimer  # noqa: E402
from PyQt6.QtGui import QFont  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from kikimail.db import Store  # noqa: E402
from kikimail.demo import seed  # noqa: E402
from kikimail.ui.main_window import MainWindow  # noqa: E402

OUT = ROOT / "docs" / "screenshots"


def pump(n=10):
    for _ in range(n):
        QCoreApplication.processEvents()


def grab_menu(menu, name):
    menu.setStyleSheet(MENU_CSS)
    menu.resize(menu.sizeHint())
    menu.popup(QPoint(40, 40))
    pump(20)
    menu.resize(menu.sizeHint())
    pump(10)
    pixmap = menu.grab()
    pixmap.save(str(OUT / name))
    print("saved", OUT / name, pixmap.width(), "x", pixmap.height())
    menu.close()
    pump(5)


def main():
    global MENU_CSS
    app = QApplication(sys.argv[:1])
    app.setFont(QFont("Microsoft YaHei UI", 9))
    store = Store()
    seed(store)
    win = MainWindow(store, mode="auto")
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    win.resize(1360, 840)
    win.show()
    pump(30)

    MENU_CSS = win.styleSheet()
    bar = win.menuBar()
    for act in bar.actions():
        if act.text() == "视图":
            for inner in act.menu().actions():
                if inner.text() == "外观风格" and inner.menu() is not None:
                    grab_menu(inner.menu(), "windows-theme.png")
        if act.text() == "文件":
            # 开机自动启动的勾选状态取自真实注册结果，不是写死的
            grab_menu(act.menu(), "windows-file-menu.png")

    win.close()
    QTimer.singleShot(0, app.quit)
    pump(5)


MENU_CSS = ""

if __name__ == "__main__":
    main()
