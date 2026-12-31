package com.kikimail.app;

import java.util.Locale;

/** 常见邮箱服务商的服务器预设。 */
public class Presets {

    public static class P {
        public String imapHost = "", smtpHost = "", label = "";
        public int imapPort = 993, smtpPort = 465, starttls = 0;
        public boolean known = false;
    }

    public static P guess(String email) {
        P p = new P();
        String domain = "";
        int at = email == null ? -1 : email.indexOf('@');
        if (at >= 0) domain = email.substring(at + 1).trim().toLowerCase(Locale.US);
        switch (domain) {
            case "gmail.com":
            case "googlemail.com":
                p.label = "Gmail";
                p.imapHost = "imap.gmail.com";
                p.smtpHost = "smtp.gmail.com";
                p.known = true;
                break;
            case "outlook.com":
            case "live.com":
            case "hotmail.com":
            case "msn.com":
                p.label = "Outlook";
                p.imapHost = "outlook.office365.com";
                p.smtpHost = "smtp-mail.outlook.com";
                p.smtpPort = 587;
                p.starttls = 1;
                p.known = true;
                break;
            case "qq.com":
            case "foxmail.com":
                p.label = "QQ 邮箱";
                p.imapHost = "imap.qq.com";
                p.smtpHost = "smtp.qq.com";
                p.known = true;
                break;
            case "163.com":
                p.label = "网易 163";
                p.imapHost = "imap.163.com";
                p.smtpHost = "smtp.163.com";
                p.known = true;
                break;
            case "126.com":
                p.label = "网易 126";
                p.imapHost = "imap.126.com";
                p.smtpHost = "smtp.126.com";
                p.known = true;
                break;
            case "yeah.net":
                p.label = "网易 yeah";
                p.imapHost = "imap.yeah.net";
                p.smtpHost = "smtp.yeah.net";
                p.known = true;
                break;
            case "icloud.com":
            case "me.com":
                p.label = "iCloud";
                p.imapHost = "imap.mail.me.com";
                p.smtpHost = "smtp.mail.me.com";
                p.smtpPort = 587;
                p.starttls = 1;
                p.known = true;
                break;
            case "sina.com":
                p.label = "新浪邮箱";
                p.imapHost = "imap.sina.com";
                p.smtpHost = "smtp.sina.com";
                p.known = true;
                break;
            case "139.com":
                p.label = "移动 139";
                p.imapHost = "imap.139.com";
                p.smtpHost = "smtp.139.com";
                p.known = true;
                break;
            default:
                if (!domain.isEmpty()) {
                    p.label = domain;
                    p.imapHost = "imap." + domain;
                    p.smtpHost = "smtp." + domain;
                }
                break;
        }
        return p;
    }

    public static String hint(String email) {
        P p = guess(email);
        if ("Gmail".equals(p.label)) return "Gmail 需要先开两步验证，再用「应用专用密码」登录。";
        if ("Outlook".equals(p.label)) return "微软已停用基本认证，请在账户安全里生成「应用密码」。";
        if (p.label.startsWith("QQ")) return "密码请填 QQ 邮箱设置里生成的「授权码」。";
        if (p.label.startsWith("网易")) return "密码请填网易邮箱的「客户端授权密码」。";
        if ("iCloud".equals(p.label)) return "请使用 Apple ID 的「App 专用密码」。";
        return "自定义 IMAP 账户，请确认服务器地址与端口。";
    }
}
