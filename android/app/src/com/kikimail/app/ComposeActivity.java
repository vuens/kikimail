package com.kikimail.app;

import android.app.Activity;
import android.graphics.Color;
import android.os.Bundle;
import android.text.InputType;
import android.view.ViewGroup;
import android.widget.ArrayAdapter;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Spinner;
import android.widget.TextView;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

/** 写邮件 / 回复 / 转发。 */
public class ComposeActivity extends Activity {

    private Db db;
    private Spinner fromSpinner;
    private EditText toEdit;
    private EditText ccEdit;
    private EditText subjectEdit;
    private EditText bodyEdit;
    private TextView status;
    private List<Db.Account> accounts = new ArrayList<>();
    private String quoteText = "";

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        Ui.prepare(this);
        super.onCreate(savedInstanceState);
        Ui.statusBar(this);
        db = App.I.db;
        accounts = db.accounts();
        if (accounts.isEmpty()) {
            Ui.toast(this, "请先添加一个邮箱账户");
            finish();
            return;
        }
        buildUi();
        applyIntent();
    }

    private void buildUi() {
        LinearLayout root = Ui.column(this);
        root.setBackgroundColor(Ui.BG);

        LinearLayout head = Ui.row(this);
        head.setBackgroundColor(Ui.ACCENT);
        head.setPadding(Ui.dp(this, 14), Ui.dp(this, 10), Ui.dp(this, 14), Ui.dp(this, 10));
        TextView cancel = Ui.text(this, "‹ 取消", 16, Color.WHITE, true);
        cancel.setOnClickListener(v -> finish());
        head.addView(cancel, new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1));
        TextView title = Ui.text(this, "写邮件", 16, Color.WHITE, true);
        head.addView(title);
        root.addView(head);

        LinearLayout form = Ui.column(this);
        form.setPadding(Ui.dp(this, 14), Ui.dp(this, 10), Ui.dp(this, 14), Ui.dp(this, 8));
        form.setBackgroundColor(Ui.CARD);

        LinearLayout fromRow = Ui.row(this);
        fromRow.addView(Ui.text(this, "发件人", 13, Ui.TEXT_MID, false));
        fromSpinner = new Spinner(this);
        List<String> labels = new ArrayList<>();
        for (Db.Account a : accounts) labels.add(a.label());
        fromSpinner.setAdapter(new ArrayAdapter<>(this,
                android.R.layout.simple_spinner_dropdown_item, labels));
        LinearLayout.LayoutParams sp = new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1);
        sp.leftMargin = Ui.dp(this, 8);
        fromRow.addView(fromSpinner, sp);
        form.addView(fromRow);

        toEdit = Ui.input(this, "收件人，多个地址用逗号分隔");
        ccEdit = Ui.input(this, "抄送（可选）");
        subjectEdit = Ui.input(this, "主题");
        bodyEdit = Ui.input(this, "正文…");
        bodyEdit.setSingleLine(false);
        bodyEdit.setMinLines(6);
        bodyEdit.setGravity(android.view.Gravity.TOP | android.view.Gravity.START);
        bodyEdit.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE);
        toEdit.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_EMAIL_ADDRESS);
        ccEdit.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_EMAIL_ADDRESS);

        form.addView(toEdit);
        form.addView(ccEdit);
        form.addView(subjectEdit);

        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(Ui.CARD);
        scroll.addView(form);
        root.addView(scroll, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 3));

        ScrollView bodyScroll = new ScrollView(this);
        bodyScroll.setBackgroundColor(Ui.CARD);
        bodyScroll.setPadding(Ui.dp(this, 14), Ui.dp(this, 6), Ui.dp(this, 14), Ui.dp(this, 6));
        bodyScroll.addView(bodyEdit);
        root.addView(bodyScroll, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 5));

        status = Ui.text(this, "", 11.5f, Ui.TEXT_SUB, false);
        status.setPadding(Ui.dp(this, 16), Ui.dp(this, 2), Ui.dp(this, 16), Ui.dp(this, 4));
        root.addView(status);

        LinearLayout bottom = Ui.row(this);
        bottom.setBackgroundColor(Ui.CARD);
        bottom.setPadding(Ui.dp(this, 12), Ui.dp(this, 6), Ui.dp(this, 12), Ui.dp(this, 6));
        TextView send = Ui.text(this, "发送", 15, Color.WHITE, true);
        send.setGravity(android.view.Gravity.CENTER);
        send.setBackground(Ui.bg(Ui.ACCENT, 10, this));
        send.setPadding(0, Ui.dp(this, 11), 0, Ui.dp(this, 11));
        send.setOnClickListener(v -> send());
        bottom.addView(send, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        root.addView(bottom);

        setContentView(root);
    }

    private void applyIntent() {
        long accountId = getIntent().getLongExtra("account_id", 0);
        if (accountId > 0) {
            for (int i = 0; i < accounts.size(); i++) {
                if (accounts.get(i).id == accountId) {
                    fromSpinner.setSelection(i);
                    break;
                }
            }
        }
        String to = getIntent().getStringExtra("to");
        if (to != null) toEdit.setText(to);
        String subject = getIntent().getStringExtra("subject");
        if (subject != null) subjectEdit.setText(subject);
        String from = getIntent().getStringExtra("quote_from");
        String date = getIntent().getStringExtra("quote_date");
        String text = getIntent().getStringExtra("quote_text");
        if (from != null || text != null) {
            quoteText = "\n\n---------- 原邮件 ----------\n"
                    + (from == null ? "" : from) + " " + (date == null ? "" : date) + "\n"
                    + (text == null ? "" : text);
            bodyEdit.setText(quoteText.equals("") ? "" : "\n" + quoteText);
        }
        toEdit.requestFocus();
    }

    private static List<String> split(String text) {
        List<String> out = new ArrayList<>();
        if (text == null) return out;
        for (String part : text.split("[,;，；\\s]+")) {
            String value = part.trim();
            if (!value.isEmpty()) out.add(value);
        }
        return out;
    }

    private void send() {
        int index = fromSpinner.getSelectedItemPosition();
        if (index < 0 || index >= accounts.size()) {
            status.setText("没有可用的发件账户");
            return;
        }
        final Db.Account acc = accounts.get(index);
        List<String> to = split(toEdit.getText().toString());
        if (to.isEmpty()) {
            status.setText("请填写收件人");
            return;
        }
        final Smtp.Message msg = new Smtp.Message();
        msg.from = acc.email;
        msg.fromName = acc.displayName;
        msg.to = to;
        msg.cc = split(ccEdit.getText().toString());
        msg.subject = subjectEdit.getText().toString().trim();
        if (msg.subject.isEmpty()) msg.subject = "（无主题）";
        String body = bodyEdit.getText().toString();
        if (acc.signature != null && !acc.signature.trim().isEmpty()) {
            body = body + "\n\n" + acc.signature.trim();
        }
        msg.text = body;
        msg.html = "<div style=\"font-family:sans-serif;font-size:15px;line-height:1.7\">"
                + body.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                .replace("\n", "<br>") + "</div>";
        status.setText("正在发送…");
        App.io(() -> {
            Sync.SendResult result = Sync.send(db, acc, msg);
            App.ui(() -> {
                if (result.ok) {
                    Ui.toast(this, "已发送");
                    finish();
                } else {
                    status.setText("发送失败：" + result.error);
                }
            });
        });
    }

    @Override
    public void onBackPressed() {
        super.onBackPressed();
    }

    @Override
    public String toString() {
        return String.format(Locale.CHINA, "Compose(%d accounts)", accounts.size());
    }
}
