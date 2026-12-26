package com.kikimail.app;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.os.Bundle;
import android.text.method.LinkMovementMethod;
import android.view.ViewGroup;
import android.webkit.WebView;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

/** 阅读邮件。 */
public class MessageActivity extends Activity {

    private Db db;
    private long mailId;
    private Db.Mail mail;
    private WebView web;
    private TextView plain;
    private ScrollView textScroll;
    private TextView subjectView;
    private TextView metaView;
    private TextView attachView;
    private LinearLayout actionRow;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        Ui.statusBar(this);
        db = App.I.db;
        mailId = getIntent().getLongExtra("mail_id", 0);
        mail = db.message(mailId);
        if (mail == null) {
            finish();
            return;
        }
        buildUi();
        if (mail.seen == 0) {
            db.setInt(mail.id, "seen", 1);
            mail.seen = 1;
        }
        render();
        if ((mail.bodyHtml == null || mail.bodyHtml.isEmpty())
                && (mail.bodyText == null || mail.bodyText.isEmpty())) {
            fetchBody();
        }
    }

    private void buildUi() {
        LinearLayout root = Ui.column(this);
        root.setBackgroundColor(Ui.CARD);

        LinearLayout head = Ui.row(this);
        head.setBackgroundColor(Ui.ACCENT);
        head.setPadding(Ui.dp(this, 14), Ui.dp(this, 10), Ui.dp(this, 14), Ui.dp(this, 10));
        TextView back = Ui.text(this, "‹ 返回", 16, Color.WHITE, true);
        back.setOnClickListener(v -> finish());
        head.addView(back);
        root.addView(head);

        LinearLayout header = Ui.column(this);
        header.setPadding(Ui.dp(this, 16), Ui.dp(this, 12), Ui.dp(this, 16), Ui.dp(this, 6));
        subjectView = Ui.text(this, mail.subject, 18, Ui.TEXT, true);
        header.addView(subjectView);
        metaView = Ui.text(this, "", 12, Ui.TEXT_SUB, false);
        metaView.setPadding(0, Ui.dp(this, 6), 0, 0);
        header.addView(metaView);
        attachView = Ui.text(this, "", 12, Ui.ACCENT, false);
        attachView.setPadding(0, Ui.dp(this, 6), 0, 0);
        header.addView(attachView);
        header.addView(Ui.divider(this));

        actionRow = Ui.row(this);
        actionRow.setPadding(0, Ui.dp(this, 8), 0, 0);
        actionRow.addView(smallButton("回复", v -> reply(false)));
        actionRow.addView(smallButton("转发", v -> reply(true)));
        actionRow.addView(smallButton("星标", v -> toggleStar()));
        actionRow.addView(smallButton("删除", v -> delete()));
        header.addView(actionRow);
        root.addView(header);

        web = new WebView(this);
        web.setBackgroundColor(Color.WHITE);
        plain = Ui.text(this, "", 14, Ui.TEXT, false);
        plain.setPadding(Ui.dp(this, 16), Ui.dp(this, 10), Ui.dp(this, 16), Ui.dp(this, 10));
        plain.setMovementMethod(LinkMovementMethod.getInstance());
        plain.setTextIsSelectable(true);

        textScroll = new ScrollView(this);
        textScroll.setBackgroundColor(Color.WHITE);
        textScroll.addView(plain, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        FrameLayout holder = new FrameLayout(this);
        holder.addView(web, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        holder.addView(textScroll, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        root.addView(holder, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1));
        setContentView(root);
    }

    private Button smallButton(String label, android.view.View.OnClickListener listener) {
        Button b = Ui.button(this, label, false, listener);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.rightMargin = Ui.dp(this, 6);
        b.setLayoutParams(lp);
        return b;
    }

    private void render() {
        subjectView.setText(mail.subject);
        String meta = (mail.fromName.isEmpty() ? "" : mail.fromName + " ")
                + "<" + mail.fromAddr + ">   ·   " + Ui.fullDate(mail.dateTs)
                + "\n收件人 " + mail.to + (mail.cc.isEmpty() ? "" : " · 抄送 " + mail.cc)
                + "\n来自 " + mail.accountEmail;
        metaView.setText(meta);
        attachView.setText(mail.attachNames == null || mail.attachNames.isEmpty()
                ? "" : "附件：" + mail.attachNames.replace("|", "、"));
        if (mail.bodyHtml != null && !mail.bodyHtml.isEmpty()) {
            web.setVisibility(android.view.View.VISIBLE);
            textScroll.setVisibility(android.view.View.GONE);
            web.loadDataWithBaseURL(null, wrapHtml(mail.bodyHtml), "text/html", "UTF-8", null);
        } else if (mail.bodyText != null && !mail.bodyText.isEmpty()) {
            web.setVisibility(android.view.View.GONE);
            textScroll.setVisibility(android.view.View.VISIBLE);
            plain.setText(mail.bodyText);
        } else {
            web.setVisibility(android.view.View.GONE);
            textScroll.setVisibility(android.view.View.VISIBLE);
            plain.setText("正在下载正文…");
        }
        Button star = (Button) actionRow.getChildAt(2);
        star.setText(mail.flagged == 1 ? "★ 已加星" : "☆ 星标");
    }

    private String wrapHtml(String html) {
        return "<!doctype html><html><head><meta name='viewport' content='width=device-width,initial-scale=1'>"
                + "<style>body{font-size:15px;line-height:1.7;color:#1e2430;margin:12px;}"
                + "img{max-width:100%;height:auto}a{color:#2f6fed}"
                + "blockquote{color:#59647a;border-left:3px solid #e2e8f2;margin-left:4px;padding-left:10px}"
                + "pre{white-space:pre-wrap}</style></head><body>" + html + "</body></html>";
    }

    private void fetchBody() {
        final Db.Account acc = db.account(mail.accountId);
        if (acc == null) return;
        App.io(() -> {
            String error = Sync.fetchBody(db, mail, acc);
            Db.Mail fresh = db.message(mail.id);
            App.ui(() -> {
                if (fresh == null) return;
                mail = fresh;
                render();
                if (!error.isEmpty()) {
                    plain.setText("正文下载失败：" + error);
                }
            });
        });
    }

    private void reply(boolean forward) {
        Intent intent = new Intent(this, ComposeActivity.class);
        intent.putExtra("account_id", mail.accountId);
        String subject = mail.subject;
        if (forward) {
            if (!subject.matches("(?i)^(fwd|fw|转发)\\s*[:：].*")) subject = "Fwd: " + subject;
            intent.putExtra("to", "");
        } else {
            if (!subject.matches("(?i)^(re|回复)\\s*[:：].*")) subject = "Re: " + subject;
            intent.putExtra("to", mail.fromAddr);
        }
        intent.putExtra("subject", subject);
        intent.putExtra("quote_from", mail.fromName + " <" + mail.fromAddr + ">");
        intent.putExtra("quote_date", Ui.fullDate(mail.dateTs));
        intent.putExtra("quote_text", mail.bodyText == null ? "" : mail.bodyText);
        startActivity(intent);
    }

    private void toggleStar() {
        mail.flagged = mail.flagged == 1 ? 0 : 1;
        db.setInt(mail.id, "flagged", mail.flagged);
        render();
    }

    private void delete() {
        Db.Folder trash = db.folderByRole(mail.accountId, "trash");
        if (trash != null && trash.id != mail.folderId) {
            db.moveMessage(mail.id, trash.id);
        } else {
            db.deleteMessage(mail.id);
        }
        Ui.toast(this, "已删除");
        finish();
    }
}
