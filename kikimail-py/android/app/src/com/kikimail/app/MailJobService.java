package com.kikimail.app;

import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.ComponentName;
import android.content.Context;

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
                int total = 0;
                String from = "";
                String subject = "";
                for (Db.Account a : db.accounts()) {
                    Sync.Result r = Sync.syncAccount(db, a, a.syncDays <= 0 ? 30 : a.syncDays, null);
                    if (r.newCount > 0) {
                        total += r.newCount;
                        if (r.latestSubject != null && !r.latestSubject.isEmpty()) {
                            from = r.latestFrom;
                            subject = r.latestSubject;
                        }
                    }
                }
                if (total > 0) Notifier.newMail(ctx, total, from, subject);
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
