"""离屏渲染截图，用于验收界面。python tools/screenshot.py"""

from __future__ import annotations

import os
import pathlib
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# 用真实 Windows 平台渲染（离屏平台没有字体库，文字会变方块），窗口不显示到屏幕上
os.environ["KIKIMAIL_HOME"] = tempfile.mkdtemp(prefix="kikimail-shot-")

from PyQt6.QtCore import QCoreApplication, QPoint, Qt, QTimer  # noqa: E402
from PyQt6.QtGui import QFont, QPainter  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from kikimail.config import DEFAULT_GROUP_MODE  # noqa: E402
from kikimail.db import Store  # noqa: E402
from kikimail.demo import seed  # noqa: E402
from kikimail.ui import theme  # noqa: E402
from kikimail.ui.dialogs import (  # noqa: E402
    AccountDialog, ComposeDialog, OAuthClientsDialog, RulePacksDialog, RulesDialog,
)
from kikimail.ui.main_window import MainWindow  # noqa: E402

OUT = ROOT / "docs" / "screenshots"
OUT.mkdir(parents=True, exist_ok=True)


def pump(times: int = 8):
    for _ in range(times):
        QCoreApplication.processEvents()


def shot_window(win):
    """窗口截图 + 正文区补上 Chromium 的画面。

    QWebEngineView 的内容走独立合成层，不进窗口的离屏缓冲，直接 grab 主窗口只会
    得到一块空白，所以把 view 自己抓一份贴回正文区。
    """
    # WebEngine 是异步渲染：不空转一会儿，抓到的正文还是白的
    end = time.time() + 1.6
    while time.time() < end:
        QCoreApplication.processEvents()
        time.sleep(0.02)
    pix = win.grab()
    try:
        view_pix = win.reader.view.grab()
        if view_pix.width() > 1 and view_pix.height() > 1:
            tl = win.reader.mapTo(win, QPoint(0, 0))
            painter = QPainter(pix)
            painter.drawPixmap(tl, view_pix)
            painter.end()
    except Exception:
        pass
    return pix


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
    shot_window(win).save(str(OUT / "windows-main.png"))
    print("saved", OUT / "windows-main.png")

    # 深色主题 + 正文翻译（译文在原文上方）
    win.set_theme_mode("dark", persist=False)
    pump(20)
    shot_window(win).save(str(OUT / "windows-main-dark.png"))
    print("saved", OUT / "windows-main-dark.png")

    # 深色主题 + 正文翻译（译文直接盖在原文位置上：版式不动、只换字）
    from kikimail import translate as _tr
    cur = win.current_row or {}
    tr_map = {
        "你好：": "Hello,",
        "老用户，机房的割接窗口批下来了，周三凌晨 0 点到 4 点，VM102 那台反代记得先做快照。"
        "附件是割接脚本和回退步骤。":
            "Lao Yan, the cutover window for the equipment room is approved: Wednesday 00:00–04:00. "
            "Take a snapshot of the VM102 reverse proxy first. The cutover script and rollback "
            "steps are attached.",
        "—— 本邮件由演示数据生成，仅用于界面预览":
            "— Generated from demo data, for interface preview only",
    }
    _orig_tr = _tr.translate_text
    _tr.translate_text = (lambda text, target="zh-CN", timeout=12.0, progress=None:
                          tr_map.get(text.strip(), text))
    try:
        # 演示邮件是中文，这里按「译成英文」演示原位翻译，不依赖联网
        win._translation_html = _tr.translate_html(cur.get("body_html") or "", "en")
    finally:
        _tr.translate_text = _orig_tr
    win._translation_lang = "英文"
    win._sync_translate_btn()
    win._rerender_reader()
    pump(20)
    shot_window(win).save(str(OUT / "windows-translate.png"))
    print("saved", OUT / "windows-translate.png")

    win._translation = ""
    win._translation_html = ""
    win._translation_lang = ""
    win._sync_translate_btn()
    win._rerender_reader()
    pump(10)
    win.set_theme_mode("light", persist=False)
    pump(10)

    # 正文排版样本：那封营销风格的账单邮件（响应式网格），明亮 / 暗黑各一张再拼起来
    win.set_theme_mode("light", persist=False)
    pump(10)
    model = win.list.model_
    for i, row in enumerate(model.rows):
        if "费用账单" in (row.get("subject") or ""):
            win.list.setCurrentIndex(model.index(i, 0))
            break
    pump(25)
    body_pix = []
    body_pix.append(shot_window(win))
    win.set_theme_mode("dark", persist=False)
    pump(20)
    body_pix.append(shot_window(win))
    win.set_theme_mode("light", persist=False)
    pump(10)
    for idx, pix in enumerate(body_pix):
        name = "windows-body.png" if idx == 0 else "windows-body-dark.png"
        pix.save(str(OUT / name))
        print("saved", OUT / name)

    # 聚合新方案：点聚合行 → 中间列变成二级列表（跟主列表一样的行，点一封看一封）
    win.set_group_mode("sender")
    pump(20)
    model = win.list.model_
    for i, row in enumerate(model.rows):
        if (row.get("from_name") or "") == "阿里云" and len(row.get("ids") or []) > 1:
            win.list.setCurrentIndex(model.index(i, 0))
            break
    pump(25)
    shot_window(win).save(str(OUT / "windows-group-list.png"))
    print("saved", OUT / "windows-group-list.png")
    win.set_theme_mode("dark", persist=False)
    pump(15)
    shot_window(win).save(str(OUT / "windows-group-list-dark.png"))
    print("saved", OUT / "windows-group-list-dark.png")
    win.set_theme_mode("light", persist=False)
    pump(10)
    win.close_group()
    win.set_group_mode(DEFAULT_GROUP_MODE)
    pump(10)

    # 读信页标题下的「更多 ▾」菜单：回复 / 转发 / 标为已读 / 稍后处理▸ / 待办▸ / 备注 / 其他▸
    model = win.list.model_
    for i, row in enumerate(model.rows):
        if "OTN" in (row.get("subject") or ""):
            win.list.setCurrentIndex(model.index(i, 0))
            break
    pump(20)
    menu = win._reader_more_menu()
    menu.setStyleSheet(win.styleSheet())
    menu.resize(menu.sizeHint())
    menu.popup(QPoint(-4000, -4000))
    pump(15)
    menu_pix = menu.grab()
    menu.close()
    pump(5)
    from PyQt6.QtGui import QPainter as _QP, QPixmap as _QPM
    base = _QPM(str(OUT / "windows-main.png"))
    if base.isNull():
        base = shot_window(win)
    scale = base.width() / max(1, win.width())
    anchor = win.btn_more.mapTo(win, QPoint(0, 0))
    from PyQt6.QtGui import QPainter as _QP
    painter = _QP(base)
    painter.drawPixmap(int((anchor.x() + win.btn_more.width()) * scale - menu_pix.width()),
                       int((anchor.y() + win.btn_more.height() + 2) * scale), menu_pix)
    painter.end()
    base.save(str(OUT / "windows-more.png"))
    print("saved", OUT / "windows-more.png")

    # 快捷键与搜索语法：两列排好、一屏不用滚动条
    from kikimail.ui.dialogs import ShortcutsDialog
    sc = ShortcutsDialog(win, win)
    sc.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    sc.show()
    pump(25)
    sc.grab().save(str(OUT / "windows-shortcuts.png"))
    print("saved", OUT / "windows-shortcuts.png")
    sc.close()
    pump(5)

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

    # 规则包：先把仓库里的包装进演示库，再截「规则包」对话框
    import json
    import time

    from kikimail import rulepack

    packs_dir = ROOT / "rules"
    index = rulepack.parse_index((packs_dir / "packs.json").read_text("utf-8"))
    fetched = {}
    for item in index["packs"]:
        pack = rulepack.parse_pack((packs_dir / item["file"]).read_text("utf-8"), item["id"])
        n = rulepack.install(store, pack)
        fetched[item["id"]] = {"version": pack["version"], "updated": pack["updated"],
                               "count": n, "file": item["file"]}
    rulepack.save_cache({"index": index, "packs": fetched, "at": int(time.time())})
    store.set_setting("rulepack_meta", json.dumps(fetched, ensure_ascii=False))
    store.set_setting(rulepack.LAST_KEY, str(int(time.time())))
    packs_dlg = RulePacksDialog(store, win)
    packs_dlg.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    packs_dlg.show()
    pump(15)
    packs_dlg.grab().save(str(OUT / "windows-rulepacks.png"))
    print("saved", OUT / "windows-rulepacks.png")
    packs_dlg.close()

    # 应用内提示卡片：暗黑 / 明亮各一张，拼成对比图
    from PyQt6.QtGui import QColor, QPainter, QPixmap

    from kikimail.ui.toast import Toast

    shots = []
    for pal in (theme.DARK, theme.LIGHT):
        t = Toast()
        t.apply_palette(pal)
        t.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        t.show()
        t.show_message("新邮件", "收到 3 封新邮件", 0)
        pump(12)
        shots.append(t.grab())
        t.close()
    gap = 16
    combo = QPixmap(shots[0].width() * 2 + gap * 3, shots[0].height() + gap * 2)
    combo.fill(QColor("#0f1218"))
    painter = QPainter(combo)
    painter.drawPixmap(gap, gap, shots[0])
    painter.drawPixmap(gap * 2 + shots[0].width(), gap, shots[1])
    painter.end()
    combo.save(str(OUT / "windows-toast.png"))
    print("saved", OUT / "windows-toast.png")

    # 验证码卡片：带一键复制按钮
    for pal, name in ((theme.DARK, "windows-toast-code.png"), (theme.LIGHT, "windows-toast-code-light.png")):
        t = Toast()
        t.apply_palette(pal)
        t.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        t.show()
        t.show_message("验证码 482913", "Certd：证书申请成功，请用验证码完成验证", 0, copy_text="482913")
        pump(12)
        t.grab().save(str(OUT / name))
        print("saved", OUT / name)
        t.close()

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
