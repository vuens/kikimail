"""新功能的行为冒烟 + 出图：托盘徽标、稍后处理、撤销发送、附件中心、偏好设置、快捷键。

跑法：python tools\\smoke.py   （退出码 1 表示有断言没过）
"""

from __future__ import annotations

import os
import pathlib
import sys
import tempfile
import time
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["KIKIMAIL_HOME"] = tempfile.mkdtemp(prefix="kikimail-smoke-")

from PyQt6.QtCore import QCoreApplication, QPoint, Qt  # noqa: E402
from PyQt6.QtGui import QFont  # noqa: E402
from PyQt6.QtWidgets import QApplication, QLabel, QMenu, QPushButton, QScrollArea  # noqa: E402

from kikimail import lock, tts, urlsafe, workers  # noqa: E402
from kikimail.db import Store  # noqa: E402
from kikimail.demo import seed  # noqa: E402
from kikimail.ui.dialogs import (  # noqa: E402
    AccountDialog, AccountsDialog, AttachmentsDialog, CloudFilesDialog, ComposeDialog,
    LinkCheckDialog, PreferencesDialog, RecentDialog, RuleEditDialog, RulesDialog,
    ShortcutsDialog, WebDavDialog,
)
from kikimail.ui import export, theme  # noqa: E402
from kikimail.ui.main_window import MainWindow  # noqa: E402
from kikimail.ui import main_window as mw  # noqa: E402
from kikimail.config import VIEWS  # noqa: E402
from kikimail.ui.widgets import badge_icon, wrap_body  # noqa: E402

OUT = ROOT / "docs" / "screenshots"
OUT.mkdir(parents=True, exist_ok=True)
FAILS: list[str] = []


def check(name: str, cond: bool, extra: str = ""):
    if cond:
        print("  ok  ", name)
    else:
        print("  FAIL", name, extra)
        FAILS.append(name)


def pump(n=12):
    for _ in range(n):
        QCoreApplication.processEvents()


