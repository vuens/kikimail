package com.kikimail.app;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Context;
import android.content.res.Configuration;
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

/** 手写 UI 的小工具（不用 XML 布局，省掉资源编译环节）。三种外观：明亮 / 暗黑 / 跟随系统。 */
public class Ui {

    public static final String MODE_LIGHT = "light";
    public static final String MODE_DARK = "dark";
    public static final String MODE_AUTO = "auto";
    public static final String[] MODE_KEYS = {MODE_LIGHT, MODE_DARK, MODE_AUTO};
    public static final String[] MODE_LABELS = {"明亮", "暗黑", "跟随系统"};

    // 下面这些颜色会随主题变，界面首次构建前必须先调 prepare()
    public static int ACCENT = 0xFF2F6FED;
    public static int ACCENT_DARK = 0xFF1F57C8;
    public static int BG = 0xFFEEF2F8;
    public static int CARD = 0xFFFFFFFF;
    public static int ROW_ALT = 0xFFF7FAFF;
    public static int TEXT = 0xFF1E2430;
    public static int TEXT_MID = 0xFF59647A;
    public static int TEXT_SUB = 0xFF8A94A6;
    public static int BORDER = 0xFFE2E8F2;
    public static int STAR = 0xFFF0A020;
    public static int DANGER = 0xFFD93025;

    private static boolean darkMode = false;

    // ------------------------------------------------------------ 主题
    public static boolean isDark() {
        return darkMode;
    }

    public static String mode(Context c) {
        try {
            String value = App.I.db.setting("theme", MODE_AUTO);
            for (String key : MODE_KEYS) if (key.equals(value)) return key;
        } catch (Exception ignored) {
        }
        return MODE_AUTO;
    }

    public static void saveMode(Context c, String mode) {
        String value = MODE_AUTO;
        for (String key : MODE_KEYS) if (key.equals(mode)) value = key;
        try {
            App.I.db.setSetting("theme", value);
        } catch (Exception ignored) {
        }
    }

    /** 系统现在是不是深色（跟随系统用）。 */
    public static boolean systemDark(Context c) {
        int mode = c.getResources().getConfiguration().uiMode & Configuration.UI_MODE_NIGHT_MASK;
        return mode == Configuration.UI_MODE_NIGHT_YES;
    }

    /** 按偏好 + 系统设置算出最终该用深色还是浅色。 */
    public static boolean resolveDark(Context c) {
        String mode = mode(c);
        if (MODE_LIGHT.equals(mode)) return false;
        if (MODE_DARK.equals(mode)) return true;
        return systemDark(c);
    }

    public static void apply(boolean dark) {
        darkMode = dark;
        ACCENT = dark ? 0xFF5B8CFF : 0xFF2F6FED;
        ACCENT_DARK = dark ? 0xFF7BA3FF : 0xFF1F57C8;
        BG = dark ? 0xFF161A21 : 0xFFEEF2F8;
        CARD = dark ? 0xFF1F232C : 0xFFFFFFFF;
        ROW_ALT = dark ? 0xFF1B2027 : 0xFFF7FAFF;
        TEXT = dark ? 0xFFE6EAF2 : 0xFF1E2430;
        TEXT_MID = dark ? 0xFFAAB4C6 : 0xFF59647A;
        TEXT_SUB = dark ? 0xFF7D879A : 0xFF8A94A6;
        BORDER = dark ? 0xFF2E3542 : 0xFFE2E8F2;
        STAR = dark ? 0xFFF2B544 : 0xFFF0A020;
        DANGER = dark ? 0xFFFF6B60 : 0xFFD93025;
    }

    /** 每个 Activity 的 onCreate 第一句：定主题 + 定配色，必须在 setContentView 之前。 */
    public static void prepare(Activity activity) {
        boolean dark = resolveDark(activity);
        activity.setTheme(dark
                ? android.R.style.Theme_Material_NoActionBar
                : android.R.style.Theme_Material_Light_NoActionBar);
        apply(dark);
    }

    /** 主界面提供的外观选择框。 */
    public static void showThemeDialog(final Activity activity, final Runnable onChanged) {
        String current = mode(activity);
        int checked = 2;
        for (int i = 0; i < MODE_KEYS.length; i++) if (MODE_KEYS[i].equals(current)) checked = i;
        new AlertDialog.Builder(activity)
                .setTitle("外观风格")
                .setSingleChoiceItems(MODE_LABELS, checked, (dialog, which) -> {
                    saveMode(activity, MODE_KEYS[which]);
                    dialog.dismiss();
                    if (onChanged != null) onChanged.run();
                })
                .setNegativeButton("取消", null)
                .show();
    }

    // ------------------------------------------------------------ 基础控件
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
        e.setTextColor(TEXT);
        e.setHintTextColor(TEXT_SUB);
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
        b.setBackground(primary ? bg(ACCENT, 8, c) : bordered(CARD, 8, BORDER, c));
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
        activity.getWindow().setStatusBarColor(isDark() ? BG : ACCENT_DARK);
        activity.getWindow().setNavigationBarColor(isDark() ? BG : Color.WHITE);
    }

    // ------------------------------------------------------------ 文本与日期
    public static String hex(int color) {
        return String.format("#%06X", 0xFFFFFF & color);
    }

    /** 把邮件 HTML 正文套进一个跟当前主题一致的文档壳。 */
    public static String htmlDocument(String html, String extraCss) {
        return "<!doctype html><html><head><meta name='viewport'"
                + " content='width=device-width,initial-scale=1'>"
                + "<style>body{font-size:15px;line-height:1.7;color:" + hex(TEXT)
                + ";background:" + hex(CARD) + ";margin:12px;}"
                + "img{max-width:100%;height:auto}a{color:" + hex(ACCENT) + "}"
                + "blockquote{color:" + hex(TEXT_SUB) + ";border-left:3px solid " + hex(BORDER)
                + ";margin-left:4px;padding-left:10px}"
                + "pre{white-space:pre-wrap}" + (extraCss == null ? "" : extraCss)
                + "</style></head><body>" + html + "</body></html>";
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
