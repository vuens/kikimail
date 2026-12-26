package com.kikimail.app;

import android.app.Activity;
import android.content.Context;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

/** 手写 UI 的小工具（不用 XML 布局，省掉资源编译环节）。 */
public class Ui {

    public static final int ACCENT = 0xFF2F6FED;
    public static final int ACCENT_DARK = 0xFF1F57C8;
    public static final int BG = 0xFFEEF2F8;
    public static final int CARD = 0xFFFFFFFF;
    public static final int TEXT = 0xFF1E2430;
    public static final int TEXT_MID = 0xFF59647A;
    public static final int TEXT_SUB = 0xFF8A94A6;
    public static final int BORDER = 0xFFE2E8F2;
    public static final int STAR = 0xFFF0A020;
    public static final int DANGER = 0xFFD93025;

    public static int dp(Context c, float value) {
        return (int) (value * c.getResources().getDisplayMetrics().density + 0.5f);
    }

    public static GradientDrawable bg(int color, float radius, Context c) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(color);
        d.setCornerRadius(dp(c, radius));
        return d;
    }

    public static GradientDrawable bordered(int color, float radius, int strokeColor, Context c) {
        GradientDrawable d = bg(color, radius, c);
        d.setStroke(dp(c, 1), strokeColor);
        return d;
    }

    public static TextView text(Context c, String value, float sp, int color, boolean bold) {
        TextView tv = new TextView(c);
        tv.setText(value);
        tv.setTextSize(sp);
        tv.setTextColor(color);
        if (bold) tv.setTypeface(Typeface.DEFAULT_BOLD);
        tv.setLineSpacing(0, 1.15f);
        return tv;
    }

    public static EditText input(Context c, String hint) {
        EditText e = new EditText(c);
        e.setHint(hint);
        e.setTextSize(14);
        e.setSingleLine(true);
        e.setBackground(bordered(CARD, 8, BORDER, c));
        e.setPadding(dp(c, 12), dp(c, 8), dp(c, 12), dp(c, 8));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.bottomMargin = dp(c, 8);
        e.setLayoutParams(lp);
        return e;
    }

    public static Button button(Context c, String label, boolean primary, View.OnClickListener listener) {
        Button b = new Button(c);
        b.setText(label);
        b.setAllCaps(false);
        b.setTextSize(14);
        b.setTextColor(primary ? Color.WHITE : TEXT);
        b.setBackground(primary ? bg(ACCENT, 8, c) : bordered(0xFFFFFFFF, 8, BORDER, c));
        b.setPadding(dp(c, 14), dp(c, 6), dp(c, 14), dp(c, 6));
        b.setOnClickListener(listener);
        return b;
    }

    public static LinearLayout column(Context c) {
        LinearLayout l = new LinearLayout(c);
        l.setOrientation(LinearLayout.VERTICAL);
        return l;
    }

    public static LinearLayout row(Context c) {
        LinearLayout l = new LinearLayout(c);
        l.setOrientation(LinearLayout.HORIZONTAL);
        l.setGravity(Gravity.CENTER_VERTICAL);
        return l;
    }

    public static View divider(Context c) {
        View v = new View(c);
        v.setBackgroundColor(BORDER);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, Math.max(1, dp(c, 0.7f)));
        v.setLayoutParams(lp);
        return v;
    }

    public static void toast(Context c, String message) {
        Toast.makeText(c, message, Toast.LENGTH_SHORT).show();
    }

    public static void statusBar(Activity activity) {
        activity.getWindow().setStatusBarColor(ACCENT_DARK);
        activity.getWindow().setNavigationBarColor(Color.WHITE);
    }

    public static String shortDate(long ts) {
        if (ts <= 0) return "";
        java.util.Calendar now = java.util.Calendar.getInstance();
        java.util.Calendar then = java.util.Calendar.getInstance();
        then.setTimeInMillis(ts);
        boolean sameDay = now.get(java.util.Calendar.YEAR) == then.get(java.util.Calendar.YEAR)
                && now.get(java.util.Calendar.DAY_OF_YEAR) == then.get(java.util.Calendar.DAY_OF_YEAR);
        java.text.SimpleDateFormat f = new java.text.SimpleDateFormat(
                sameDay ? "HH:mm" : (now.get(java.util.Calendar.YEAR) == then.get(java.util.Calendar.YEAR) ? "MM-dd" : "yyyy-MM-dd"),
                java.util.Locale.CHINA);
        return f.format(new java.util.Date(ts));
    }

    public static String fullDate(long ts) {
        if (ts <= 0) return "";
        return new java.text.SimpleDateFormat("yyyy年MM月dd日 HH:mm", java.util.Locale.CHINA)
                .format(new java.util.Date(ts));
    }
}
