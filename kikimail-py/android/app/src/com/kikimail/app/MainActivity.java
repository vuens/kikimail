package com.kikimail.app;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Context;
import android.content.Intent;
import android.graphics.Color;
import android.os.Bundle;
import android.text.Editable;
import android.text.TextWatcher;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.BaseAdapter;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.HorizontalScrollView;
import android.widget.LinearLayout;
import android.widget.ListView;
import android.widget.ScrollView;
import android.widget.Spinner;
import android.widget.ArrayAdapter;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;

/** 主界面：聚合收件箱 + 账户/规则管理。 */
public class MainActivity extends Activity {

    private Db db;
    private ListView list;
    private EditText search;
    private TextView status;
    private LinearLayout chipRow;
    private final List<Db.Mail> rows = new ArrayList<>();
    private MailAdapter adapter;
    private String view = "pinned";
    private Long accountFilter = null;
    private boolean syncing = false;

    /** 跨账户的「常用收件箱」：只聚合 ★ 设为常用的账户的收件箱；没有常用账户时退回全部。 */
    private static final String VIEW_PINNED = "pinned";
    private static final String[] VIEW_KEYS = {"inbox", "unread", "flagged", "attach", "junk", "trash"};
    private static final String[] VIEW_LABELS = {"收件箱", "未读", "星标", "附件", "垃圾邮件", "已删除"};
    private static final String PREFS_UI = "kikimail_ui";
    /** 列表聚合方式：thread 同主题会话 / sender 同一发件人 / none 不聚合。 */
    private String groupMode = "thread";
    private static boolean askedNotifyPermission = false;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        Ui.prepare(this);
        super.onCreate(savedInstanceState);
        Ui.statusBar(this);
        db = App.I.db;
        groupMode = getSharedPreferences(PREFS_UI, MODE_PRIVATE).getString("mail_group", "thread");
        buildUi();
        reload();
        autoUpdateRulePacks();
        // 没账户时不再自动弹「添加账户」：切主题、回前台会 recreate，一弹就是好多次
        if (!db.accounts().isEmpty()) {
            syncAll(false);
        } else if (status != null) {
            status.setText("还没有邮箱账户，点右上角「账户」添加");
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        App.foreground = true;
        Notifier.clear(this);
        if (!askedNotifyPermission) {
            askedNotifyPermission = true;
            Notifier.askPermission(this);
        }
        // 跟随系统：系统切换深色后回来要跟着变
        if (Ui.resolveDark(this) != Ui.isDark()) {
            recreate();
            return;
        }
        reload();
    }

    @Override
    protected void onPause() {
        super.onPause();
        App.foreground = false;
    }

    // ------------------------------------------------------------ 界面
    private void buildUi() {
        LinearLayout root = Ui.column(this);
        root.setBackgroundColor(Ui.BG);

        LinearLayout head = Ui.row(this);
        head.setBackgroundColor(Ui.ACCENT);
        head.setPadding(Ui.dp(this, 16), Ui.dp(this, 12), Ui.dp(this, 10), Ui.dp(this, 12));
        LinearLayout titleBox = Ui.column(this);
        TextView title = Ui.text(this, "KikiMail", 21, Color.WHITE, true);
        TextView sub = Ui.text(this, "多账户聚合 · 过滤规则 · 本地存储", 11, 0xCCFFFFFF, false);
        titleBox.addView(title);
        titleBox.addView(sub);
        head.addView(titleBox, new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1));
        TextView themeBtn = Ui.text(this, "设置", 13, Color.WHITE, false);
        themeBtn.setPadding(Ui.dp(this, 10), Ui.dp(this, 6), Ui.dp(this, 10), Ui.dp(this, 6));
        themeBtn.setOnClickListener(v -> showSettings());
        head.addView(themeBtn);
        TextView refresh = Ui.text(this, "⟳", 22, Color.WHITE, true);
        refresh.setPadding(Ui.dp(this, 12), Ui.dp(this, 4), Ui.dp(this, 12), Ui.dp(this, 4));
        refresh.setOnClickListener(v -> syncAll(true));
        head.addView(refresh);
        root.addView(head);

        HorizontalScrollView scroller = new HorizontalScrollView(this);
        scroller.setHorizontalScrollBarEnabled(false);
        chipRow = Ui.row(this);
        chipRow.setPadding(Ui.dp(this, 10), Ui.dp(this, 8), Ui.dp(this, 10), Ui.dp(this, 4));
        scroller.addView(chipRow);
        root.addView(scroller);

        search = Ui.input(this, "搜索：from:张工 subject:环网 has:attachment is:unread");
        LinearLayout searchBox = Ui.column(this);
        searchBox.setPadding(Ui.dp(this, 10), Ui.dp(this, 2), Ui.dp(this, 10), Ui.dp(this, 4));
        searchBox.addView(search);
        root.addView(searchBox);
        search.addTextChangedListener(new TextWatcher() {
            @Override
            public void beforeTextChanged(CharSequence s, int a, int b, int c) {
            }

            @Override
            public void onTextChanged(CharSequence s, int a, int b, int c) {
            }

            @Override
            public void afterTextChanged(Editable s) {
                reload();
            }
        });

