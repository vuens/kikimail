package com.kikimail.app;

import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.ComponentName;
import android.content.Context;

import java.util.List;

/**
 * 后台定时收取：安卓允许的最小周期是 15 分钟，到点扫一遍所有账户，有新邮件就弹通知。
 * 应用正在前台时不跑（前台自己点一下或打开就收了，避免两边同时同步同一个账户）。
 */
public class MailJobService extends JobService {

    private static final int JOB_ID = 0x4B4A;
    private static final long PERIOD = 15L * 60L * 1000L;

    /** 按设置决定排不排这个定时任务：设置里关了「后台定时收取」就撤掉。 */
    public static void reschedule(Context c) {
        try {
            JobScheduler js = (JobScheduler) c.getSystemService(Context.JOB_SCHEDULER_SERVICE);
            if (js == null) return;
            js.cancel(JOB_ID);
            if (!Notifier.autoSyncOn(c)) return;
            JobInfo info = new JobInfo.Builder(JOB_ID, new ComponentName(c, MailJobService.class))
                    .setPeriodic(PERIOD)
                    .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                    .setPersisted(true)
                    .build();
            js.schedule(info);
        } catch (Exception ignored) {
        }
    }

    @Override
    public boolean onStartJob(final JobParameters params) {
        if (App.foreground) {
            jobFinished(params, false);
            return false;
        }
        final Context ctx = getApplicationContext();
        new Thread(() -> {
            try {
                Db db = Notifier.db(ctx);
                // 通知只看「收件箱」里的新增：垃圾邮件、已删除夹新收的信只落库，不弹窗
                int inboxNew = 0;
                String from = "";
                String subject = "";
                List<Db.Account> accounts = db.accounts();

                // 一、常用账户（★）先快收一遍收件箱：只摸一个夹、连上就收、收完就断，
                //     间隔按设置里的 quick_sync_min（15/30/60 分钟）。job 本身最短 15 分钟一轮，
                //     所以用时间戳判断这一轮该不该做快收。
                java.util.List<Long> pins = db.pinnedAccountIds();
                int quickMin = 15;
                try {
                    quickMin = Integer.parseInt(db.setting("quick_sync_min", "15"));
                } catch (NumberFormatException ignored) {
                }
                if (quickMin < 15) quickMin = 15;
                long lastQuick = 0;
                try {
                    lastQuick = Long.parseLong(db.setting("quick_last_ts", "0"));
                } catch (NumberFormatException ignored) {
                }
                long now = System.currentTimeMillis();
                if (!pins.isEmpty() && now - lastQuick >= quickMin * 60_000L) {
                    for (Db.Account a : accounts) {
                        if (!pins.contains(a.id)) continue;
                        Sync.Result r = Sync.syncAccount(db, a, a.syncDays <= 0 ? 30 : a.syncDays, true, null);
                        if (r.inboxNew > 0) {
                            inboxNew += r.inboxNew;
                            if (r.latestSubject != null && !r.latestSubject.isEmpty()) {
                                from = r.latestFrom;
                                subject = r.latestSubject;
                            }
                        }
                    }
                    db.setSetting("quick_last_ts", String.valueOf(now));
                }

                // 二、整轮全量同步（每个账户的所有夹）
                for (Db.Account a : accounts) {
                    Sync.Result r = Sync.syncAccount(db, a, a.syncDays <= 0 ? 30 : a.syncDays, null);
                    if (r.inboxNew > 0) {
                        inboxNew += r.inboxNew;
                        if (r.latestSubject != null && !r.latestSubject.isEmpty()) {
                            from = r.latestFrom;
                            subject = r.latestSubject;
                        }
                    }
                }
                if (inboxNew > 0) Notifier.newMail(ctx, inboxNew, from, subject);
            } catch (Exception ignored) {
            } finally {
                jobFinished(params, false);
            }
        }, "km-mail-job").start();
        return true;
    }

    @Override
    public boolean onStopJob(JobParameters params) {
        return false;
    }
}
