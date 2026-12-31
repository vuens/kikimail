package com.kikimail.app;

import android.app.Application;
import android.os.Handler;
import android.os.Looper;

import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public class App extends Application {

    public static App I;
    public Db db;
    public final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService pool = Executors.newFixedThreadPool(4);
    /** 主界面是否在前台：前台收信只响一声，后台定时任务才弹通知。 */
    public static boolean foreground = false;

    @Override
    public void onCreate() {
        super.onCreate();
        I = this;
        db = new Db(this);
        Notifier.ensureChannels(this);
        MailJobService.reschedule(this);
    }

    public static void io(Runnable task) {
        I.pool.execute(task);
    }

    public static void ui(Runnable task) {
        I.main.post(task);
    }

    /** 取账户明文密码：库里存的是 AES 密文，这里统一解密。 */
    public static String password(Db.Account account) {
        if (account == null) return "";
        String plain = Crypto.decrypt(I, account.secret);
        return plain.isEmpty() ? account.secret : plain;
    }
}
