"""启动入口。

python -m kikimail            正常启动
python -m kikimail --demo     用演示数据启动（写进 数据目录/demo，不碰真实邮件）
python -m kikimail --sync     启动后立刻收取
"""

from __future__ import annotations

import argparse
import logging
import os
import sys


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="kikimail", description="KikiMail 多账户邮件客户端")
    parser.add_argument("--demo", action="store_true", help="使用演示数据启动")
    parser.add_argument("--theme", choices=["light", "dark"], help="强制主题")
    parser.add_argument("--sync", action="store_true", help="启动后立即收取邮件")
    parser.add_argument("--home", help="自定义数据目录")
    args = parser.parse_args(argv)

    if args.home:
        os.environ["KIKIMAIL_HOME"] = args.home

    from .config import app_home, log_path
    if args.demo and not os.environ.get("KIKIMAIL_HOME"):
        demo_home = app_home() / "demo"
        demo_home.mkdir(parents=True, exist_ok=True)
        os.environ["KIKIMAIL_HOME"] = str(demo_home)

    logging.basicConfig(
        filename=str(log_path()),
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        encoding="utf-8",
    )

    from PyQt6.QtCore import QTimer
    from PyQt6.QtGui import QFont
    from PyQt6.QtWidgets import QApplication

    from .db import Store
    from .ui import theme
    from .ui.main_window import MainWindow
    from .ui.widgets import app_icon
    from .version import APP_NAME, APP_VERSION

    app = QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    app.setOrganizationName("vuens")
    app.setWindowIcon(app_icon())
    font = QFont("Microsoft YaHei UI")
    font.setPointSizeF(9.5)
    app.setFont(font)

    store = Store()
    if args.demo:
        from .demo import seed

        seed(store)

    theme_name = args.theme or store.get_setting("theme", "light")
    window = MainWindow(store, theme.DARK if theme_name == "dark" else theme.LIGHT)
    window.show()
    if args.sync or store.get_setting("sync_on_start", "0") == "1":
        QTimer.singleShot(500, window.sync_all)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