        list = new ListView(this);
        list.setDivider(null);
        list.setDividerHeight(0);
        list.setBackgroundColor(Ui.CARD);
        adapter = new MailAdapter();
        list.setAdapter(adapter);
        list.setOnItemClickListener((parent, v, position, id) -> {
            Db.Mail m = rows.get(position);
            Intent intent = new Intent(this, MessageActivity.class);
            intent.putExtra("mail_id", m.id);
            startActivity(intent);
        });
        list.setOnItemLongClickListener((parent, v, position, id) -> {
            showMailMenu(rows.get(position));
            return true;
        });
        root.addView(list, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1));

        LinearLayout bottom = Ui.row(this);
        bottom.setBackgroundColor(Ui.CARD);
        bottom.setPadding(Ui.dp(this, 8), Ui.dp(this, 6), Ui.dp(this, 8), Ui.dp(this, 6));
        Button compose = Ui.button(this, "写邮件", true, v -> startActivity(new Intent(this, ComposeActivity.class)));
        bottom.addView(compose);
        Button accounts = Ui.button(this, "账户", false, v -> showAccounts());
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                0, ViewGroup.LayoutParams.WRAP_CONTENT, 1);
        lp.leftMargin = Ui.dp(this, 8);
        bottom.addView(accounts, lp);
        Button rules = Ui.button(this, "规则", false, v -> showRules());
        LinearLayout.LayoutParams lp2 = new LinearLayout.LayoutParams(
                0, ViewGroup.LayoutParams.WRAP_CONTENT, 1);
        lp2.leftMargin = Ui.dp(this, 8);
        bottom.addView(rules, lp2);
        root.addView(bottom);

        status = Ui.text(this, "", 11, Ui.TEXT_SUB, false);
        status.setPadding(Ui.dp(this, 14), Ui.dp(this, 4), Ui.dp(this, 14), Ui.dp(this, 4));
        status.setBackgroundColor(Ui.CARD);
        root.addView(status);

        setContentView(root);
        refreshChips();
    }

    private void refreshChips() {
        chipRow.removeAllViews();
        // 第一个 chip 就是「常用收件箱」：跨账户只聚合 ★ 账户，打开 App 默认停在这里
        List<Long> pins = db.pinnedAccountIds();
        int pinUnread = db.unreadTotal(pins);
        chipRow.addView(chip(pins.isEmpty() ? "常用收件箱（未设 ★）"
                        : "常用收件箱" + (pinUnread > 0 ? " " + pinUnread : ""),
                VIEW_PINNED.equals(view), v -> {
                    view = VIEW_PINNED;
                    refreshChips();
                    reload();
                }));
        chipRow.addView(chip("全部", view == null, v -> {
            view = null;
            refreshChips();
            reload();
        }));
        for (int i = 0; i < VIEW_KEYS.length; i++) {
            final String key = VIEW_KEYS[i];
            chipRow.addView(chip(VIEW_LABELS[i], key.equals(view), v -> {
                view = key;
                refreshChips();
                reload();
            }));
        }
        chipRow.addView(chip("全部账户", accountFilter == null, v -> {
            accountFilter = null;
            refreshChips();
            reload();
        }));
        chipRow.addView(chip("聚合：" + groupLabel(), "thread".equals(groupMode) || "sender".equals(groupMode), v -> {
            cycleGroupMode();
        }));
        for (Db.Account a : db.accounts()) {
            final long id = a.id;
            chipRow.addView(chip(a.email, accountFilter != null && accountFilter == id, v -> {
                accountFilter = (accountFilter != null && accountFilter == id) ? null : id;
                refreshChips();
                reload();
            }));
        }
    }

    private TextView chip(String label, boolean selected, View.OnClickListener listener) {
        TextView tv = Ui.text(this, label, 12.5f, selected ? Color.WHITE : Ui.TEXT_MID, selected);
        tv.setBackground(selected ? Ui.bg(Ui.ACCENT, 14, this) : Ui.bordered(Ui.CARD, 14, Ui.BORDER, this));
        tv.setPadding(Ui.dp(this, 12), Ui.dp(this, 5), Ui.dp(this, 12), Ui.dp(this, 5));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.rightMargin = Ui.dp(this, 6);
        tv.setLayoutParams(lp);
        tv.setOnClickListener(listener);
        return tv;
    }

    // ------------------------------------------------------------ 数据
    private String groupLabel() {
        if ("sender".equals(groupMode)) return "发件人";
        if ("none".equals(groupMode)) return "关";
        return "会话";
    }

    private void cycleGroupMode() {
        groupMode = "thread".equals(groupMode) ? "sender" : ("sender".equals(groupMode) ? "none" : "thread");
        getSharedPreferences(PREFS_UI, MODE_PRIVATE).edit().putString("mail_group", groupMode).apply();
        refreshChips();
        reload();
        if (status != null) {
            status.setText("列表聚合：" + ("thread".equals(groupMode) ? "按会话"
                    : "sender".equals(groupMode) ? "按发件人" : "不聚合"));
        }
    }

    /** 按会话键或发件人合并，保留最新一封做代表，计数写在 groupCount。 */
    private List<Db.Mail> group(List<Db.Mail> src) {
        if ("none".equals(groupMode)) return src;
        LinkedHashMap<String, Db.Mail> map = new LinkedHashMap<>();
        for (Db.Mail m : src) {
            String key;
            if ("sender".equals(groupMode)) {
                key = m.fromAddr == null || m.fromAddr.isEmpty() ? m.fromName : m.fromAddr.toLowerCase();
            } else {
                key = m.threadKey == null || m.threadKey.isEmpty() ? m.messageId : m.threadKey;
            }
            if (key == null || key.isEmpty()) key = "id:" + m.id;
            Db.Mail head = map.get(key);
            if (head == null) {
                m.groupCount = 1;
                map.put(key, m);
            } else {
                head.groupCount++;
            }
        }
        return new ArrayList<>(map.values());
    }

    private void reload() {
        rows.clear();
        String q = search == null ? "" : search.getText().toString();
        List<Long> pins = db.pinnedAccountIds();
        List<Db.Mail> raw;
        if (VIEW_PINNED.equals(view)) {
            // 「常用收件箱」＝ 收件箱视图 + 只算 ★ 账户；一个常用都没设时它必然是空的
            raw = pins.isEmpty() ? new ArrayList<>()
                    : db.query("inbox", accountFilter, pins, q, 300);
        } else {
            raw = db.query(view == null ? "all" : view, accountFilter, q, 300);
        }
        rows.addAll(group(raw));
        adapter.notifyDataSetChanged();
        if (status != null) {
            if (VIEW_PINNED.equals(view) && pins.isEmpty()) {
                status.setText("还没有常用账户：点下面「账户」，在账户行尾点 ☆ 设为常用");
            } else {
                status.setText(rows.size() + " 封邮件 · 未读 " + db.unreadTotal()
                        + " · 共 " + db.totalCount() + " 封");
            }
        }
        if (chipRow != null) refreshChipsIfAccountsChanged();
    }

    private void refreshChipsIfAccountsChanged() {
        int chips = chipRow.getChildCount();
        int expected = 2 + VIEW_KEYS.length + 2 + db.accounts().size();
        if (chips != expected) refreshChips();
    }

    private void syncAll(boolean userTriggered) {
        final List<Db.Account> accounts = db.accounts();
        if (accounts.isEmpty()) {
            showAccountDialog(null);
            return;
        }
        if (syncing) {
            Ui.toast(this, "正在收取，请稍候…");
            return;
        }
        syncing = true;
        status.setText("正在连接邮件服务器…");
        App.io(() -> {
            int total = 0;
            int inboxTotal = 0;
            StringBuilder errors = new StringBuilder();
            for (Db.Account a : accounts) {
                Sync.Result r = Sync.syncAccount(db, a, a.syncDays <= 0 ? 30 : a.syncDays, null);
                total += r.newCount;
                inboxTotal += r.inboxNew;
                if (!r.ok()) {
                    errors.append(a.email).append("：").append(r.error).append("\n");
                }
            }
            final int newCount = total;
            final int inboxNew = inboxTotal;
            final String error = errors.toString().trim();
            App.ui(() -> {
                syncing = false;
                reload();
                // 有新邮件就提醒一声：前台只响，后台由定时任务弹通知。
                // 只看收件箱新增 —— 垃圾邮件/已删除夹里进来的不该把人吵醒
                if (inboxNew > 0) Notifier.chime(MainActivity.this);
                if (!error.isEmpty()) {
                    status.setText("部分账户收取失败");
                    Ui.toast(MainActivity.this, error);
                } else {
                    status.setText("收取完成，新增 " + newCount + " 封 · 未读 " + db.unreadTotal());
                    if (userTriggered) Ui.toast(MainActivity.this, "收取完成，新增 " + newCount + " 封");
                }
            });
        });
    }

    // ------------------------------------------------------------ 设置
    /** 设置：外观 + 新邮件提示音 + 勿扰模式 + 后台定时收取，改动立即生效。 */
    private void showSettings() {
        LinearLayout box = Ui.column(this);
        box.setPadding(Ui.dp(this, 18), Ui.dp(this, 10), Ui.dp(this, 18), Ui.dp(this, 2));

        TextView lookTitle = Ui.text(this, "外观风格", 12, Ui.TEXT_SUB, true);
        box.addView(lookTitle);
        LinearLayout lookRow = Ui.row(this);
        String cur = Ui.mode(this);
        for (int i = 0; i < Ui.MODE_KEYS.length; i++) {
            final String key = Ui.MODE_KEYS[i];
            Button b = Ui.button(this, Ui.MODE_LABELS[i], key.equals(cur), v -> {
                Ui.saveMode(this, key);
                recreate();
            });
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                    0, ViewGroup.LayoutParams.WRAP_CONTENT, 1);
            if (i > 0) lp.leftMargin = Ui.dp(this, 6);
            lookRow.addView(b, lp);
        }
        LinearLayout.LayoutParams lookLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lookLp.topMargin = Ui.dp(this, 4);
        lookLp.bottomMargin = Ui.dp(this, 10);
        box.addView(lookRow, lookLp);
        box.addView(Ui.divider(this));

        CheckBox sound = settingCheck("新邮件提示音", Notifier.soundOn(this));
        sound.setOnCheckedChangeListener((v, checked) -> {
            db.setSetting("notify_sound", checked ? "1" : "0");
            if (checked) {
                if (!Notifier.allowed(this)) Notifier.askPermission(this);
                Notifier.chime(this);
            }
        });
        box.addView(sound);

        CheckBox dnd = settingCheck("勿扰模式（照常收信，只不出声不弹通知）", Notifier.dnd(this));
        dnd.setOnCheckedChangeListener((v, checked) -> {
            db.setSetting("dnd", checked ? "1" : "0");
            if (checked) Notifier.clear(this);
        });
        box.addView(dnd);

        CheckBox auto = settingCheck("后台定时收取（每 15 分钟，有新邮件才提醒）", Notifier.autoSyncOn(this));
        auto.setOnCheckedChangeListener((v, checked) -> {
            db.setSetting("auto_sync", checked ? "1" : "0");
            MailJobService.reschedule(this);
        });
        box.addView(auto);

        // 常用收件箱单独间隔：只摸 ★ 账户的收件箱，比整轮 sync 轻，想快就设 15 分钟
        TextView quickTitle = Ui.text(this, "常用收件箱收取间隔（只收 ★ 常用账户的收件箱）",
                12, Ui.TEXT_SUB, true);
        quickTitle.setPadding(0, Ui.dp(this, 8), 0, Ui.dp(this, 2));
        box.addView(quickTitle);
        LinearLayout quickRow = Ui.row(this);
        final String[] quickOpts = {"15", "30", "60"};
        String curQuick = db.setting("quick_sync_min", "15");
        for (int i = 0; i < quickOpts.length; i++) {
            final String opt = quickOpts[i];
            Button b = Ui.button(this, opt + " 分钟", opt.equals(curQuick), v -> {
                db.setSetting("quick_sync_min", opt);
                // 立刻按新间隔重排一次，并清掉上次快收的时间戳，避免还要等满一轮
                db.setSetting("quick_last_ts", "0");
                MailJobService.reschedule(this);
                Ui.toast(this, "常用收件箱每 " + opt + " 分钟收一次");
            });
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                    0, ViewGroup.LayoutParams.WRAP_CONTENT, 1);
            if (i > 0) lp.leftMargin = Ui.dp(this, 6);
            quickRow.addView(b, lp);
        }
        LinearLayout.LayoutParams quickLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        quickLp.bottomMargin = Ui.dp(this, 6);
        box.addView(quickRow, quickLp);

        TextView tip = Ui.text(this, "关掉「新邮件提示音」后通知照弹但不出声；勿扰模式则两者都停。"
                + "安卓后台最小周期是 15 分钟，所以「常用收件箱」再快也不会比这更短。", 11, Ui.TEXT_SUB, false);
        tip.setPadding(0, Ui.dp(this, 6), 0, Ui.dp(this, 2));
        box.addView(tip);

        new AlertDialog.Builder(this)
                .setTitle("设置")
                .setView(box)
                .setNegativeButton("关闭", null)
                .show();
    }

    private CheckBox settingCheck(String label, boolean on) {
        CheckBox box = new CheckBox(this);
        box.setText(label);
        box.setTextSize(14);
        box.setTextColor(Ui.TEXT);
        box.setChecked(on);
        box.setPadding(Ui.dp(this, 2), Ui.dp(this, 6), Ui.dp(this, 2), Ui.dp(this, 6));
        return box;
    }

    // ------------------------------------------------------------ 长按菜单
    private void showMailMenu(Db.Mail mail) {
        String[] items = {"标为已读/未读", "加/取消星标", "删除", "写邮件"};
        new AlertDialog.Builder(this)
                .setTitle(mail.subject)
                .setItems(items, (d, which) -> {
                    switch (which) {
                        case 0:
                            db.setInt(mail.id, "seen", mail.seen == 1 ? 0 : 1);
                            reload();
                            break;
                        case 1:
                            db.setInt(mail.id, "flagged", mail.flagged == 1 ? 0 : 1);
                            reload();
                            break;
                        case 2:
                            deleteMail(mail);
                            break;
                        default:
                            startActivity(new Intent(this, ComposeActivity.class));
                            break;
                    }
                })
                .show();
    }

    private void deleteMail(Db.Mail mail) {
        Db.Folder current = db.folder(mail.folderId);
        Db.Folder trash = db.folderByRole(mail.accountId, "trash");
        // 记一笔墓碑：本地删了，下次收信时把服务器那份也删掉（先搬回收站，还能捞回来）
        if (current != null) db.addDeletedUid(mail.accountId, current.name, mail.uid);
        if (trash != null && trash.id != mail.folderId) {
            db.moveMessage(mail.id, trash.id);
            Ui.toast(this, "已移到「已删除」，收信时同步到服务器");
        } else {
            db.deleteMessage(mail.id);
            Ui.toast(this, "已删除，收信时同步到服务器");
        }
        reload();
    }

    // ------------------------------------------------------------ 账户
    private void showAccounts() {
        List<Db.Account> accounts = db.accounts();
        LinearLayout box = Ui.column(this);
        box.setPadding(Ui.dp(this, 16), Ui.dp(this, 8), Ui.dp(this, 16), Ui.dp(this, 8));
        if (accounts.isEmpty()) {
            box.addView(Ui.text(this, "还没有账户，点下面按钮添加。", 13, Ui.TEXT_SUB, false));
        }
        for (Db.Account a : accounts) {
            final boolean[] pinned = {db.isPinned(a.id)};
            LinearLayout item = Ui.row(this);
            item.setBackground(Ui.bordered(Ui.CARD, 8, Ui.BORDER, this));
            item.setPadding(Ui.dp(this, 12), Ui.dp(this, 8), Ui.dp(this, 6), Ui.dp(this, 8));
            LinearLayout col = Ui.column(this);
            col.addView(Ui.text(this, a.email, 14, Ui.TEXT, true));
            col.addView(Ui.text(this, "IMAP " + a.imapHost + " · SMTP " + a.smtpHost + " · 最近 "
                    + a.syncDays + " 天" + (a.oauth == null || a.oauth.isEmpty()
                    ? "" : " · 已授权 " + OAuth.labelOf(a.oauth))
                    + (pinned[0] ? " · ★ 常用" : ""), 11, Ui.TEXT_SUB, false));
            item.addView(col, new LinearLayout.LayoutParams(
                    0, ViewGroup.LayoutParams.WRAP_CONTENT, 1));
            // 行尾 ★：点一下＝设为/取消常用，常用账户的收件箱会进「常用收件箱」
            TextView star = Ui.text(this, pinned[0] ? "★" : "☆", 20,
                    pinned[0] ? Ui.ACCENT : Ui.TEXT_SUB, true);
            star.setPadding(Ui.dp(this, 10), Ui.dp(this, 2), Ui.dp(this, 10), Ui.dp(this, 2));
            star.setOnClickListener(v -> {
                pinned[0] = !db.isPinned(a.id);
                db.setPinned(a.id, pinned[0]);
                star.setText(pinned[0] ? "★" : "☆");
                star.setTextColor(pinned[0] ? Ui.ACCENT : Ui.TEXT_SUB);
                Ui.toast(this, pinned[0] ? "已设为常用，收件箱进「常用收件箱」" : "已取消常用");
                refreshChips();
                reload();
            });
            item.addView(star);
            item.setOnClickListener(v -> showAccountDialog(a));
            item.setOnLongClickListener(v -> {
                new AlertDialog.Builder(this).setTitle("删除账户")
                        .setMessage("确定删除 " + a.email + " 及其本地邮件？")
                        .setPositiveButton("删除", (d, w) -> {
                            db.deleteAccount(a.id);
                            db.setPinned(a.id, false);
                            refreshChips();
                            reload();
                        })
                        .setNegativeButton("取消", null).show();
                return true;
            });
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            lp.bottomMargin = Ui.dp(this, 8);
            box.addView(item, lp);
        }
        ScrollView scroll = new ScrollView(this);
        scroll.addView(box);
        AlertDialog dialog = new AlertDialog.Builder(this)
                .setTitle("邮箱账户")
                .setView(scroll)
                .setPositiveButton("添加账户", (d, w) -> showAccountDialog(null))
                .setNeutralButton("授权设置", (d, w) -> showOAuthSettings(""))
                .setNegativeButton("关闭", null)
                .create();
        dialog.show();
        decorate(dialog);
    }

    private void showAccountDialog(Db.Account existing) {
        final Db.Account acc = existing == null ? new Db.Account() : existing;
        LinearLayout box = Ui.column(this);
        box.setPadding(Ui.dp(this, 16), Ui.dp(this, 8), Ui.dp(this, 16), Ui.dp(this, 8));
        final EditText email = Ui.input(this, "邮箱地址，例如 name@live.com");
        final EditText password = Ui.input(this, existing == null ? "密码 / 授权码" : "留空表示不修改密码");
        password.setInputType(android.text.InputType.TYPE_CLASS_TEXT
                | android.text.InputType.TYPE_TEXT_VARIATION_PASSWORD);
        final EditText display = Ui.input(this, "显示名称（可留空）");
        final EditText imapHost = Ui.input(this, "IMAP 服务器");
        final EditText imapPort = Ui.input(this, "IMAP 端口");
        final EditText smtpHost = Ui.input(this, "SMTP 服务器");
        final EditText smtpPort = Ui.input(this, "SMTP 端口");
        final CheckBox starttls = new CheckBox(this);
        starttls.setText("SMTP 使用 STARTTLS（587）");
        starttls.setTextSize(13);
        final TextView hint = Ui.text(this, "", 11.5f, Ui.TEXT_SUB, false);
        hint.setPadding(0, Ui.dp(this, 2), 0, Ui.dp(this, 6));

        for (View v : new View[]{email, password, display, imapHost, imapPort, smtpHost, smtpPort, starttls, hint}) {
            box.addView(v);
        }

        final TextView oauthState = Ui.text(this, "", 11.5f, Ui.TEXT_SUB, false);
        oauthState.setPadding(0, Ui.dp(this, 2), 0, Ui.dp(this, 4));
        final Button oauthBtn = Ui.button(this, "授权登录（Gmail / Outlook）", false, null);
        LinearLayout.LayoutParams oauthLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        oauthLp.bottomMargin = Ui.dp(this, 6);
        box.addView(oauthBtn, oauthLp);
        box.addView(oauthState);
        if (existing != null) {
            email.setText(existing.email);
            display.setText(existing.displayName);
            imapHost.setText(existing.imapHost);
            imapPort.setText(String.valueOf(existing.imapPort));
            smtpHost.setText(existing.smtpHost);
            smtpPort.setText(String.valueOf(existing.smtpPort));
            starttls.setChecked(existing.starttls == 1);
            if (existing.oauth != null && !existing.oauth.isEmpty()) {
                oauthState.setText("已通过 " + OAuth.labelOf(existing.oauth) + " 授权，不需要密码");
                password.setEnabled(false);
                password.setHint("已授权，不需要密码");
            }
        }
        oauthBtn.setOnClickListener(v -> startOAuth(acc, email, password, oauthBtn, oauthState));
        email.setOnFocusChangeListener((v, hasFocus) -> {
            if (hasFocus) return;
            Presets.P p = Presets.guess(email.getText().toString().trim());
            if (p.known) {
                if (imapHost.getText().toString().trim().isEmpty()) imapHost.setText(p.imapHost);
                if (smtpHost.getText().toString().trim().isEmpty()) smtpHost.setText(p.smtpHost);
                if (imapPort.getText().toString().trim().isEmpty()) imapPort.setText(String.valueOf(p.imapPort));
                if (smtpPort.getText().toString().trim().isEmpty()) smtpPort.setText(String.valueOf(p.smtpPort));
                starttls.setChecked(p.starttls == 1);
                if (display.getText().toString().trim().isEmpty()) {
                    String value = email.getText().toString().trim();
                    display.setText(value.contains("@") ? value.split("@")[0] : value);
                }
            }
            hint.setText(Presets.hint(email.getText().toString().trim()));
        });

        ScrollView scroll = new ScrollView(this);
        scroll.addView(box);
        AlertDialog dialog = new AlertDialog.Builder(this)
                .setTitle(existing == null ? "添加邮箱账户" : "编辑邮箱账户")
                .setView(scroll)
                .setPositiveButton("保存并收取", (d, w) -> {
                    acc.email = email.getText().toString().trim();
                    acc.displayName = display.getText().toString().trim();
                    acc.imapHost = imapHost.getText().toString().trim();
                    acc.smtpHost = smtpHost.getText().toString().trim();
                    acc.imapPort = parseInt(imapPort.getText().toString(), 993);
                    acc.smtpPort = parseInt(smtpPort.getText().toString(), 465);
                    acc.starttls = starttls.isChecked() ? 1 : 0;
                    acc.username = acc.email;
                    acc.syncDays = acc.syncDays <= 0 ? 30 : acc.syncDays;
                    String pwd = password.getText().toString();
                    if (!pwd.isEmpty()) {
                        acc.secret = Crypto.encrypt(this, pwd);
                        // 手填了密码就按密码登录，把授权记录清掉
                        acc.oauth = "";
                        acc.oauthSecret = "";
                    }
                    if (acc.color == null || acc.color.isEmpty()) acc.color = "#2f6fed";
                    boolean authorized = acc.oauth != null && !acc.oauth.isEmpty()
                            && acc.oauthSecret != null && !acc.oauthSecret.isEmpty();
                    if (acc.email.isEmpty() || acc.imapHost.isEmpty()) {
                        Ui.toast(this, "邮箱和 IMAP 服务器都要填");
                        return;
                    }
                    if (acc.secret.isEmpty() && !authorized) {
                        Ui.toast(this, "请填密码/授权码，或点「授权登录」走浏览器授权");
                        return;
                    }
                    db.saveAccount(acc);
                    refreshChips();
                    reload();
                    syncAll(true);
                })
                .setNeutralButton("测试连接", (d, w) -> {
                    String host = imapHost.getText().toString().trim();
                    int port = parseInt(imapPort.getText().toString(), 993);
                    String user = email.getText().toString().trim();
                    String pwd = password.getText().toString();
                    acc.email = user;
                    acc.username = user;
                    if (!pwd.isEmpty()) {
                        testConnection(host, port, user, pwd);
                    } else if (acc.oauth != null && !acc.oauth.isEmpty()) {
                        testOAuthConnection(host, port, acc);
                    } else {
                        Ui.toast(this, "测试连接请在密码框里再输一次密码/授权码");
                    }
                })
                .setNegativeButton("取消", null)
                .create();
        dialog.show();
        decorate(dialog);
    }

    private void testConnection(String host, int port, String user, String password) {
        Ui.toast(this, "正在测试…");
        App.io(() -> {
            String message;
            Imap imap = new Imap();
            try {
                imap.connect(host, port, 20000);
                Imap.Reply r = imap.login(user, password);
                message = r.ok ? "连接成功，可以收信了" : Sync.friendly(r.joined());
            } catch (Exception e) {
                message = Sync.friendly(String.valueOf(e.getMessage()));
            } finally {
                imap.close();
            }
            final String text = message;
            App.ui(() -> Ui.toast(MainActivity.this, text));
        });
    }

    /** 点「授权登录」：开系统浏览器授权，回环回调拿到令牌后写回账户。 */
    private void startOAuth(Db.Account acc, EditText email, EditText password,
                            Button oauthBtn, TextView state) {
        String addr = email.getText().toString().trim();
        String provider = OAuth.providerForEmail(addr);
        if (provider.isEmpty()) {
            state.setText("⚠ 先在上面填一个 Gmail / Outlook / Hotmail / Live 地址");
            return;
        }
        if (!OAuth.configured(this, provider)) {
            state.setText("还没有填 " + OAuth.labelOf(provider) + " 的客户端 ID，先设置一下（只需一次）");
            showOAuthSettings(provider);
            return;
        }
        final OAuth.Flow flow;
        try {
            flow = new OAuth.Flow(provider, OAuth.clientId(this, provider),
                    OAuth.clientSecret(this, provider));
        } catch (Exception e) {
            state.setText("⚠ " + e.getMessage());
            return;
        }
        flow.start();
        oauthBtn.setEnabled(false);
        state.setText("正在打开浏览器，登录并点「允许」后这里会自动继续…");
        try {
            startActivity(new Intent(Intent.ACTION_VIEW, android.net.Uri.parse(flow.authUrl)));
        } catch (Exception e) {
            state.setText("⚠ 手机上没有能打开网页的浏览器");
            oauthBtn.setEnabled(true);
            flow.close();
            return;
        }
        final String label = OAuth.labelOf(provider);
        App.io(() -> {
            try {
                final org.json.JSONObject token = flow.await();
                final String stored = OAuth.storeToken(MainActivity.this, token);
                final String who = OAuth.emailOf(token);
                App.ui(() -> {
                    acc.oauth = provider;
                    acc.oauthSecret = stored;
                    if (email.getText().toString().trim().isEmpty() && !who.isEmpty()) email.setText(who);
                    password.setText("");
                    password.setEnabled(false);
                    password.setHint("已授权，不需要密码");
                    oauthBtn.setEnabled(true);
                    oauthBtn.setText("重新授权（" + label + "）");
                    state.setText("✅ 已授权" + (who.isEmpty() ? "" : "：" + who) + "，点「保存并收取」即可");
                });
            } catch (final Exception e) {
                App.ui(() -> {
                    oauthBtn.setEnabled(true);
                    state.setText("❌ " + e.getMessage());
                });
            }
        });
    }

    private void testOAuthConnection(String host, int port, Db.Account acc) {
        Ui.toast(this, "正在用授权测试…");
        App.io(() -> {
            String message;
            Imap imap = new Imap();
            try {
                imap.connect(host, port, 20000);
                String user = acc.username.isEmpty() ? acc.email : acc.username;
                Imap.Reply r = imap.authXoauth2(user, OAuth.accessToken(MainActivity.this, acc));
                message = r.ok ? "授权有效，可以收信了" : Sync.friendly(r.joined());
            } catch (Exception e) {
                message = Sync.friendly(String.valueOf(e.getMessage()));
            } finally {
                imap.close();
            }
            final String text = message;
            App.ui(() -> Ui.toast(MainActivity.this, text));
        });
    }

    /** 授权应用设置：填 Google / Microsoft 的客户端 ID。 */
    private void showOAuthSettings(String focus) {
        LinearLayout box = Ui.column(this);
        box.setPadding(Ui.dp(this, 16), Ui.dp(this, 8), Ui.dp(this, 16), Ui.dp(this, 8));
        box.addView(Ui.text(this, "Gmail 与 Outlook 的浏览器授权需要一个自己的应用凭据，"
                + "填一次即可，之后每个账户点「授权登录」就能弹浏览器。", 11.5f, Ui.TEXT_SUB, false));
        final EditText googleId = Ui.input(this, "Google 客户端 ID");
        final EditText googleSecret = Ui.input(this, "Google 客户端密钥");
        googleId.setText(OAuth.clientId(this, OAuth.GOOGLE));
        googleSecret.setText(OAuth.clientSecret(this, OAuth.GOOGLE));
        box.addView(Ui.text(this, "Google", 14, Ui.TEXT, true));
        box.addView(googleId);
        box.addView(googleSecret);
        box.addView(Ui.text(this, OAuthCore.provider(OAuth.GOOGLE).help, 11, Ui.TEXT_SUB, false));

        final EditText msId = Ui.input(this, "Microsoft 客户端 ID");
        final EditText msSecret = Ui.input(this, "Microsoft 客户端密钥（可留空）");
        msId.setText(OAuth.clientId(this, OAuth.MICROSOFT));
        msSecret.setText(OAuth.clientSecret(this, OAuth.MICROSOFT));
        box.addView(Ui.text(this, "Microsoft", 14, Ui.TEXT, true));
        box.addView(msId);
        box.addView(msSecret);
        box.addView(Ui.text(this, OAuthCore.provider(OAuth.MICROSOFT).help, 11, Ui.TEXT_SUB, false));

        ScrollView scroll = new ScrollView(this);
        scroll.addView(box);
        AlertDialog dialog = new AlertDialog.Builder(this)
                .setTitle("授权应用设置")
                .setView(scroll)
                .setPositiveButton("保存", (d, w) -> {
                    OAuth.setClient(this, OAuth.GOOGLE, googleId.getText().toString(),
                            googleSecret.getText().toString());
                    OAuth.setClient(this, OAuth.MICROSOFT, msId.getText().toString(),
                            msSecret.getText().toString());
                    Ui.toast(this, "已保存，回到账户里点「授权登录」");
                })
                .setNegativeButton("取消", null)
                .create();
        dialog.show();
        decorate(dialog);
    }

    // ------------------------------------------------------------ 规则
    private void showRules() {
        List<Db.Rule> rules = db.rules();
        LinearLayout box = Ui.column(this);
        box.setPadding(Ui.dp(this, 16), Ui.dp(this, 8), Ui.dp(this, 16), Ui.dp(this, 8));
        LinearLayout packRow = Ui.column(this);
        packRow.setBackground(Ui.bordered(Ui.CARD, 8, Ui.BORDER, this));
        packRow.setPadding(Ui.dp(this, 12), Ui.dp(this, 8), Ui.dp(this, 12), Ui.dp(this, 8));
        int packCount = 0;
        int packRules = 0;
        for (org.json.JSONObject p : RulePacks.cachedPacks(this)) {
            String pid = p.optString("id");
            int n = RulePacks.count(db, pid);
            if (n > 0) {
                packCount++;
                packRules += n;
            }
        }
        packRow.addView(Ui.text(this, "规则包…", 14, Ui.TEXT, true));
        packRow.addView(Ui.text(this,
                packCount > 0
                        ? "已装 " + packCount + " 个包 / " + packRules + " 条规则，可检查更新或整包停用"
                        : "从仓库下载现成的过滤规则（垃圾邮件、推广、账单、订阅通知）",
                11.5f, Ui.TEXT_SUB, false));
        packRow.setOnClickListener(v -> showRulePacks());
        LinearLayout.LayoutParams plp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        plp.bottomMargin = Ui.dp(this, 8);
        box.addView(packRow, plp);

        if (rules.isEmpty()) {
            box.addView(Ui.text(this, "还没有规则。规则会在收取新邮件时自动执行。", 13, Ui.TEXT_SUB, false));
        }
        for (Db.Rule rule : rules) {
            LinearLayout item = Ui.column(this);
            item.setBackground(Ui.bordered(Ui.CARD, 8, Ui.BORDER, this));
            item.setPadding(Ui.dp(this, 12), Ui.dp(this, 8), Ui.dp(this, 12), Ui.dp(this, 8));
            String tag = rule.source != null && rule.source.startsWith("pack:")
                    ? "  [" + rule.source.substring(5) + "]" : "";
            item.addView(Ui.text(this, rule.name + tag + (rule.enabled == 1 ? "" : "（已停用）"), 14, Ui.TEXT, true));
            item.addView(Ui.text(this, Rules.describe(rule), 11.5f, Ui.TEXT_SUB, false));
            item.setOnLongClickListener(v -> {
                if (rule.source != null && rule.source.startsWith("pack:")) {
                    Ui.toast(this, "这条来自规则包，请在「规则包」里停用整个包");
                    return true;
                }
                new AlertDialog.Builder(this).setTitle("删除规则")
                        .setMessage("确定删除「" + rule.name + "」？")
                        .setPositiveButton("删除", (d, w) -> {
                            db.deleteRule(rule.id);
                            showRules();
                        })
                        .setNegativeButton("取消", null).show();
                return true;
            });
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            lp.bottomMargin = Ui.dp(this, 8);
            box.addView(item, lp);
        }
        ScrollView scroll = new ScrollView(this);
        scroll.addView(box);
        AlertDialog dialog = new AlertDialog.Builder(this)
                .setTitle("过滤规则")
                .setView(scroll)
                .setPositiveButton("新建规则", (d, w) -> showRuleEditor())
                .setNeutralButton("应用到收件箱", (d, w) -> applyRulesNow())
                .setNegativeButton("关闭", null)
                .create();
        dialog.show();
        decorate(dialog);
    }

    /** 规则包管理：列已装包、检查更新、整包停用、自动更新开关。 */
    private void showRulePacks() {
        java.util.List<org.json.JSONObject> packs = RulePacks.cachedPacks(this);
        LinearLayout box = Ui.column(this);
        box.setPadding(Ui.dp(this, 16), Ui.dp(this, 8), Ui.dp(this, 16), Ui.dp(this, 8));
        long last = RulePacks.lastCheck(this);
        box.addView(Ui.text(this, last > 0
                ? "上次检查：" + android.text.format.DateFormat.format("MM-dd HH:mm", last * 1000)
                : "还没检查过更新", 12, Ui.TEXT_SUB, false));
        box.addView(Ui.text(this, "规则来自仓库的 rules 目录，装了就是普通规则；停用只关掉这个包带来的那些。",
                12, Ui.TEXT_SUB, false));
        if (packs.isEmpty()) {
            box.addView(Ui.text(this, "还没有下载过规则包，点「检查更新」拉一次。", 13, Ui.TEXT_SUB, false));
        }
        org.json.JSONObject meta = RulePacks.meta(this);
        for (org.json.JSONObject p : packs) {
            final String pid = p.optString("id");
            int total = RulePacks.count(db, pid);
            int on = RulePacks.enabledCount(db, pid);
            String state = total == 0 ? "未安装"
                    : (on == total ? "已启用" : (on == 0 ? "已停用" : "部分启用 " + on + "/" + total));
            LinearLayout item = Ui.column(this);
            item.setBackground(Ui.bordered(Ui.CARD, 8, Ui.BORDER, this));
            item.setPadding(Ui.dp(this, 12), Ui.dp(this, 8), Ui.dp(this, 12), Ui.dp(this, 8));
            String ver = meta.optJSONObject(pid) != null
                    ? meta.optJSONObject(pid).optString("version", p.optString("version"))
                    : p.optString("version");
            item.addView(Ui.text(this, p.optString("name", pid) + "  " + ver, 14, Ui.TEXT, true));
            item.addView(Ui.text(this, p.optString("desc", "") + "\n已装 " + total + " 条 · " + state,
                    11.5f, Ui.TEXT_SUB, false));
            item.setOnClickListener(v -> {
                if (RulePacks.count(db, pid) == 0) {
                    Ui.toast(this, "这个包还没下载，先检查更新");
                    return;
                }
                int next = RulePacks.toggle(db, pid);
                Ui.toast(this, next == 1 ? "已启用这个包" : "已停用这个包");
                showRulePacks();
            });
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            lp.bottomMargin = Ui.dp(this, 8);
            box.addView(item, lp);
        }
        ScrollView scroll = new ScrollView(this);
        scroll.addView(box);
        AlertDialog dialog = new AlertDialog.Builder(this)
                .setTitle("规则包")
                .setView(scroll)
                .setPositiveButton("检查更新", (d, w) -> checkRulePacks())
                .setNeutralButton(RulePacks.autoEnabled(this) ? "自动更新：开" : "自动更新：关", (d, w) -> {
                    RulePacks.setAuto(this, !RulePacks.autoEnabled(this));
                    Ui.toast(this, RulePacks.autoEnabled(this) ? "已开启，每 3 天查一次" : "已关闭自动更新");
                    showRulePacks();
                })
                .setNegativeButton("关闭", null)
                .create();
        dialog.show();
        decorate(dialog);
    }

    private void checkRulePacks() {
        Ui.toast(this, "正在从仓库拉规则包…");
        App.io(() -> {
            RulePacks.Result r = RulePacks.sync(this, db);
            App.ui(() -> {
                if (!r.ok) {
                    Ui.toast(this, "没拉到：" + (r.error.isEmpty() ? "网络不可用" : r.error));
                } else {
                    Ui.toast(this, "已更新 " + r.packs + " 个包 / " + r.rules + " 条规则"
                            + (r.detail.isEmpty() ? "" : "（" + r.detail + "）"));
                }
                showRulePacks();
            });
        });
    }

    /** 启动时按间隔静默更新一次（默认每 3 天），失败不打扰。 */
    private void autoUpdateRulePacks() {
        if (!RulePacks.due(this)) return;
        App.io(() -> {
            RulePacks.Result r = RulePacks.sync(this, db);
            if (r.ok && r.rules > 0) {
                App.ui(() -> Ui.toast(this, "规则包已更新：" + r.rules + " 条规则"));
            }
        });
    }

    private void showRuleEditor() {
        LinearLayout box = Ui.column(this);
        box.setPadding(Ui.dp(this, 16), Ui.dp(this, 8), Ui.dp(this, 16), Ui.dp(this, 8));
        final EditText name = Ui.input(this, "规则名称，例如「老板的邮件加星」");
        final Spinner field = new Spinner(this);
        field.setAdapter(new ArrayAdapter<>(this, android.R.layout.simple_spinner_dropdown_item,
                Rules.FIELD_LABELS));
        final EditText value = Ui.input(this, "要匹配的内容，例如 boss@company.com");
        final Spinner action = new Spinner(this);
        action.setAdapter(new ArrayAdapter<>(this, android.R.layout.simple_spinner_dropdown_item,
                Rules.ACTION_LABELS));
        final EditText actionValue = Ui.input(this, "动作参数（加标签/移动文件夹时填）");
        box.addView(Ui.text(this, "条件", 12, Ui.TEXT_SUB, true));
        box.addView(field);
        box.addView(value);
        box.addView(Ui.text(this, "动作", 12, Ui.TEXT_SUB, true));
        box.addView(action);
        box.addView(actionValue);
        box.addView(name);
        ScrollView scroll = new ScrollView(this);
        scroll.addView(box);
        AlertDialog dialog = new AlertDialog.Builder(this)
                .setTitle("新建过滤规则")
                .setView(scroll)
                .setPositiveButton("保存", (d, w) -> {
                    try {
                        Db.Rule rule = new Db.Rule();
                        rule.name = name.getText().toString().trim();
                        if (rule.name.isEmpty()) rule.name = "未命名规则";
                        rule.priority = (db.rules().size() + 1) * 10;
                        JSONArray conds = new JSONArray();
                        JSONObject c = new JSONObject();
                        c.put("field", Rules.FIELD_KEYS[field.getSelectedItemPosition()]);
                        c.put("op", "contains");
                        c.put("value", value.getText().toString().trim());
                        conds.put(c);
                        rule.conditions = conds.toString();
                        JSONArray acts = new JSONArray();
                        JSONObject a = new JSONObject();
                        a.put("type", Rules.ACTION_KEYS[action.getSelectedItemPosition()]);
                        a.put("value", actionValue.getText().toString().trim());
                        acts.put(a);
                        rule.actions = acts.toString();
                        db.saveRule(rule);
                        showRules();
                    } catch (Exception e) {
                        Ui.toast(this, "保存失败：" + e.getMessage());
                    }
                })
                .setNegativeButton("取消", null)
                .create();
        dialog.show();
        decorate(dialog);
    }

    private void applyRulesNow() {
        List<Db.Rule> rules = db.rules();
        if (rules.isEmpty()) {
            Ui.toast(this, "先建一条规则");
            return;
        }
        App.io(() -> {
            int hit = 0;
            for (Db.Mail m : db.query("inbox", null, "", 2000)) {
                String name = Rules.apply(db, rules, m);
                if (!name.isEmpty()) hit++;
            }
            final int hits = hit;
            App.ui(() -> {
                reload();
                Ui.toast(this, "命中 " + hits + " 封邮件");
            });
        });
    }

    // ------------------------------------------------------------ 杂项
    private void decorate(AlertDialog dialog) {
        if (dialog.getWindow() != null) {
            dialog.getWindow().setBackgroundDrawable(Ui.bg(Ui.CARD, 14, this));
        }
    }

    private static int parseInt(String value, int def) {
        try {
            return Integer.parseInt(value.trim());
        } catch (Exception e) {
            return def;
        }
    }

    // ------------------------------------------------------------ 列表适配器
    private class MailAdapter extends BaseAdapter {
        @Override
        public int getCount() {
            return rows.size();
        }

        @Override
        public Object getItem(int position) {
            return rows.get(position);
        }

        @Override
        public long getItemId(int position) {
            return rows.get(position).id;
        }

        @Override
        public View getView(int position, View convertView, ViewGroup parent) {
            Db.Mail m = rows.get(position);
            Context c = MainActivity.this;
            boolean unseen = m.seen == 0;

            LinearLayout outer = Ui.row(c);
            outer.setBackgroundColor(unseen ? Ui.ROW_ALT : Ui.CARD);

            View bar = new View(c);
            try {
                bar.setBackgroundColor(Color.parseColor(m.accountColor));
            } catch (Exception e) {
                bar.setBackgroundColor(Ui.ACCENT);
            }
            LinearLayout.LayoutParams barLp = new LinearLayout.LayoutParams(
                    Ui.dp(c, 3), ViewGroup.LayoutParams.MATCH_PARENT);
            outer.addView(bar, barLp);

            LinearLayout box = Ui.column(c);
            box.setPadding(Ui.dp(c, 12), Ui.dp(c, 9), Ui.dp(c, 12), Ui.dp(c, 9));

            LinearLayout line1 = Ui.row(c);
            TextView sender = Ui.text(c, m.fromName.isEmpty() ? m.fromAddr : m.fromName, 14.5f,
                    unseen ? Ui.TEXT : Ui.TEXT_MID, unseen);
            line1.addView(sender, new LinearLayout.LayoutParams(0,
                    ViewGroup.LayoutParams.WRAP_CONTENT, 1));
            if (m.flagged == 1) {
                TextView star = Ui.text(c, "★", 13, Ui.STAR, false);
                star.setPadding(0, 0, Ui.dp(c, 6), 0);
                line1.addView(star);
            }
            line1.addView(Ui.text(c, Ui.shortDate(m.dateTs), 11, Ui.TEXT_SUB, false));
            box.addView(line1);

            String subject = m.subject;
            if (m.groupCount > 1) subject = "(" + m.groupCount + " 封) " + subject;
            if (m.hasAttachment == 1) subject = subject + "   [附]";
            if (!m.labels.isEmpty()) subject = subject + "   #" + m.labels.split(",")[0];
            box.addView(Ui.text(c, subject, 13.5f, unseen ? Ui.TEXT : Ui.TEXT_MID, unseen));

            String snippet = m.snippet == null || m.snippet.isEmpty() ? "（尚未下载正文）" : m.snippet;
            box.addView(Ui.text(c, snippet, 12, Ui.TEXT_SUB, false));

            outer.addView(box, new LinearLayout.LayoutParams(0,
                    ViewGroup.LayoutParams.WRAP_CONTENT, 1));
            View divider = Ui.divider(c);
            LinearLayout wrapper = Ui.column(c);
            wrapper.addView(outer);
            wrapper.addView(divider);
            return wrapper;
        }
    }
}