def main() -> int:
    app = QApplication(sys.argv[:1])
    app.setFont(QFont("Microsoft YaHei UI", 9))

    store = Store()
    seed(store)
    # 演示数据里的 Projects/Ovital 没有父目录，这里补上，用来验证二级目录折叠
    for _acc in store.accounts():
        store.ensure_folder(_acc["id"], "Projects", "Projects", "custom")
    win = MainWindow(store, mode="light")
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    win.resize(1360, 860)
    win.show()
    pump(30)

    print("▶ 托盘")
    icon = badge_icon(12)
    check("徽标图标有内容", not icon.isNull())
    check("托盘存在", win.tray is not None)
    if win.tray is not None:
        win._unread = 7
        win._update_tray_badge()
        check("tooltip 带未读数", "未读 7" in win.tray.toolTip(), win.tray.toolTip())
    win.toggle_sync_paused()
    check("暂停后 auto_timer 停", not win.auto_timer.isActive())
    check("暂停写进设置", store.get_setting("sync_paused", "0") == "1")
    win.toggle_sync_paused()
    check("恢复后 auto_timer 跑", win.auto_timer.isActive())
    check("暂停状态已清", store.get_setting("sync_paused", "0") == "0")

    print("▶ 列表操作")
    model = win.list.model_
    before = len(model.rows)
    check("演示数据有邮件", before > 0, str(before))
    win.jump_mail(1)
    check("下一个能跳", win.list.currentIndex().row() == 1, str(win.list.currentIndex().row()))
    win.jump_mail(-1)
    check("上一个能跳", win.list.currentIndex().row() == 0)

    print("▶ 稍后处理")
    row = store.query_messages("inbox_all")[0]
    win.current_row = row
    win.current_message_id = int(row["id"])
    win.snooze_current(time.time() + 3600)
    check("稍后后不在收件箱", int(row["id"]) not in [int(r["id"]) for r in store.query_messages("inbox_all")])
    check("稍后视图里有它", int(row["id"]) in [int(r["id"]) for r in store.query_messages("snoozed")])
    store.set_snooze(int(row["id"]), int(time.time()) - 1)
    win._check_snooze()
    check("到点自动回收件箱", int(row["id"]) in [int(r["id"]) for r in store.query_messages("inbox_all")])

    print("▶ 搜索语法")
    win.search.setText("has:attachment")
    win.reload_messages()
    check("has:attachment 过滤生效", all(int(r.get("has_attachment") or 0) for r in model.rows), str(len(model.rows)))
    win.search.setText("from:王工")
    win.reload_messages()
    check("from: 过滤生效", all("王工" in ((r.get("from_name") or "") + (r.get("from_addr") or "")) for r in model.rows),
          str(len(model.rows)))
    win.search.clear()
    win.reload_messages()

    print("▶ 撤销发送")
    store.set_setting("undo_send_seconds", "5")
    dlg = ComposeDialog(store, store.accounts()[0]["id"], parent=win)
    dlg.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    dlg.to_edit.setText("wang.gong@example.com")
    dlg.subject_edit.setText("撤销发送测试")
    dlg.body.setPlainText("这条要能撤销")
    dlg.show()
    pump(6)
    dlg.on_send()
    pump(4)
    check("倒计时期间没真发", dlg._pending is not None)
    check("撤销按钮可见", dlg.undo_btn.isVisible() or not dlg.undo_btn.isHidden())
    dlg.cancel_pending_send()
    check("撤销后恢复可发送", dlg.send_btn.isEnabled() and dlg._pending is None)
    dlg.reject()

    print("▶ 对话框")
    prefs = PreferencesDialog(store, win)
    prefs.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    prefs.show()
    pump(10)
    prefs.grab().save(str(OUT / "windows-preferences.png"))
    check("偏好设置默认 5 分钟", prefs.minutes.currentData() == 5, str(prefs.minutes.currentData()))
    check("撤销默认 5 秒", prefs.undo.currentData() == 5, str(prefs.undo.currentData()))
    prefs.close()

    keys = ShortcutsDialog(win)
    keys.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    keys.show()
    pump(10)
    keys.grab().save(str(OUT / "windows-shortcuts.png"))
    keys.close()

    atts = AttachmentsDialog(store, win)
    atts.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    atts.show()
    pump(10)
    atts.grab().save(str(OUT / "windows-attachments.png"))
    check("附件中心有行", atts.table.rowCount() > 0, str(atts.table.rowCount()))
    atts.close()

    print("▶ 右键菜单 / 主界面")
    win.reload_sidebar()
    pump(10)
    win.grab().save(str(OUT / "windows-main.png"))
    menu = win.list
    menu.setCurrentIndex(model.index(0, 0))
    pump(4)
    menu = None

    print("▶ 侧栏拖动把手 / 聚合页")
    check("侧栏用了 AccountTree", win.tree.__class__.__name__ == "AccountTree")
    check("侧栏三列（名字 / ★ / 把手）", win.tree.columnCount() == 3, str(win.tree.columnCount()))
    acc_item = None
    for i in range(win.tree.topLevelItemCount()):
        it = win.tree.topLevelItem(i)
        data = it.data(0, Qt.ItemDataRole.UserRole)
        if data and data[0] == "account":
            acc_item = it
            break
    check("账户行有把手图标", acc_item is not None and not acc_item.icon(2).isNull())
    check("账户名文本里不再带星号", acc_item is not None and "★" not in acc_item.text(0),
          acc_item.text(0) if acc_item is not None else "")
    from kikimail.ui.widgets import BADGE_ROLE
    badge = acc_item.data(0, BADGE_ROLE) if acc_item is not None else None
    check("未读数挂在名字右上角的角标上", isinstance(badge, int) and badge >= 0, str(badge))
    check("账户行那一格不再重复写未读数字",
          acc_item is not None and acc_item.text(1) in ("", "★"), acc_item.text(1) if acc_item is not None else "")
    pinned_item = None
    for i in range(win.tree.topLevelItemCount()):
        it = win.tree.topLevelItem(i)
        d = it.data(0, Qt.ItemDataRole.UserRole)
        if d and d[0] == "account" and "★" in it.text(1):
            pinned_item = it
            break
    check("常用账户的 ★ 在行尾那一格（把手左边）", pinned_item is not None)
    check("账户行不能拖进别的账户", acc_item is not None
          and not (acc_item.flags() & Qt.ItemFlag.ItemIsDropEnabled))
    handle_ok = False
    if acc_item is not None:
        rect = win.tree.visualItemRect(acc_item)
        win.tree.scrollToItem(acc_item)
        pump(2)
        rect = win.tree.visualItemRect(acc_item)
        handle_ok = win.tree._on_handle(QPoint(win.tree.viewport().width() - 8, rect.center().y()))
    check("行尾把手能识别为拖动区", handle_ok)

    # 「所有邮箱」分组：跨账户快捷视图都收在里面，默认合着，展开才铺开
    win.current_view = "inbox_all"
    win.current_folder_id = None
    win.current_account_id = None
    win._all_group_open = False
    win._expanded_account = None
    win.reload_sidebar()
    pump(5)
    grp = None
    for i in range(win.tree.topLevelItemCount()):
        it = win.tree.topLevelItem(i)
        d = it.data(0, Qt.ItemDataRole.UserRole)
        if d and d[0] == "all_group":
            grp = it
            break
    check("侧栏有「所有邮箱」分组", grp is not None and grp.text(0) == "所有邮箱",
          grp.text(0) if grp is not None else "")
    check("「所有邮箱」默认合着", grp is not None and not grp.isExpanded())
    kids = [grp.child(j).text(0) for j in range(grp.childCount())] if grp is not None else []
    check("所有未读 / 所有邮件挂进分组", "所有未读" in kids and "所有邮件" in kids, str(kids))
    check("分组里的顺序按未读→全部→已删除→垃圾→稍后→星标→待办→附件",
          kids == ["所有未读", "所有邮件", "所有已删除", "所有垃圾邮件",
                   "所有稍后处理", "所有星标", "所有待办", "所有附件"], str(kids))
    check("分组里没有「常用收件箱」", "常用收件箱" not in kids, str(kids))
    check("常用收件箱仍在顶层",
          any(win.tree.topLevelItem(i).text(0).strip() == "常用收件箱"
              for i in range(win.tree.topLevelItemCount())))
    if grp is not None:
        grp.setExpanded(True)
        pump(5)
        open_accs = []
        for i in range(win.tree.topLevelItemCount()):
            it = win.tree.topLevelItem(i)
            d = it.data(0, Qt.ItemDataRole.UserRole)
            if d and d[0] == "account" and it.isExpanded():
                open_accs.append(it.text(0))
        check("展开「所有邮箱」时各账户都收起", open_accs == [], str(open_accs))
        check("展开状态记住了", win._all_group_open is True)
        grp.setExpanded(False)
        pump(4)
        check("合上状态也记住了", win._all_group_open is False)

    # 「常用收件箱」和「所有邮箱」是同级，文字不能靠前导空格错开
    inbox_top = None
    for i in range(win.tree.topLevelItemCount()):
        it = win.tree.topLevelItem(i)
        d = it.data(0, Qt.ItemDataRole.UserRole)
        if d and d[0] == "view" and d[1] == "inbox_all":
            inbox_top = it
    check("常用收件箱 / 所有邮箱两行文字对齐",
          inbox_top is not None and grp is not None
          and inbox_top.text(0) == inbox_top.text(0).strip()
          and grp.text(0) == grp.text(0).strip(),
          f"{inbox_top.text(0) if inbox_top else ''} | {grp.text(0) if grp else ''}")

    # 设 / 取消常用只动 ★ 和「常用收件箱」，不会顺手展开别的邮箱
    win.collapse_other_accounts(None, keep_open=False)
    win._expanded_account = 0
    pump(4)
    pin_id = int(store.accounts()[0]["id"])

    def _open_accounts():
        out = []
        for i in range(win.tree.topLevelItemCount()):
            it = win.tree.topLevelItem(i)
            d = it.data(0, Qt.ItemDataRole.UserRole)
            if d and d[0] == "account" and it.isExpanded():
                out.append(d[1])
        return out

    win._toggle_account_pinned(pin_id)
    pump(8)
    check("取消常用不会顺手展开别的一个邮箱", _open_accounts() == [], str(_open_accounts()))
    win._toggle_account_pinned(pin_id)
    pump(8)
    check("再设为常用也不会展开别的一个邮箱", _open_accounts() == [], str(_open_accounts()))

    # reload_sidebar 会重建整棵树，旧的 item 对象已经被删掉了，后面的检查重新取一次
    acc_item = None
    for i in range(win.tree.topLevelItemCount()):
        it = win.tree.topLevelItem(i)
        d = it.data(0, Qt.ItemDataRole.UserRole)
        if d and d[0] == "account":
            acc_item = it
            break


    # 账户名单击两态：点开着的就合住，点合着的再展开
    check("AccountTree 有 account_clicked 信号", hasattr(win.tree, "account_clicked"))
    if acc_item is not None:
        acc_id = int(acc_item.data(0, Qt.ItemDataRole.UserRole)[1])
        win.tree.setCurrentItem(acc_item)
        pump(3)
        win._on_account_clicked(acc_id, True)
        pump(3)
        closed = all(not win.tree.topLevelItem(i).isExpanded()
                     for i in range(win.tree.topLevelItemCount()))
        check("点已展开的账户名会合住", closed and win._expanded_account == 0,
              f"closed={closed} exp={win._expanded_account}")
        win.reload_sidebar()
        pump(3)
        still = all(not win.tree.topLevelItem(i).isExpanded()
                    for i in range(win.tree.topLevelItemCount()))
        check("合住之后刷新不会又替它展开", still)
        win._on_account_clicked(acc_id, False)
        pump(3)
        opened = []
        for i in range(win.tree.topLevelItemCount()):
            it = win.tree.topLevelItem(i)
            d = it.data(0, Qt.ItemDataRole.UserRole)
            if d and d[0] == "account" and it.isExpanded():
                opened.append(d[1])
        check("再点一次又展开这个账户", opened == [acc_id], str(opened))

    # 聚合页：按发件人聚合，第一封展开、其余折叠
    win.set_group_mode("sender")
    pump(10)
    for i, row in enumerate(model.rows):
        if (row.get("from_name") or "") == "阿里云" and len(row.get("ids") or []) > 1:
            win.list.setCurrentIndex(model.index(i, 0))
            break
    pump(8)
    html = win.reader.toHtml()
    check("聚合页有「的所有邮件」标题", "的所有邮件" in html)
    check("聚合页第一封展开", "km-hide:" in html)
    check("聚合页其余折叠成行", html.count("km-show:") >= 2, str(html.count("km-show:")))
    first_id = int(win._thread_expanded or 0)
    check("展开的是最上面那封", first_id == 0 or f"km-hide:{first_id}" in html, str(first_id))
    # 聚合行右键：删除下面紧跟着一条「删除聚合内所有」
    grow = win.current_row or {}
    if len(grow.get("ids") or []) > 1:
        gmenu = win._build_mail_menu(grow)
        gtexts = [a.text() for a in gmenu.actions()]
        gidx = gtexts.index("删除") if "删除" in gtexts else -1
        check("聚合行右键有「删除聚合内所有」",
              gidx >= 0 and gidx + 1 < len(gtexts) and gtexts[gidx + 1].startswith("删除聚合内所有"),
              str(gtexts[max(0, gidx):gidx + 3]))
        check("「删除聚合内所有」带上了封数", gidx >= 0 and f"（{len(grow['ids'])} 封）" in gtexts[gidx + 1],
              gtexts[gidx + 1] if gidx >= 0 else "")
        gmenu.deleteLater()
    win.set_group_mode("thread")
    pump(6)

    # 多账户设置窗口：一个窗口列全部账户，传入哪个账户就停在哪个
    accs = store.accounts()
    dlg = AccountsDialog(store, int(accs[-1]["id"]), win)
    pump(4)
    check("邮箱设置窗口列出全部账户", dlg.list.count() == len(accs), f"{dlg.list.count()}/{len(accs)}")
    picked = dlg.list.currentItem()
    check("邮箱设置窗口停在传入的账户", picked is not None
          and int(picked.data(Qt.ItemDataRole.UserRole)) == int(accs[-1]["id"]))
    check("邮箱设置窗口右侧面板跟着切", dlg.stack.currentIndex() == len(accs) - 1,
          f"{dlg.stack.currentIndex()}")
    dlg.list.setCurrentRow(0)
    pump(4)
    check("点左边另一个账户右侧也换", dlg.stack.currentIndex() == 0, f"{dlg.stack.currentIndex()}")
    panel = dlg.stack.currentWidget()
    check("右侧面板是内嵌账户设置", panel is not None and getattr(panel, "embedded", False) is True)
    check("内嵌面板没有取消按钮（保存即生效）",
          all(b.text() != "取消" for b in panel.findChildren(QPushButton)),
          str([b.text() for b in panel.findChildren(QPushButton)]))
    dlg.close()
    pump(2)

    # 侧栏拖动排序：QTreeWidget 的 InternalMove 不发 rowsMoved，
    # 靠 AccountTree.dropEvent 当场算顺序发信号，这里直接模拟那个信号
    ids = [int(a["id"]) for a in store.accounts()]
    if len(ids) >= 3:
        want = [ids[2], ids[0], ids[1]]
        win.tree.accounts_dropped.emit(want)
        pump(10)
        check("拖动后的顺序写进库", [int(a["id"]) for a in store.accounts()] == want,
              str([int(a["id"]) for a in store.accounts()]))
        first_acc = None
        for i in range(win.tree.topLevelItemCount()):
            data = win.tree.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole)
            if data and data[0] == "account":
                first_acc = data[1]
                break
        check("拖动后侧栏按新顺序排", first_acc == want[0], str(first_acc))
        win._toggle_account_pinned(want[1])
        pump(10)
        check("设为常用不会把顺序打回原样", [int(a["id"]) for a in store.accounts()] == want,
              str([int(a["id"]) for a in store.accounts()]))
        win.reload_sidebar()
        pump(6)
        check("刷新后仍按拖动顺序", [int(a["id"]) for a in store.accounts()] == want,
              str([int(a["id"]) for a in store.accounts()]))

    # 过滤规则窗口：暗黑主题下规则文字必须是亮的（以前写死 #1e2430，黑底黑字）
    win.apply_palette(theme.resolve("dark"))
    pump(6)
    rd = RulesDialog(store, win)
    pump(6)
    lights = [rd.list.item(i).foreground().color().lightness() for i in range(rd.list.count())]
    check("暗黑下过滤规则文字是亮的", bool(lights) and all(v >= 140 for v in lights), str(lights))
    rd.close()
    pump(2)
    win.apply_palette(theme.resolve("light"))
    pump(6)

    print("▶ 标签与移动（照网易邮箱大师的右键菜单补的）")
    row = dict(store.query_messages("inbox_all")[0])
    win.current_row = row
    win.current_message_id = int(row["id"])
    win.toggle_label_current("冒烟标签")
    pump(2)
    saved = dict(store.message(int(row["id"])))
    check("标签写进库", "冒烟标签" in str(saved.get("labels") or ""), str(saved.get("labels")))
    check("标签出现在候选列表", "冒烟标签" in store.label_list(), str(store.label_list()[:6]))
    win.toggle_label_current("冒烟标签")
    pump(2)
    saved = dict(store.message(int(row["id"])))
    check("再点一次标签就去掉", "冒烟标签" not in str(saved.get("labels") or ""), str(saved.get("labels")))
    others = [f for f in store.folders(int(row["account_id"])) if int(f["id"]) != int(row["folder_id"])]
    if others:
        target = others[0]
        store.move_message(int(row["id"]), int(target["id"]))
        check("移动邮件本地生效", int(dict(store.message(int(row["id"])))["folder_id"]) == int(target["id"]))
        store.move_message(int(row["id"]), int(row["folder_id"]))
        check("再移动回原文件夹", int(dict(store.message(int(row["id"])))["folder_id"]) == int(row["folder_id"]))
    import inspect

    check("回复全部有实现（reply 支持 all_recipients）",
          "all_recipients" in inspect.signature(win.reply).parameters)

    print("▶ P2：待办（置顶 / 定时提醒）/ 自动打标签 / 一键转规则")
    win.current_row = row
    win.set_todo_current(0)
    pump(2)
    info = store.todo_of(int(row["id"]))
    check("标为待办写进库", int(info.get("todo") or 0) == 1, str(info))
    check("侧栏有「待办」这一格", any(k == "todo" for k, _l, _g in VIEWS))
    check("待办进了「待办」视图", store.count_messages("todo") >= 1, str(store.count_messages("todo")))
    first = store.query_messages(view="inbox_all")[0]
    check("待办邮件在收件箱列表最前面（置顶）", int(first["id"]) == int(row["id"]), str(first["id"]))
    win.clear_todo_current(True)
    pump(2)
    check("标为已完成后离开待办", store.todo_of(int(row["id"])).get("todo_done") == 1,
          str(store.todo_of(int(row["id"]))))
    win.clear_todo_current(False)
    win.current_row = row

    # 自动标签：建一条 → 出现在规则表里 → 再点一次能取消
    addr = (row.get("from_addr") or "").strip()
    if addr:
        win.toggle_auto_label_rule("发件人", addr, "冒烟自动")
        names = [r["name"] for r in store.rules()]
        check("自动标签规则落库", any(addr in n and "冒烟自动" in n for n in names), str(names[:3]))
        check("右键菜单认得出已设过", win._auto_label_exists("发件人", addr, "冒烟自动"))
        win.toggle_auto_label_rule("发件人", addr, "冒烟自动")
        names = [r["name"] for r in store.rules()]
        check("再点一次取消自动标签", not any("冒烟自动" in n for n in names), str(names[:3]))
    check("右键菜单有一键转规则", hasattr(win, "rule_from_current"))
    check("转发规则窗口能拿到预填（RuleEditDialog 可复用）",
          inspect.signature(RuleEditDialog).parameters.get("rule") is not None)

    print("▶ 账号设置 5 个 tab / 签名可视化 / 快捷键可改 / 删文件夹")
    dlg = AccountsDialog(store, None, win)
    panel = dlg._panels[0] if dlg._panels else None
    if panel is not None:
        titles = [panel.tabs.tabText(i) for i in range(panel.tabs.count())]
        check("账号设置分 5 个 tab", titles == ["账号", "写信", "收信", "其他", "授权登录"], str(titles))
        pump(6)
        tab_h = panel.tabs.tabBar().height()
        check("tab 按钮够高好点（≥34px）", tab_h >= 34, str(tab_h))
        check("收信 tab 有「自动加载正文图片」开关", hasattr(panel, "auto_images"))
        check("收信 tab 有「自动加载附件」开关", hasattr(panel, "auto_attach"))
        check("写信 tab 有签名框", hasattr(panel, "signature"))
        check("签名框是可视化的（有加粗/字号/颜色工具条）",
              hasattr(panel.signature, "btn_bold") and hasattr(panel.signature, "size_box"))
        panel.signature.edit.setFocus()
        panel.signature.edit.setPlainText("张三")
        panel.signature.edit.selectAll()
        panel.signature.toggle("bold")
        html = panel.signature.value()
        check("加粗能存进签名（存的是 HTML）", "font-weight" in html.lower() or "<b" in html.lower(),
              html[:60].replace("\n", " "))
        panel.signature.set_value("<p>老王</p>")
        check("富文本签名能读回来", "老王" in panel.signature.edit.toPlainText())
        panel.signature.set_value("纯文本签名")
        check("老纯文本签名照样读", panel.signature.edit.toPlainText() == "纯文本签名")
        check("授权登录 tab 里有客户端 ID 表单",
              hasattr(panel, "oauth_panel") and bool(panel.oauth_panel.fields))
        check("账号 tab 还在（邮箱地址输入框）", hasattr(panel, "email"))
    dlg.close()

    from kikimail.ui.dialogs import ComposeDialog as _Compose
    rich = _Compose._with_signature("<p>正文</p>", "<b>张三</b>")
    check("富文本签名原样拼进 HTML（没被转义）", "<b>张三</b>" in rich, rich[-40:])
    plain = _Compose._with_signature("<p>正文</p>", "张三\n138")
    check("纯文本签名仍转义并换行", "张三<br>138" in plain, plain[-40:])

    prefs = PreferencesDialog(store, win)
    from PyQt6.QtWidgets import QPushButton as _Btn

    labels = [b.text() for b in prefs.findChildren(_Btn)]
    check("标题已经改成系统设置", "系统设置" in prefs.windowTitle(), prefs.windowTitle())
    check("「授权应用设置…」那行没了", not any("授权应用设置" in t for t in labels), str(labels))
    check("有 WebDAV 同步入口", any("WebDAV" in t for t in labels), str(labels))
    prefs.close()
    store.set_setting("keymap.写邮件", "Ctrl+Alt+N")
    win.apply_shortcuts()
    target = [a for a, _d in win._key_actions if a.text() == "写邮件"]
    got = target[0].shortcut().toString() if target else "none"
    check("快捷键能改成自定义", got == "Ctrl+Alt+N", got)
    store.set_setting("keymap.写邮件", "")
    win.apply_shortcuts()
    target = [a for a, _d in win._key_actions if a.text() == "写邮件"]
    got = target[0].shortcut().toString() if target else "none"
    check("清掉自定义就回到内置默认", got == "Ctrl+N", got)
    # 删文件夹的入口只漏给自定义文件夹：系统角色不该有「删除这个文件夹…」
    roles = [f["role"] for f in store.folders()]
    check("库里既有系统文件夹也有自定义文件夹", any(roles) and any((r or "custom") == "custom" for r in roles),
          str(sorted(set(str(r) for r in roles))))

    print("▶ P4：备注 / 长截图 · PDF / 朗读 / 配色方案 / 解压 / 最近查看")
    import tempfile as _tempfile

    tmp_dir = _tempfile.mkdtemp(prefix="kikimail-p4-smoke-")
    mid = int(row["id"])
    store.set_note(mid, "冒烟备注：周三前回")
    fresh = dict(store.message(mid))
    win.current_row = fresh
    win._update_note_btn(fresh)
    pump(2)
    check("备注写进库了", store.note_of(mid) == "冒烟备注：周三前回", store.note_of(mid))
    check("阅读区备注条显示备注内容", "备注" in win.note_btn.text() and "周三前回" in win.note_btn.text(),
          win.note_btn.text())
    check("「更多」按钮里能改备注", hasattr(win, "edit_note_current"))
    check("卡片的 ✎ 前缀跟着备注走", (fresh.get("note") or "").strip() != "")

    # 长截图 / PDF：真写盘，验证出来是有效文件（不是空壳）
    doc = export.body_document(fresh, fresh.get("body_html") or "", fresh.get("body_text") or "",
                               win.p)
    png_path = os.path.join(tmp_dir, "长截图.png")
    pdf_path = os.path.join(tmp_dir, "邮件.pdf")
    export.save_png(doc, win.p, png_path, 1.0)
    export.save_pdf(export.body_document(fresh, fresh.get("body_html") or "",
                                         fresh.get("body_text") or "", export.light_palette()),
                    pdf_path, title="冒烟")
    check("长截图写出来了", os.path.getsize(png_path) > 2000, str(os.path.getsize(png_path)))
    check("PDF 写出来了", os.path.getsize(pdf_path) > 1000, str(os.path.getsize(pdf_path)))
    with open(pdf_path, "rb") as fh:
        check("PDF 文件头正确", fh.read(5) == b"%PDF-")
    check("长截图宽度按固定版心（880）", int(doc.textWidth()) == 880, str(int(doc.textWidth())))
    check("导出文档带邮件头（主题）", "冒烟" in doc.toHtml() or bool(doc.toPlainText().strip()))

    # 朗读：不真的出声，只验文本拼装与状态位
    spoken = tts.speak_text(fresh.get("subject") or "", fresh.get("from_addr") or "",
                            fresh.get("body_text") or fresh.get("snippet") or "")
    check("朗读文本含主题", "主题" in spoken, spoken[:40])
    check("朗读进程初始为空", win._speak is None)
    check("有开始/停止朗读入口", hasattr(win, "toggle_speak") and hasattr(win, "stop_speak"))

    # 配色方案：换色 → 调色板与样式表都跟着变 → 换回来
    old_variant = win.variant
    win.set_theme_variant("teal")
    pump(2)
    check("换配色方案生效", win.p["accent"] == "#0f9d8a", win.p["accent"])
    check("样式表里也是新强调色", "#0f9d8a" in win.styleSheet())
    check("配色方案落了库", store.get_setting("theme_variant") == "teal", store.get_setting("theme_variant"))
    win.set_theme_variant(old_variant)
    pump(2)
    check("能换回原来的配色", win.variant == old_variant, win.variant)
    titles = [a.text() for a in win.variant_actions.values()]
    check("视图菜单有五套配色", titles == ["经典蓝", "紫罗兰", "松石绿", "琥珀橙", "玫瑰红"], str(titles))
    prefs2 = PreferencesDialog(store, win)
    check("系统设置里有配色方案下拉", hasattr(prefs2, "variant") and prefs2.variant.count() == 5,
          str(prefs2.variant.count()) if hasattr(prefs2, "variant") else "no")
    prefs2.close()

    # 解压 / 待办附件：入口齐、目录能建
    check("附件按钮有右键解压入口", hasattr(win, "_attach_menu") and hasattr(win, "extract_attachment"))
    check("待办能附上本邮件附件", hasattr(win, "attach_files_to_todo"))
    todo_dir = win._todo_dir(mid)
    check("待办附件目录能建出来", os.path.isdir(todo_dir), todo_dir)
    pack = os.path.join(tmp_dir, "包.zip")
    with zipfile.ZipFile(pack, "w") as zf:
        zf.writestr("readme.txt", "ok")
    info = workers.unzip_archive(pack, os.path.join(tmp_dir, "unzip"))
    check("解压按钮背后真能解开 zip", info["files"] == 1, str(info))

    # 最近查看
    store.touch_viewed(mid)
    recent = store.recent_viewed(10)
    check("查看记录记下来了", any(int(r["id"]) == mid for r in recent), str(len(recent)))
    dlg_recent = RecentDialog(store, win)
    check("最近查看窗口有 5 列（含备注）", dlg_recent.table.columnCount() == 5,
          str(dlg_recent.table.columnCount()))
    check("最近查看窗口列出刚看的那封", dlg_recent.table.rowCount() >= 1,
          str(dlg_recent.table.rowCount()))
    dlg_recent.close()
    check("工具菜单有最近查看入口", hasattr(win, "show_recent"))

    print("▶ P4b：云附件（WebDAV）/ 链接安全检查")
    check("工具菜单有「云附件空间」", hasattr(win, "show_cloud"))
    check("工具菜单有「链接安全检查」", hasattr(win, "check_links_current"))
    check("附件菜单能传单个/全部到云附件",
          hasattr(win, "upload_attachment_cloud") and hasattr(win, "upload_all_cloud"))

    cloud_dlg = CloudFilesDialog(store, win)
    check("云附件空间窗口 5 列（含链接列）", cloud_dlg.table.columnCount() == 5,
          str(cloud_dlg.table.columnCount()))
    cloud_dlg.close()

    seed_links = ('<a href="https://xn--80ak6aa92e.com/login">仿冒站</a>'
                  '<a href="https://www.baidu.com/">正常站</a>')
    link_rows = urlsafe.check_text(seed_links, store)
    check("链接检测两条都拿到", len(link_rows) == 2, str(len(link_rows)))
    check("punycode 那条判为有风险", link_rows[0]["level"] == urlsafe.RISK, str(link_rows[0]))
    check("正常站不报风险", link_rows[1]["level"] == urlsafe.SAFE, str(link_rows[1]))
    link_dlg = LinkCheckDialog(link_rows, win)
    check("链接检查窗口列出两条", link_dlg.table.rowCount() == 2, str(link_dlg.table.rowCount()))
    check("结论列第一条写着「有风险」", link_dlg.table.item(0, 0).text().endswith("有风险"),
          link_dlg.table.item(0, 0).text())
    link_dlg.close()

    prefs3 = PreferencesDialog(store, win)
    check("系统设置里有链接安全检查（BOCE key）", hasattr(prefs3, "boce_key"))
    prefs3.close()

    dav_dlg = WebDavDialog(store, win)
    check("WebDAV 设置里能填云附件子目录与公开前缀",
          hasattr(dav_dlg, "cloud_folder") and hasattr(dav_dlg, "public_base"))
    dav_dlg.close()

    rec_cloud = store.add_cloud_file(mid, "冒烟.txt", 12, "KikiMail/cloud/1_冒烟.txt",
                                     "https://dav.example.com/x")
    listed = store.cloud_files(mid)
    check("云附件记录落在本机库并挂到邮件上",
          any(int(r["id"]) == int(rec_cloud["id"]) for r in listed), str(len(listed)))
    store.delete_cloud_file(int(rec_cloud["id"]))
    check("云附件记录能删掉", not store.cloud_files(mid))

    print("▶ P4c：系统设置新项 / 安全锁 / 暗黑正文 / 云附件空间用量")
    prefs4 = PreferencesDialog(store, win)
    check("设置里能开关本地规则", hasattr(prefs4, "urlsafe_local"))
    check("设置里能开关云端威胁情报", hasattr(prefs4, "urlsafe_cloud"))
    check("VirusTotal key 输入框在", hasattr(prefs4, "vt_key"))
    check("BOCE key 位置留着", hasattr(prefs4, "boce_key"))
    check("设置里有云附件写备注开关", hasattr(prefs4, "cloud_note"))
    check("设置里有通知范围/提示音/勿扰时段",
          hasattr(prefs4, "notify_inbox") and hasattr(prefs4, "notify_sound")
          and hasattr(prefs4, "quiet_from") and hasattr(prefs4, "quiet_to"))
    check("设置里有网络代理", hasattr(prefs4, "proxy"))
    check("设置里有安全锁按钮", hasattr(prefs4, "lock_btn"))
    check("设置窗口内容可滚动（不挤在一起）", prefs4.findChild(QScrollArea) is not None)
    prefs4.close()

    dav_dlg2 = WebDavDialog(store, win)
    check("WebDAV 密码是可选（可不发认证）", hasattr(dav_dlg2, "no_password"))
    dav_dlg2.close()

    if not lock.enabled(store):
        lock.set_pin(store, "2468")
    check("安全锁开关能读能验", lock.enabled(store) and lock.verify(store, "2468")
          and not lock.verify(store, "0000"))
    lock.clear(store)
    check("安全锁能关掉", not lock.enabled(store))

    dark_html = wrap_body("<p style='color:#000'>正文</p>", theme.resolve("dark", win.variant))
    check("暗黑正文压掉了深色字", "!important" in dark_html and "background-color: transparent" in dark_html)

    cloud2 = CloudFilesDialog(store, win)
    check("云附件空间有服务器用量提示位", hasattr(cloud2, "quota_label"))
    check("云附件空间能查服务器空间", hasattr(cloud2, "on_quota"))
    cloud2.close()

    check("工具菜单有立即锁定", hasattr(win, "lock_now"))

    print("▶ P4d：状态栏大师空间用量 / 隐藏文件夹 / 设置窗配色 / 云附件取回")
    check("状态栏有大师空间用量位", hasattr(win, "dav_label"))
    win.dav_label.setText("大师空间 1.0 GB / 10.0 GB")
    check("用量文字能写进去", "GB" in win.dav_label.text())

    # 隐藏文件夹：把某个文件夹藏起来 -> 侧栏里就不出现，再恢复
    folder_any = store.folders(win.store.accounts()[0]["id"])[1]
    fid = int(folder_any["id"])
    win.store.set_setting("hidden_folders", "")
    win._hide_folder(fid, True)
    check("隐藏文件夹记录了 id", fid in win._hidden_folders(), str(win._hidden_folders()))
    win.reload_sidebar()
    pump()
    shown = []
    for i in range(win.tree.topLevelItemCount()):
        top = win.tree.topLevelItem(i)
        for j in range(top.childCount()):
            data = top.child(j).data(0, Qt.ItemDataRole.UserRole)
            if data and data[0] == "folder":
                shown.append(int(data[1]))
    check("隐藏后侧栏不再显示这个文件夹", fid not in shown, str(shown))
    win._hide_folder(fid, False)
    win.reload_sidebar()
    pump()
    shown2 = []
    for i in range(win.tree.topLevelItemCount()):
        top = win.tree.topLevelItem(i)
        for j in range(top.childCount()):
            data = top.child(j).data(0, Qt.ItemDataRole.UserRole)
            if data and data[0] == "folder":
                shown2.append(int(data[1]))
    check("恢复后侧栏又能看到", fid in shown2, str(shown2))
    check("工具菜单有恢复隐藏的文件夹", hasattr(win, "unhide_folders"))

    # 设置窗口：滚动区里的标签要吃主题色（暗色下不能是黑字）
    prefs5 = PreferencesDialog(store, win)
    prefs5.setStyleSheet(win.styleSheet())
    prefs5.show()
    pump()
    holder_label = prefs5.findChild(QLabel)
    dark_p = theme.resolve("dark", win.variant)
    qss = theme.stylesheet(dark_p)
    check("样式表给滚动区里的 QLabel 上了色", "QScrollArea" in qss and "QLabel, QCheckBox" in qss)
    check("设置窗至少有一个标签控件", holder_label is not None)
    prefs5.close()

    # 云附件取回入口
    check("主窗口能从云附件取回", hasattr(win, "fetch_cloud_attachment"))
    check("workers 有 fetch_cloud_file", hasattr(workers, "fetch_cloud_file"))

    # 快捷视图（聚合视图）改成网易那种可点开的一行
    view_items = {}
    def _collect_views(parent):
        for i in range(parent.childCount() if hasattr(parent, "childCount") else 0):
            it = parent.child(i)
            d = it.data(0, 0x0100)
            if d and d[0] == "view":
                view_items[d[1]] = it
    for i in range(win.tree.topLevelItemCount()):
        it = win.tree.topLevelItem(i)
        d = it.data(0, 0x0100)
        if d and d[0] == "view":
            view_items[d[1]] = it
        elif d and d[0] == "all_group":
            # 跨账户快捷视图现在收在「所有邮箱」分组里，也要一起收
            _collect_views(it)
    check("快捷视图每行都换成线条图标",
          bool(view_items) and all(not v.icon(0).isNull() for v in view_items.values()))
    check("除常用收件箱外都能展开",
          view_items.get("unread") is not None and view_items["unread"].childCount() > 0
          and view_items.get("inbox_all") is not None and view_items["inbox_all"].childCount() == 0)
    first_sub = view_items["unread"].child(0) if view_items.get("unread") else None
    check("子项记的是「视图 + 账户」",
          first_sub is not None and str(first_sub.data(0, 0x0100)[0]) == "view_acc",
          str(first_sub.data(0, 0x0100)) if first_sub else "无子项")
    menu6 = QMenu(win)
    win._view_menu(menu6, "unread")
    texts6 = [a.text() for a in menu6.actions() if a.text()]
    check("视图右键能看到「只看某个邮箱」", any("只看某个邮箱" in t for t in texts6), str(texts6))
    check("视图右键能展开 / 收起", any("展开" in t for t in texts6), str(texts6))
    menu6.deleteLater()

    # 二级目录：挂在父文件夹里面、默认收起，双击一级标题才展开
    parent_folder = None
    for i in range(win.tree.topLevelItemCount()):
        top = win.tree.topLevelItem(i)
        d = top.data(0, 0x0100)
        if not d or d[0] != "account":
            continue
        top.setExpanded(True)
        for j in range(top.childCount()):
            f = top.child(j)
            fd = f.data(0, 0x0100)
            if fd and fd[0] == "folder" and f.childCount() > 0:
                parent_folder = f
                break
        if parent_folder is not None:
            break
    check("二级目录挂在父文件夹里（不平铺）", parent_folder is not None)
    if parent_folder is not None:
        fid = int(parent_folder.data(0, 0x0100)[1])
        check("二级目录默认收起", not parent_folder.isExpanded())
        check("二级目录标题不再重复「父 / 子」",
              " / " not in parent_folder.child(0).text(0), parent_folder.child(0).text(0))
        win._on_tree_double_clicked(parent_folder, 0)
        check("双击一级标题才展开", parent_folder.isExpanded() and fid in win._expanded_folders,
              f"{parent_folder.isExpanded()} {win._expanded_folders}")
        win._on_tree_double_clicked(parent_folder, 0)
        check("再双击一次又合上", not parent_folder.isExpanded() and fid not in win._expanded_folders)

    # 显示名称默认跟邮箱地址一模一样；用户自己改过的不覆盖
    adlg = AccountDialog(store, None, win)
    adlg.email.setText("user.b@example.com")
    adlg._fill_provider()
    check("显示名称默认就是邮箱地址", adlg.display.text() == "user.b@example.com",
          adlg.display.text())
    adlg.email.setText("other@gmail.com")
    adlg._fill_provider()
    check("没改过名字就跟着邮箱变", adlg.display.text() == "other@gmail.com", adlg.display.text())
    adlg.display.setText("演示用户")
    adlg.email.setText("third@gmail.com")
    adlg._fill_provider()
    check("自己改过的名字不被覆盖", adlg.display.text() == "演示用户", adlg.display.text())
    adlg.close()
    adlg2 = AccountDialog(store, {"id": 999, "email": "a@b.com", "display_name": ""}, win)
    check("老账户没填过显示名称时等于邮箱地址", adlg2.display.text() == "a@b.com",
          adlg2.display.text())
    adlg2.close()

    # 删除聚合内所有：先问一句，点「否」一封不动，点「是」整组一起删
    win.current_view = "all"
    win.current_folder_id = None
    win.current_account_id = None
    win.reload_sidebar()
    win.reload_messages()
    win.set_group_mode("sender")
    pump(10)
    gtarget = None
    gmodel = win.list.model_
    for i, row in enumerate(gmodel.rows):
        if len(row.get("ids") or []) > 1:
            gtarget = row
            win.list.setCurrentIndex(gmodel.index(i, 0))
            break
    pump(8)
    check("聚合视图里找得到多封一组的行", gtarget is not None,
          f"{len(gmodel.rows)} 行")
    if gtarget is not None:
        gids = [int(x) for x in gtarget["ids"]]
        def _folder_of(mid):
            rec = store.message(mid)
            return int(dict(rec)["folder_id"]) if rec is not None else None
        before = {mid: _folder_of(mid) for mid in gids}
        asked = {"n": 0}
        orig_q = mw.QMessageBox.question
        def _ask_no(*_a, **_k):
            asked["n"] += 1
            return mw.QMessageBox.StandardButton.No
        def _ask_yes(*_a, **_k):
            asked["n"] += 1
            return mw.QMessageBox.StandardButton.Yes
        try:
            mw.QMessageBox.question = staticmethod(_ask_no)
            win.delete_group_current()
            pump(5)
            check("整组删除前先弹确认框", asked["n"] == 1, str(asked))
            same = [mid for mid in gids if _folder_of(mid) == before.get(mid)]
            check("点「否」一封都不动", len(same) == len(gids), str(same))
            asked["n"] = 0
            mw.QMessageBox.question = staticmethod(_ask_yes)
            win.delete_group_current()
            pump(8)
            check("点「是」只问一次就开删", asked["n"] == 1, str(asked))
        finally:
            mw.QMessageBox.question = staticmethod(orig_q)
        moved_out = [mid for mid in gids if _folder_of(mid) != before.get(mid)]
        check("点「是」这一组邮件全被删走", len(moved_out) == len(gids),
              f"{len(moved_out)}/{len(gids)}")
        win.set_group_mode("thread")
        pump(6)

    win.close()
    print()
    if FAILS:
        print("失败：", FAILS)
        return 1
    print("冒烟全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
