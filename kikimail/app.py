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


def _ask_pin(store) -> bool:
    """启动时的安全锁：输错 3 次就退出。开机自启（--minimized）不拦，免得开机被卡住。"""
    from PyQt6.QtWidgets import QInputDialog, QLineEdit, QMessageBox

    from . import lock

    for attempt in range(3):
        pin, ok = QInputDialog.getText(None, "应用安全锁", "输入启动 PIN：",
                                       QLineEdit.EchoMode.Password)
        if not ok:
            return False
        if lock.verify(store, pin):
            return True
        left = 2 - attempt
        if left <= 0:
            QMessageBox.warning(None, "已锁定", "PIN 连续输错 3 次，程序退出。")
            return False
        QMessageBox.warning(None, "PIN 不对", f"还可以再试 {left} 次。")
    return False


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="kikimail", description="KikiMail 多账户邮件客户端")
    parser.add_argument("--demo", action="store_true", help="使用演示数据启动")
    parser.add_argument("--theme", choices=["light", "dark", "auto"], help="外观风格（auto 跟随系统）")
    parser.add_argument("--sync", action="store_true", help="启动后立即收取邮件")
    parser.add_argument("--minimized", action="store_true",
                        help="启动后不显示窗口，直接缩到托盘（开机自启用）")
    parser.add_argument("--install-autostart", action="store_true",
                        help="登记开机自动启动（登录时在托盘静默启动）后退出")
    parser.add_argument("--remove-autostart", action="store_true",
                        help="取消开机自动启动后退出")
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

    from . import autostart
    if args.install_autostart or args.remove_autostart:
        ok, message = autostart.apply(bool(args.install_autostart))
        print(message)
        return 0 if ok else 1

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

    from . import lock, netproxy

    netproxy.install(store)          # 按设置给 urllib 类请求挂代理
    if not args.minimized and lock.enabled(store) and not _ask_pin(store):
        return 1

    mode = args.theme or store.get_setting("theme", theme.DEFAULT_MODE)
    store.normalize_account_colors()
    window = MainWindow(store, mode=mode)
    if args.minimized and window.tray is not None:
        # 开机自启：不弹窗，托盘里常驻收信
        window.hide()
    else:
        window.show()
    if args.sync or store.get_setting("sync_on_start", "0") == "1":
        QTimer.singleShot(500, window.sync_all)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
