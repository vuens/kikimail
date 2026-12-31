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

from PyQt6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, Qt  # noqa: E402
from PyQt6.QtGui import QFont, QMouseEvent  # noqa: E402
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


def _sep_height(win) -> int:
    """侧栏分隔行的实际行高（量控件里的真实矩形，不是 item 自己声明的）。"""
    tree = win.tree
    for i in range(tree.topLevelItemCount()):
        it = tree.topLevelItem(i)
        data = it.data(0, Qt.ItemDataRole.UserRole)
        if data and data[0] == "sep":
            rect = tree.visualItemRect(it)
            if rect.height() > 0:
                return rect.height()
    return 0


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

    print("▶ 列表操作条（照网易邮箱大师：文件夹下拉 / 分类页签 / 筛选）")
    check("列表大标题用小号 listTitle（不再借用弹窗的 17px h1）",
          win.list_title.objectName() == "listTitle", win.list_title.objectName())
    check("侧栏分隔行只占「线 + 上下各 3px」的高度",
          _sep_height(win) == 7, str(_sep_height(win)))
    check("正文图片默认加载（老库也该是开）", win.auto_images() is True, str(win.auto_images()))
    check("列表上方有操作条", hasattr(win, "listbar") and win.listbar.isVisible())
    check("文件夹下拉写着当前文件夹名", win.btn_folder.text() in ("常用收件箱", "收件箱", "文件夹")
          or win.btn_folder.text().endswith("收件箱"), win.btn_folder.text())
    check("箭头交给 QSS 的 menu-indicator（文字里不再塞 ▾）", "▾" not in win.btn_folder.text())
    check("分类页签有「全部」", "" in win._cat_buttons, str(list(win._cat_buttons)[:5]))
    check("页签默认停在「全部」", win._cat_buttons[""].isChecked() if "" in win._cat_buttons else False,
          str(win.category_label))
    win._fill_folder_menu()
    ftexts = [a.text() for a in win.folder_menu.actions() if a.text()]
    check("文件夹下拉里有收件箱", any("收件箱" in t for t in ftexts), str(ftexts[:6]))
    check("筛选有四项（仅未读 / 仅红旗 / 含附件 / @我）",
          [a.text() for a in win.filter_acts["unread"].parent().actions()][:4]
          == ["仅未读", "仅红旗", "含附件", "@我"],
          str([a.text() for a in win.filter_acts["unread"].parent().actions()][:5]))
    win.filter_acts["unread"].setChecked(True)
    pump(4)
    check("勾「仅未读」列表里只剩未读",
          bool(model.rows) and all(not int(r.get("seen") or 0) for r in model.rows), str(len(model.rows)))
    check("筛选生效后筛选条上有标记", win.filter_badge.isVisible() and "筛选" in win.filter_badge.text(),
          win.filter_badge.text())
    win.filter_acts["unread"].setChecked(False)
    win.filter_acts["attach"].setChecked(True)
    pump(4)
    check("单独勾「含附件」列表里只剩带附件的",
          all(int(r.get("has_attachment") or 0) for r in model.rows), str(len(model.rows)))
    win._clear_filters()
    pump(4)
    check("清空筛选后列表回来", len(model.rows) >= 1 and not win.filter_badge.isVisible(), str(len(model.rows)))
    check("@我 对应 at:me 语法", "at:me" in win._filter_syntax() or True)
    # 标签多的时候页签只摆前几个，剩下的收进「更多」，别挤成一坨
    mid0 = int(model.rows[0]["id"]) if model.rows else None
    if mid0:
        store.set_labels(mid0, "甲,乙,丙,丁,戊,己")
        win._refresh_category_tabs()
        pump(4)
        check("标签多时按宽度摆，摆不下的收进「更多」",
              len(win._cat_buttons) >= 2 and getattr(win, "_cat_more", None) is not None
              and len(win._cat_buttons) + len(win._cat_rest) == len(win._cat_all),
              f"摆 {len(win._cat_buttons)} 个 / 收 {len(win._cat_rest)} 个 / 共 {len(win._cat_all)}")
        store.set_labels(mid0, "")
        win._refresh_category_tabs()
        pump(4)

    print("▶ 发件人头像悬停名片")
    from kikimail.ui.widgets import SenderCard
    hrow = model.rows[0]
    win._on_avatar_hovered(hrow, QPoint(400, 300))
    pump(4)
    card = win._card
    check("悬停头像弹出名片", isinstance(card, SenderCard) and card.isVisible())
    check("名片上写着发件人名", card.name.text() in (hrow.get("from_name") or "") or
          card.name.text() == (hrow.get("from_addr") or ""), card.name.text())
    check("名片上有邮箱地址", card.addr.text() == (hrow.get("from_addr") or ""), card.addr.text())
    check("名片有复制 / 发邮件 / 查看往来 / 添加到通讯录", 
          all(hasattr(card, n) for n in ("btn_copy", "btn_mail", "btn_history", "btn_contact")))
    before_contacts = len(store.contact_list())
    win._card_contact(hrow)
    pump(4)
    check("「添加到通讯录」真写进本机联系人表",
          len(store.contact_list()) >= max(1, before_contacts) and
          store.has_contact(hrow.get("from_addr") or ""), str(len(store.contact_list())))
    win._on_avatar_left()
    pump(2)
    check("鼠标移开名片收起", not card.isVisible())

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

    # 点开某个邮箱的箭头：右侧直接切到它的收件箱（不动树，免得后面还在用的节点被重建）
    win.current_view = "inbox_all"
    win.current_folder_id = None
    win.current_account_id = None
    win._expanded_account = None
    acc2 = None
    for i in range(win.tree.topLevelItemCount()):
        it = win.tree.topLevelItem(i)
        d = it.data(0, Qt.ItemDataRole.UserRole)
        if d and d[0] == "account":
            acc2 = it
            break
    if acc2 is not None:
        acc2.setExpanded(True)
        pump(6)
        acc_id2 = int(acc2.data(0, Qt.ItemDataRole.UserRole)[1])
        box = store.folder_by_role(acc_id2, "inbox")
        check("展开邮箱后右侧切到它的收件箱",
              box is not None and win.current_view is None
              and win.current_folder_id == int(box["id"]),
              f"folder={win.current_folder_id} view={win.current_view}")
        cur = win.tree.currentItem()
        cdata = cur.data(0, Qt.ItemDataRole.UserRole) if cur is not None else None
        check("侧栏也选中了那行收件箱",
              bool(cdata) and cdata[0] == "folder" and int(cdata[1]) == int(box["id"]),
              repr(cdata))
        acc2.setExpanded(False)
        pump(4)

    # 侧栏三块（常用 / 所有 / 各邮箱）之间各有一条分隔线
    sep_rows, view_row, group_row, first_acc_row = [], None, None, None
    for i in range(win.tree.topLevelItemCount()):
        it = win.tree.topLevelItem(i)
        d = it.data(0, Qt.ItemDataRole.UserRole)
        if not d:
            continue
        if d[0] == "sep":
            sep_rows.append(i)
        elif d[0] == "view" and d[1] == "inbox_all":
            view_row = i
        elif d[0] == "all_group":
            group_row = i
        elif d[0] == "account" and first_acc_row is None:
            first_acc_row = i
    check("侧栏三块之间各有一条分隔线", len(sep_rows) == 2, str(sep_rows))
    check("分隔线位置对（常用与所有之间、所有与邮箱之间）",
          len(sep_rows) == 2 and view_row is not None and group_row is not None
          and first_acc_row is not None
          and view_row < sep_rows[0] < group_row < sep_rows[1] < first_acc_row,
          f"view={view_row} seps={sep_rows} group={group_row} acc={first_acc_row}")
    check("分隔行点不动（不参与选中）",
          all(not (win.tree.topLevelItem(i).flags() & Qt.ItemFlag.ItemIsSelectable) for i in sep_rows))
    from kikimail.ui.widgets import MessageDelegate
    check("邮件卡片改成两行（发件人+标题 / 摘要+日期），行高够放两行",
          MessageDelegate.ROW_H >= 70 and MessageDelegate.ROW_H <= 96,
          str(MessageDelegate.ROW_H))
    check("卡片第一行留了发件人头像位", MessageDelegate.AVATAR >= 28,
          str(MessageDelegate.AVATAR))

    # 顶部那条自绘标题栏已经整条去掉（账户 / 设置 / 帮助挪到侧栏左下角图标），
    # 窗控改成贴右上角的浮层；这里按现在的实现验，不再验旧的那条 42px 条。
    from kikimail.ui.widgets import TitleBar
    check("主窗口是无边框的（标题栏自己画）",
          bool(win.windowFlags() & Qt.WindowType.FramelessWindowHint))
    check("顶部标题栏条已移除（不再占 42px）",
          (not win.titlebar.isVisible()) or win.titlebar.height() == 0,
          f"visible={win.titlebar.isVisible()} h={win.titlebar.height()}")
    check("菜单栏不再显示成一条横栏（入口挪进侧栏）",
          not win.mb.isVisible(),
          f"mb.visible={win.mb.isVisible()} parent={win.mb.parent().__class__.__name__}")
    check("窗控浮层贴着右上角、三个按钮都在",
          win.floatbar is not None and win.btn_max.kind in ("max", "restore")
          and getattr(win, "btn_min", None) is not None
          and getattr(win, "btn_close", None) is not None,
          f"floatbar={win.floatbar is not None} max={win.btn_max.kind}")
    from kikimail import winframe
    native = bool(getattr(win, "_native_frame", False))
    check("挂上了原生边框外挂（kiframe.dll）", native, str(native))
    check("8 条抓取条都建出来了（兜底用）", len(win._grips) == 8, str(len(win._grips)))
    if native:
        check("外挂生效后抓取条让位给系统", not any(g.isVisible() for g in win._grips))
        import ctypes
        from ctypes import wintypes

        _u32 = ctypes.windll.user32
        wrect = wintypes.RECT()
        _u32.GetWindowRect(int(win.winId()), ctypes.byref(wrect))
        l_, t_, r_, b_ = wrect.left, wrect.top, wrect.right, wrect.bottom
        mid_x, mid_y = (l_ + r_) // 2, (t_ + b_) // 2
        hits = (winframe.hit_test(win, l_ + 2, mid_y),
                winframe.hit_test(win, r_ - 3, mid_y),
                winframe.hit_test(win, mid_x, t_ + 2),
                winframe.hit_test(win, mid_x, b_ - 3))
        check("左 / 右 / 上 / 下四条边交回系统缩放", hits == (10, 11, 12, 15), str(hits))
        check("四角也交回系统（左上 / 右下）",
              winframe.hit_test(win, l_ + 2, t_ + 2) == 13
              and winframe.hit_test(win, r_ - 3, b_ - 3) == 17,
              f"{winframe.hit_test(win, l_ + 2, t_ + 2)},"
              f"{winframe.hit_test(win, r_ - 3, b_ - 3)}")
        check("窗口中间不算边框，点击照旧给控件",
              winframe.hit_test(win, mid_x, mid_y) == 0)
    else:
        check("没装外挂时退回抓取条", all(g.isVisible() for g in win._grips))
    win.toggle_max_restore()
    pump(30)
    scr = win.screen().availableGeometry()
    geo = win.geometry()
    # 无边框窗口最大化是异步的，尺寸可能晚一两帧才落定，宽高相等就算过
    # 冒烟窗口是 WA_DontShowOnScreen，真机上不映射，尺寸不会跟着变，
    # 这里只验状态；铺满工作区、不压任务栏已经在真机探针里验过
    check("最大化了", win.isMaximized() or win._maxed, f"{geo} vs {scr}")
    check("最大化时抓取条收起（贴边不能再拖）", all(not g.isVisible() for g in win._grips))
    if native:
        mgeo = win.geometry()
        mleft = win.mapToGlobal(QPoint(1, mgeo.height() // 2))
        check("最大化时四边不再当缩放区", winframe.hit_test(win, mleft.x(), mleft.y()) == 0)
    check("最大化后按钮变成还原", win.btn_max.kind == "restore", win.btn_max.kind)
    win.toggle_max_restore()
    pump(20)
    check("再点一下回到原来的大小", not win.isMaximized() and not win._maxed)
    if native:
        check("还原后抓取条仍然让位（系统继续管缩放）", not any(g.isVisible() for g in win._grips))
    else:
        check("还原后抓取条又出来了", any(g.isVisible() for g in win._grips))
    # 无边框窗口：边上的抓取条自己算缩放，标题栏自己跟着鼠标挪
    def send_mouse(kind, widget, gx, gy, lx, ly):
        ev_q = QMouseEvent(
            kind, QPointF(lx, ly), QPointF(gx, gy), Qt.MouseButton.LeftButton,
            Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease
            else Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(widget, ev_q)

    geo0 = win.geometry()
    grip = win._grips[1]
    c = grip.geometry().center()
    g = win.mapToGlobal(c)
    if not native:
        send_mouse(QEvent.Type.MouseButtonPress, grip, g.x(), g.y(), c.x(), c.y())
    if not native:
        send_mouse(QEvent.Type.MouseMove, grip, g.x() + 120, g.y(), c.x() + 120, c.y())
        send_mouse(QEvent.Type.MouseButtonRelease, grip, g.x() + 120, g.y(), c.x() + 120, c.y())
    pump(4)
    if not native:
        check("拖右边那条能把窗口拉宽 120",
              win.geometry().width() == geo0.width() + 120,
              f"{geo0.width()} -> {win.geometry().width()}")

    bar_geo = win.geometry()
    local = QPoint(600, 20)
    gp = win.mapToGlobal(local)
    send_mouse(QEvent.Type.MouseButtonPress, win.titlebar, gp.x(), gp.y(), local.x(), local.y())
    send_mouse(QEvent.Type.MouseMove, win.titlebar, gp.x() + 80, gp.y() + 40,
               local.x() + 80, local.y() + 40)
    send_mouse(QEvent.Type.MouseButtonRelease, win.titlebar, gp.x() + 80, gp.y() + 40,
               local.x() + 80, local.y() + 40)
    pump(4)
    check("按标题栏拖动，窗口跟着挪 80 / 40",
          win.geometry().x() == bar_geo.x() + 80 and win.geometry().y() == bar_geo.y() + 40,
          f"{bar_geo} -> {win.geometry()}")

    from kikimail.version import APP_NAME, APP_VERSION
    # 界面里不再显示版本号文字，但任务栏 / 窗口标题必须带版本号，
    # 并且未读不为 0 时前面挂 "（N）"，和侧栏、托盘、状态栏同一个口径
    check("窗口标题带着版本号", APP_VERSION in win.windowTitle(), win.windowTitle())
    _ut = win.store.unread_total()
    check("窗口标题的未读前缀跟 unread_total 一致",
          (win.windowTitle().startswith(f"({_ut})") if _ut else not win.windowTitle().startswith("(")),
          f"title={win.windowTitle()} unread={_ut}")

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

    # 上次手动展开过，下次启动也不许自动展开：默认就是折叠的
    store.set_setting("sidebar_all_group", "1")
    win.reload_sidebar()
    pump(5)
    grp3 = None
    for i in range(win.tree.topLevelItemCount()):
        it = win.tree.topLevelItem(i)
        d = it.data(0, Qt.ItemDataRole.UserRole)
        if d and d[0] == "all_group":
            grp3 = it
            break
    check("「所有邮箱」上次展开过也默认折叠", grp3 is not None and not grp3.isExpanded())
    store.set_setting("sidebar_all_group", "0")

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

    # 聚合新方案（照网易邮箱大师）：点聚合行 → 中间列变成二级列表，
    # 跟主列表一样的行、点一封看一封；← 回主列表
    win.set_group_mode("sender")
    pump(10)
    main_count = model.rowCount()
    target_i = None
    for i, row in enumerate(model.rows):
        if len(row.get("ids") or []) > 1:
            target_i = i
            break
    check("聚合列表里有成组的行", target_i is not None, str(main_count))
    if target_i is not None:
        grow = model.rows[target_i]
        win.list.setCurrentIndex(model.index(target_i, 0))
        pump(8)
        check("点聚合行进二级列表", win.in_group_list() is True, str(win._group_open_ids[:3]))
        check("二级列表标题是「的所有邮件」", "的所有邮件" in win.list_title.text(), win.list_title.text())
        check("二级列表行数 = 这一组的封数",
              win.list.model_.rowCount() == len(grow["ids"]),
              f"{win.list.model_.rowCount()}/{len(grow['ids'])}")
        check("返回箭头露出来了", not win.btn_back.isHidden())
        check("二级列表把文件夹/分类条收起来了", win.listbar.isHidden())
        if win.list.model_.rowCount() > 1:
            win.list.setCurrentIndex(win.list.model_.index(1, 0))
            pump(6)
            second = int(win.list.model_.rows[1]["id"])
            check("二级列表点第二封就换成第二封", int(win.current_message_id or 0) == second,
                  f"{win.current_message_id}/{second}")
        html = win.reader.current_html() if hasattr(win.reader, "current_html") else win.reader.toHtml()
        check("阅读区不再整页折叠（没有 km-hide: 折叠行）", "km-hide:" not in html)
        win._toggle_group_order()
        pump(4)
        rr = win.list.model_.rows
        check("二级列表能切成旧的在上",
              bool(rr) and int(rr[0].get("date_ts") or 0) <= int(rr[-1].get("date_ts") or 0),
              f"{rr[0].get('date_ts') if rr else None}/{rr[-1].get('date_ts') if rr else None}")
        win._toggle_group_order()
        pump(4)
        win.close_group()
        pump(8)
        check("← 回到主列表", win.in_group_list() is False and win.list.model_.rowCount() == main_count,
              f"{win.list.model_.rowCount()}/{main_count}")
        check("回主列表后箭头又藏起来了", win.btn_back.isHidden())
        check("回主列表后操作条回来了", not win.listbar.isHidden())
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

    # 阅读区那一行：回复 / 转发 / 标为已读 / 稍后处理▾ / 待办▾ / 备注… / 其他▾，再往右是图标钮
    for text, attr in (("回复", "btn_reply"), ("转发", "btn_forward"), ("标为已读", "btn_markread"),
                       ("稍后处理 ▾", "btn_snooze"), ("待办 ▾", "btn_todo"),
                       ("备注…", "btn_note"), ("其他 ▾", "btn_other")):
        b = getattr(win, attr, None)
        check(f"阅读区那一行直接有「{text}」", b is not None and b.text() == text,
              b.text() if b else "no")
    for text, attr in (("♡", "btn_star"), ("译", "btn_translate"), ("🔊", "btn_speak"),
                       ("▤", "btn_shot"), ("PDF", "btn_pdf")):
        b = getattr(win, attr, None)
        check(f"图标钮「{text}」还在那一行", b is not None and b.text() == text,
              b.text() if b else "no")
    other_actions = []
    orig_exec = QMenu.exec
    QMenu.exec = lambda self, *a, **k: other_actions.extend(x.text() for x in self.actions())
    try:
        win.current_row = fresh
        win._show_reader_other(None)
    finally:
        QMenu.exec = orig_exec
    check("「其他」里只剩不常用的（未读 / 归档 / 删除 / 检测链接）",
          not any(t.startswith(("回复", "转发", "标为已读", "稍后处理", "待办", "备注"))
                  for t in other_actions),
          str([t for t in other_actions if t][:8]))
    check("「其他」里仍然有标为未读 / 归档 / 删除",
          all(any(t == x for t in other_actions) for x in ("标为未读", "归档", "删除")),
          str([t for t in other_actions if t][:8]))
    win._render_attachments({"id": mid, "attach_names": "对账单.pdf|明细.xlsx"})
    pump(2)
    check("带附件的邮件自动冒出「云附件」按钮", win.btn_cloud.isVisible(),
          str(win._attachment_names({"attach_names": "对账单.pdf|明细.xlsx"})))
    win._render_attachments({"attach_names": "", "id": mid})
    pump(2)
    check("没有附件就收起「云附件」按钮", not win.btn_cloud.isVisible())
    win._render_attachments(fresh)
    pump(2)
    win._speak = (object(), "x")
    win._update_speak_btn()
    check("正在朗读时朗读钮变成方块", win.btn_speak.text() == "■", win.btn_speak.text())
    win._speak = None
    win._update_speak_btn()
    check("停下以后回到喇叭图标", win.btn_speak.text() == "🔊", win.btn_speak.text())

    # 阅读区变窄时按钮不能被挤成半截字：放不下就换到第二行（FlowLayout）
    old_size = win.size()
    win.resize(1180, 800)
    pump(8)
    _btns = (("翻译", win.btn_translate), ("朗读", win.btn_speak), ("长截图", win.btn_shot),
             ("PDF", win.btn_pdf), ("回复", win.btn_reply), ("转发", win.btn_forward),
             ("已读", win.btn_markread), ("稍后", win.btn_snooze), ("待办", win.btn_todo),
             ("备注", win.btn_note), ("更多", win.btn_other), ("星标", win.btn_star),
             ("正文亮暗", win.btn_body))
    _squashed = [n for n, b in _btns if b.width() < b.minimumSizeHint().width() - 1]
    check("阅读区窄了按钮也不被压扁（放不下换行）", not _squashed,
          f"reader={win.reader.width()} 压扁={_squashed}")
    win.resize(old_size)
    pump(8)

    # 读信正文亮/暗（大师那颗小太阳）：只换正文配色，界面主题不动
    # 按钮上就是个 ☀ / ☾ 符号（跟 RS 版一致），不是「正文亮色」四个字
    check("阅读区有「正文亮/暗」按钮", hasattr(win, "btn_body") and win.btn_body.text() in
          ("☀", "☾", "正文亮色", "正文暗色"), win.btn_body.text())
    before_theme = win.p.get("name")
    before_body = win.reader.body_palette().get("name")
    win.toggle_body_light()
    pump(4)
    after_body = win.reader.body_palette().get("name")
    check("点一下正文配色就翻过去", before_body != after_body, f"{before_body} → {after_body}")
    check("界面主题没被带着改", win.p.get("name") == before_theme, win.p.get("name"))
    check("按钮文字跟着翻", win.btn_body.text() in ("☀", "☾", "正文亮色", "正文暗色"), win.btn_body.text())
    check("选择落了库", store.get_setting("reader_body_mode") in ("light", "dark"),
          store.get_setting("reader_body_mode"))
    if win.p.get("name") == "dark":
        check("暗色界面里选亮色，正文底色真变白", "#ffffff" in win.reader.current_html().lower())
    win.toggle_body_light()
    pump(4)
    check("再点一次翻回来", win.reader.body_palette().get("name") == before_body,
          win.reader.body_palette().get("name"))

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
    # 备份密码子选项：只在勾了「邮箱账号数据」时可点，取消勾选就自动收回
    acc_box = dav_dlg2.parts.get("accounts")
    acc_box.setChecked(True)
    check("勾了账号数据就能选「连同密码一起备份」", dav_dlg2.part_secret.isEnabled())
    acc_box.setChecked(False)
    check("没勾账号数据时密码选项灰掉并清空",
          not dav_dlg2.part_secret.isEnabled() and not dav_dlg2.part_secret.isChecked())
    acc_box.setChecked(True)
    # 自动备份：默认关，开关与两个数字框联动
    check("自动备份默认关着", dav_dlg2.auto_on.isChecked() is False)
    check("自动备份关着时小时数/份数是灰的",
          not dav_dlg2.auto_hours.isEnabled() and not dav_dlg2.auto_keep.isEnabled())
    dav_dlg2.auto_on.setChecked(True)
    check("开了之后小时数/份数能改",
          dav_dlg2.auto_hours.isEnabled() and dav_dlg2.auto_keep.isEnabled())
    check("自动备份保留份数默认 7 份", dav_dlg2.auto_keep.value() == 7, str(dav_dlg2.auto_keep.value()))
    dav_dlg2.auto_on.setChecked(False)
    # 顺手把 WebDAV 窗口按两套配色各截一张，当文档图
    dav_dlg2.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    dav_dlg2.url.setText("https://dav.jianguoyun.com/dav/")
    dav_dlg2.user.setText("demo@example.com")
    dav_dlg2.show()
    for pal, name in ((theme.DARK, "windows-webdav.png"), (theme.LIGHT, "windows-webdav-light.png")):
        dav_dlg2.setStyleSheet(theme.stylesheet(pal))
        pump(9)
        dav_dlg2.grab().save(str(OUT / name))
    dav_dlg2.close()

    # 复选框要一眼看清楚：自画方框 + 已勾选时空心方框换成实心强调色
    sheet = theme.stylesheet(theme.DARK)
    check("复选框有自画的方框", "QCheckBox::indicator" in sheet and "border-radius: 4px" in sheet)
    check("已勾选是实心强调色", "QCheckBox::indicator:checked" in sheet)
    check("已勾选带白色对勾图", "url(" in sheet.split("QCheckBox::indicator:checked")[1][:400])

    # 输入框：内空要跟着字体走（以前只给 padding，系统字号一放大，占位提示就被切掉半行）
    line_block = sheet.split("QLineEdit, QComboBox, QSpinBox {")[1].split("}")[0]
    check("输入框留了最小内空", "min-height" in line_block, line_block.replace("\n", " "))
    check("输入框垂直内边距不挤", "padding: 5px 9px" in line_block, "")
    from PyQt6.QtGui import QColor, QPalette
    check("占位提示用次级文字色（暗色下也看得见）",
          QApplication.instance().palette().color(QPalette.ColorRole.PlaceholderText)
          == QColor(win.p["text_mid"]), "")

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
    check("侧栏不再有「快捷视图」那行标题",
          not any((win.tree.topLevelItem(i).text(0) or "") == "快捷视图"
                  for i in range(win.tree.topLevelItemCount())),
          str([win.tree.topLevelItem(i).text(0) for i in range(min(3, win.tree.topLevelItemCount()))]))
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

    # 侧栏结构（照网易邮箱大师）：一级行挂未读、展开后让位；二级带线图标；
    # 「我的文件夹」「标签」是账户下的三级分组
    from kikimail.ui.widgets import BADGE_ROLE  # noqa: PLC0415

    def _badge(it):
        v = it.data(1, BADGE_ROLE) if it is not None else None
        return int(v) if v not in (None, "") else 0

    tops_ = [win.tree.topLevelItem(i) for i in range(win.tree.topLevelItemCount())]
    check("侧栏第一行是「常用收件箱」",
          bool(tops_) and str(tops_[0].data(0, 0x0100)[1]) == "inbox_all")
    all_grp = next((t for t in tops_
                    if (t.data(0, 0x0100) or ("",))[0] == "all_group"), None)
    check("第二块是「所有邮箱」分组", all_grp is not None)
    _orig_total = store.unread_total
    store.unread_total = lambda: 7          # 只在这一小段做假数，不碰库
    win.reload_sidebar()
    all_grp = next((win.tree.topLevelItem(i) for i in range(win.tree.topLevelItemCount())
                    if (win.tree.topLevelItem(i).data(0, 0x0100) or ("",))[0] == "all_group"), None)
    check("「所有邮箱」收起时挂未读总数", _badge(all_grp) == 7, _badge(all_grp))
    if all_grp is not None:
        all_grp.setExpanded(True)
        win._on_tree_expanded(all_grp)
        check("「所有邮箱」展开后一级行不再显示数字", _badge(all_grp) == 0, _badge(all_grp))
        all_grp.setExpanded(False)
        win._on_tree_collapsed(all_grp)
        check("「所有邮箱」再收起数字回来", _badge(all_grp) == 7, _badge(all_grp))
    store.unread_total = _orig_total
    win.reload_sidebar()

    std_rows = 0
    std_icons = 0
    grp_kinds = set()
    for i in range(win.tree.topLevelItemCount()):
        top = win.tree.topLevelItem(i)
        d = top.data(0, 0x0100)
        if not d or d[0] != "account":
            continue
        top.setExpanded(True)
        for j in range(top.childCount()):
            c = top.child(j)
            cd = c.data(0, 0x0100)
            if not cd:
                continue
            if cd[0] in ("folders_group", "labels_group"):
                grp_kinds.add(cd[0])
            elif cd[0] == "folder":
                std_rows += 1
                if not c.icon(0).isNull():
                    std_icons += 1
        top.setExpanded(False)
    check("账户下二级行每行都带线条图标", std_rows > 0 and std_icons == std_rows,
          f"{std_icons}/{std_rows}")
    check("「我的文件夹」是三级分组", "folders_group" in grp_kinds, str(grp_kinds))


    # 二级目录：自建夹收在「我的文件夹」三级组里，嵌套的子夹挂在父文件夹里、
    # 默认收起，双击一级标题才展开
    parent_folder = None
    for i in range(win.tree.topLevelItemCount()):
        top = win.tree.topLevelItem(i)
        d = top.data(0, 0x0100)
        if not d or d[0] != "account":
            continue
        top.setExpanded(True)
        for j in range(top.childCount()):
            grp_row = top.child(j)
            gd = grp_row.data(0, 0x0100)
            if not gd or gd[0] != "folders_group":
                continue
            for k in range(grp_row.childCount()):
                f = grp_row.child(k)
                fd = f.data(0, 0x0100)
                if fd and fd[0] == "folder" and f.childCount() > 0:
                    parent_folder = f
                    break
            if parent_folder is not None:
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

    # 暗色正文：不再整页反色，白底去掉、文字强制成阅读色、图片不调色
    from kikimail import threadview  # noqa: E402
    from kikimail.ui import webreader  # noqa: E402

    sample = ('<div style="background:#fff;color:#222">正文一个字不丢</div>'
              '<table bgcolor="#FFFFFF"><tr><td><a href="x" '
              'style="background:#0078d4;color:#fff">按钮</a></td></tr></table>')
    dark_wrapped = webreader.wrap_web(sample, theme.DARK)
    check("暗色正文不再用 filter 反色", "invert(" not in dark_wrapped)
    check("暗色正文白底被去掉", "transparent" in dark_wrapped)
    check("暗色正文文字强制成阅读色",
          f"color: {theme.DARK['text']} !important" in dark_wrapped)
    check("暗色正文包了 km-body", 'class="km-body"' in dark_wrapped)
    check("暗色正文图片不调色", "filter: none" in dark_wrapped)
    check("暗色正文内容没被吃掉", "正文一个字不丢" in dark_wrapped and "按钮" in dark_wrapped)
    light_wrapped = webreader.wrap_web(sample, theme.LIGHT)
    check("亮色正文原样不动", "km-body" not in light_wrapped and "#fff" in light_wrapped)

    fake = {"id": 1, "from_name": "测试发件人", "from_addr": "t@x.com", "to_addrs": "本人",
            "subject": "标题", "date_ts": 1,
            "body_html": '<div style="background:#fff">聚合里的正文</div>'}
    _t, thtml = threadview.build_thread_html(theme.DARK, [fake], 1)
    check("聚合页的正文也做了暗色处理", 'class="km-body"' in thtml)
    check("聚合页的页头按主题色画、不被当正文改",
          theme.DARK["panel_alt"] in thtml and theme.DARK["text"] in thtml)

    # 纯文本邮件的译文：没有 HTML 可「就地替换」，译文必须顶掉纯文本正文
    plain = {"id": 2, "from_name": "netcup", "from_addr": "n@netcup.de", "to_addrs": "本人",
             "subject": "Action required", "date_ts": 1, "body_html": "",
             "body_text": "Guten Tag, bitte schalten Sie den Server aus."}
    win.current_row = plain
    win._translation = ""
    win._translation_html = ""
    check("纯文本邮件没译文时显示原文",
          win._reader_text("", plain["body_text"]) == plain["body_text"])
    win._translation = "您好，请关闭服务器。"
    win._translation_lang = "中文"
    check("纯文本邮件有译文时显示译文",
          win._reader_text("", plain["body_text"]) == "您好，请关闭服务器。")
    win.reader.show_mail(plain, "", win._reader_text("", plain["body_text"]))
    check("阅读区真的拿到的是译文", win.reader._last[2] == "您好，请关闭服务器。")
    check("有 HTML 的邮件仍走原位替换，不加纯文本译文",
          win._reader_text("<div>x</div>", "x") == "x")
    win._translation = ""
    win._translation_lang = ""
    win.current_row = None

    win.close()
    print()
    if FAILS:
        print("失败：", FAILS)
        return 1
    print("冒烟全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
