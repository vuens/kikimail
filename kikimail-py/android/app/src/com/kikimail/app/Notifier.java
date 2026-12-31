package com.kikimail.app;

import android.app.Activity;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.media.Ringtone;
import android.media.RingtoneManager;
import android.net.Uri;
import android.os.Build;

/**
 * 新邮件提醒。
 *
 * <p>安卓 8 以后通知渠道的声音属性建好就改不了，所以「有声 / 静音」各占一个渠道，开关只决定用哪个渠道。
 * 勿扰模式直接不发通知；应用在前台时不弹通知，只用一声系统提示音，免得和界面里的提示重复。
 */
public class Notifier {

    public static final String CH_SOUND = "km_mail_sound";
    public static final String CH_QUIET = "km_mail_quiet";
    private static final int NOTE_ID = 0x4B4D;
    private static final int PERM_CODE = 0x4B01;

    static Db db(Context c) {
        return App.I != null ? App.I.db : new Db(c.getApplicationContext());
    }

    /** 设置项：勿扰模式（默认关）。 */
    public static boolean dnd(Context c) {
        return "1".equals(db(c).setting("dnd", "0"));
    }

    /** 设置项：新邮件提示音（默认开）。 */
    public static boolean soundOn(Context c) {
        return "1".equals(db(c).setting("notify_sound", "1"));
    }

    /** 设置项：后台定时收取（默认开）。 */
    public static boolean autoSyncOn(Context c) {
        return "1".equals(db(c).setting("auto_sync", "1"));
    }

    public static void ensureChannels(Context c) {
        if (Build.VERSION.SDK_INT < 26) return;
        NotificationManager nm = (NotificationManager) c.getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm == null) return;
        NotificationChannel loud = new NotificationChannel(CH_SOUND, "新邮件（有声）",
                NotificationManager.IMPORTANCE_HIGH);
        loud.setDescription("收到新邮件时响一声");
        nm.createNotificationChannel(loud);
        NotificationChannel quiet = new NotificationChannel(CH_QUIET, "新邮件（静音）",
                NotificationManager.IMPORTANCE_LOW);
        quiet.setDescription("只弹通知、不出声");
        quiet.setSound(null, null);
        quiet.enableVibration(false);
        nm.createNotificationChannel(quiet);
    }

    public static boolean allowed(Context c) {
        if (Build.VERSION.SDK_INT < 33) return true;
        return c.checkSelfPermission("android.permission.POST_NOTIFICATIONS")
                == PackageManager.PERMISSION_GRANTED;
    }

    /** 第一次进主界面时问一次通知权限；用户拒了也不再骚扰。 */
    public static void askPermission(Activity activity) {
        if (Build.VERSION.SDK_INT >= 33 && !allowed(activity)) {
            activity.requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"}, PERM_CODE);
        }
    }

    /** 前台收到新邮件：只响一声，不占通知栏。 */
    public static void chime(Context c) {
        if (dnd(c) || !soundOn(c)) return;
        try {
            Uri uri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION);
            if (uri == null) uri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM);
            if (uri == null) return;
            Ringtone r = RingtoneManager.getRingtone(c.getApplicationContext(), uri);
            if (r != null) r.play();
        } catch (Exception ignored) {
        }
    }

    /** 后台收到新邮件：弹通知；标题按封数给，正文带最新那封的发件人与主题。 */
    public static void newMail(Context c, int count, String from, String subject) {
        if (dnd(c) || !allowed(c)) return;
        try {
            ensureChannels(c);
            NotificationManager nm = (NotificationManager) c.getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm == null) return;
            Intent intent = new Intent(c, MainActivity.class);
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
            int flags = PendingIntent.FLAG_UPDATE_CURRENT;
            if (Build.VERSION.SDK_INT >= 23) flags |= PendingIntent.FLAG_IMMUTABLE;
            PendingIntent pi = PendingIntent.getActivity(c.getApplicationContext(), 0, intent, flags);

            String title = count == 1 ? "1 封新邮件" : count + " 封新邮件";
            String body = subject == null || subject.isEmpty()
                    ? "有新邮件到了，点开看看"
                    : (from == null || from.isEmpty() ? subject : from + "：" + subject);

            Notification.Builder b = Build.VERSION.SDK_INT >= 26
                    ? new Notification.Builder(c, soundOn(c) ? CH_SOUND : CH_QUIET)
                    : new Notification.Builder(c);
            b.setContentTitle(title)
                    .setContentText(body)
                    .setSmallIcon(android.R.drawable.ic_dialog_email)
                    .setContentIntent(pi)
                    .setAutoCancel(true)
                    .setNumber(count)
                    .setWhen(System.currentTimeMillis());
            if (Build.VERSION.SDK_INT < 26) {
                b.setDefaults(soundOn(c)
                        ? Notification.DEFAULT_SOUND | Notification.DEFAULT_VIBRATE : 0);
            }
            nm.notify(NOTE_ID, b.build());
        } catch (Exception ignored) {
        }
    }

    /** 在读信/回前台后清掉那条常驻的新邮件通知。 */
    public static void clear(Context c) {
        try {
            NotificationManager nm = (NotificationManager) c.getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm != null) nm.cancel(NOTE_ID);
        } catch (Exception ignored) {
        }
    }
}
