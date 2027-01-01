package com.kikimail.app;

import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Calendar;
import java.util.Date;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/** 同步编排：拉取服务器 → 入库 → 跑规则。 */
public class Sync {

    public interface Progress {
        void onProgress(String text);
    }

    public static class Result {
        public int newCount;
        /** 其中「收件箱」里的新增数：只有这个数才该弹新邮件提醒，垃圾邮件/已删除夹进来的不算。 */
        public int inboxNew;
        /** 这次新到的收件箱邮件里最新那封的发件人与主题（给通知正文用）。 */
        public String latestFrom = "";
        public String latestSubject = "";
        /** 这次把多少封「本地已删」的删除同步到了服务器。 */
        public int pushed;
        public String error = "";
        public boolean ok() {
            return error == null || error.isEmpty();
        }
    }

    public static class SendResult {
        public boolean ok;
        public String error = "";
    }

    private static final String[] SYNC_ROLES = {"inbox", "sent", "drafts", "junk", "trash"};

    /** 统一的 IMAP 登录：授权账户走 XOAUTH2，其余用密码/授权码。 */
    static Imap.Reply imapLogin(Imap imap, Db.Account acc) throws Exception {
        String user = acc.username.isEmpty() ? acc.email : acc.username;
        if (acc.oauth != null && !acc.oauth.isEmpty()) {
            return imap.authXoauth2(user, OAuth.accessToken(App.I, acc));
        }
        return imap.login(user, App.password(acc));
    }

    static boolean hasOAuth(Db.Account acc) {
        return acc != null && acc.oauth != null && !acc.oauth.isEmpty();
    }

    public static Result syncAccount(Db db, Db.Account acc, int days, Progress cb) {
        return syncAccount(db, acc, days, false, cb);
    }

    /**
     * 同步一个账户。
     *
     * @param inboxOnly true 时只收「收件箱」一个夹、也不推本地删除 —— 常用账户的快速轮询走这条，
     *                  连上就收、收完就断，比整轮 sync 快一个数量级。
     */
    public static Result syncAccount(Db db, Db.Account acc, int days, boolean inboxOnly, Progress cb) {
        Result result = new Result();
        Imap imap = new Imap();
        try {
            if (cb != null) cb.onProgress("连接 " + acc.email + " …");
            imap.connect(acc.imapHost, acc.imapPort, 30000);
            Imap.Reply login = imapLogin(imap, acc);
            if (!login.ok) {
                result.error = friendly(login.joined());
                return result;
            }
            List<String> names = imap.listFolders();
            Map<String, Db.Folder> folders = new LinkedHashMap<>();
            for (String name : names) {
                String role = Imap.detectRole(name);
                String display = displayName(name, role);
                long fid = db.ensureFolder(acc.id, name, display, role);
                Db.Folder f = new Db.Folder();
                f.id = fid;
                f.accountId = acc.id;
                f.name = name;
                f.display = display;
                f.role = role;
                folders.put(name, f);
            }
            List<Db.Rule> rules = db.rules();
            String since = new SimpleDateFormat("dd-MMM-yyyy", Locale.US)
                    .format(sinceDate(days));

            for (Db.Folder folder : folders.values()) {
                if (!contains(SYNC_ROLES, folder.role)) continue;
                if (inboxOnly && !"inbox".equals(folder.role)) continue;
                if (cb != null) cb.onProgress("收取「" + folder.display + "」…");
                if (!imap.select(folder.name)) continue;
                List<Integer> uids = imap.uidSearch("(SINCE " + since + ")");
                List<Integer> have = db.existingUids(folder.id);
                // 本地已删的那些（墓碑）不能再当新增收回来，否则每轮同步都要重抓一遍
                java.util.Set<Integer> dead = db.deletedUids(acc.id, folder.name);
                List<Integer> fresh = new ArrayList<>();
                for (Integer uid : uids) if (!have.contains(uid) && !dead.contains(uid)) fresh.add(uid);
                for (int i = 0; i < fresh.size(); i += 40) {
                    List<Integer> chunk = fresh.subList(i, Math.min(fresh.size(), i + 40));
                    for (Imap.Header h : imap.fetchHeaders(chunk)) {
                        Db.Mail mail = toMail(acc, folder, h);
                        if (db.isDeletedLocally(acc.id, mail.messageId)) {
                            // 本地已经删了、服务器上还留着：记一笔墓碑就别再搬回收件箱
                            db.addDeletedUid(acc.id, folder.name, h.uid);
                            continue;
                        }
                        boolean isNew = db.upsertMessage(mail);
                        if (isNew) result.newCount++;
                        if (isNew && "inbox".equals(folder.role)) {
                            result.inboxNew++;
                            String who = mail.fromName == null || mail.fromName.trim().isEmpty()
                                    ? mail.fromAddr : mail.fromName;
                            result.latestFrom = who == null ? "" : who;
                            result.latestSubject = mail.subject == null ? "" : mail.subject;
                        }
                        if (isNew && "inbox".equals(folder.role) && !rules.isEmpty()) {
                            Rules.apply(db, rules, mail);
                        }
                    }
                }
            }
            // 本地删除也推到服务器：服务器收件箱不能一直比本地多一大截（快速轮询不干这个活）
            if (!inboxOnly) {
                try {
                    result.pushed = pushDeletes(db, acc, imap, db.folderByRole(acc.id, "trash"), cb);
                } catch (Exception ignored) {
                }
            }
            if (cb != null) {
                cb.onProgress("完成，新增 " + result.newCount + " 封"
                        + (result.pushed > 0 ? "，删除同步 " + result.pushed + " 封" : ""));
            }
        } catch (Exception e) {
            result.error = friendly(String.valueOf(e.getMessage()));
        } finally {
            imap.close();
        }
        return result;
    }

    /** 把「本地已删、服务器上还留着」的邮件在服务器上也删掉：普通文件夹搬进回收站，回收站里的彻底删。 */
    static int pushDeletes(Db db, Db.Account acc, Imap imap, Db.Folder trash, Progress cb) {
        int moved = 0;
        LinkedHashMap<String, List<Integer>> groups = db.deletedUidGroups(acc.id, true);
        int total = 0;
        for (List<Integer> v : groups.values()) total += v.size();
        if (total == 0) return 0;
        int done = 0;
        for (Map.Entry<String, List<Integer>> e : groups.entrySet()) {
            String name = e.getKey();
            List<Integer> uids = e.getValue();
            try {
                if (!imap.select(name)) continue;
            } catch (Exception ex) {
                continue;
            }
            boolean goTrash = trash != null && !trash.name.equals(name);
            for (int i = 0; i < uids.size(); i += 200) {
                List<Integer> part = uids.subList(i, Math.min(uids.size(), i + 200));
                done += part.size();
                if (cb != null) cb.onProgress("同步删除到服务器 " + done + "/" + total + " …");
                boolean ok = false;
                if (goTrash) {
                    try {
                        ok = imap.moveUids(part, trash.name);
                    } catch (Exception ex) {
                        ok = false;
                    }
                }
                if (!ok) {
                    // 回退：逐个 COPY 到回收站，再统一删原件；COPY 失败说明服务器上已经没这封了
                    List<Integer> todo = new ArrayList<>();
                    for (Integer uid : part) {
                        boolean copied = true;
                        if (goTrash) {
                            try {
                                copied = imap.copyTo(uid, trash.name);
                            } catch (Exception ex) {
                                copied = false;
                            }
                        }
                        if (!copied) continue;
                        todo.add(uid);
                    }
                    if (!todo.isEmpty()) {
                        try {
                            if (!imap.deleteUids(todo)) continue;
                        } catch (Exception ex) {
                            continue;
                        }
                    }
                }
                db.markDeletedPushed(acc.id, name, part);
                moved += part.size();
            }
        }
        return moved;
    }

    private static Db.Mail toMail(Db.Account acc, Db.Folder folder, Imap.Header h) {        Map<String, String> headers = Mime.parseHeaders(h.rawHeaders);
        Db.Mail m = new Db.Mail();
        m.accountId = acc.id;
        m.folderId = folder.id;
        m.uid = h.uid;
        m.messageId = headers.containsKey("message-id") ? headers.get("message-id") : "";
        String subject = Mime.decodeHeader(headers.get("subject"));
        m.subject = subject == null || subject.trim().isEmpty() ? "（无主题）" : subject;
        String[] from = Mime.parseAddress(headers.get("from"));
        m.fromName = from[0];
        m.fromAddr = from[1];
        m.to = Mime.decodeHeader(headers.get("to"));
        m.cc = Mime.decodeHeader(headers.get("cc"));
        m.dateTs = Mime.parseDate(headers.get("date"));
        if (m.dateTs == 0) m.dateTs = System.currentTimeMillis();
        m.size = h.size;
        m.seen = h.seen ? 1 : 0;
        m.flagged = h.flagged ? 1 : 0;
        m.hasAttachment = h.hasAttachment ? 1 : 0;
        m.snippet = "";
        m.threadKey = Mime.threadKey(m.subject, m.messageId);
        return m;
    }

    /** 取正文。 */
    public static String fetchBody(Db db, Db.Mail mail, Db.Account acc) {
        Imap imap = new Imap();
        try {
            imap.connect(acc.imapHost, acc.imapPort, 30000);
            Imap.Reply login = imapLogin(imap, acc);
            if (!login.ok) return friendly(login.joined());
            Db.Folder folder = db.folder(mail.folderId);
            if (folder == null) return "找不到邮件所在文件夹";
            if (!imap.select(folder.name)) return "无法打开文件夹 " + folder.name;
            byte[] raw = imap.fetchRaw(mail.uid);
            if (raw.length == 0) return "服务器没有返回这封邮件";
            Mime.Parsed parsed = Mime.parse(raw);
            StringBuilder names = new StringBuilder();
            for (Mime.Part part : parsed.attachments) {
                if (names.length() > 0) names.append('|');
                names.append(part.filename);
            }
            db.saveBody(mail.id, parsed.text, parsed.html, parsed.snippet, names.toString());
            return "";
        } catch (Exception e) {
            return friendly(String.valueOf(e.getMessage()));
        } finally {
            imap.close();
        }
    }

    /** 发信，成功后按需保存到已发送。 */
    public static SendResult send(Db db, Db.Account acc, Smtp.Message msg) {
        SendResult r = new SendResult();
        Smtp smtp = new Smtp();
        try {
            byte[] raw = Smtp.buildRaw(msg);
            smtp.connect(acc.smtpHost, acc.smtpPort, acc.starttls == 1, 45000);
            String user = acc.username.isEmpty() ? acc.email : acc.username;
            if (hasOAuth(acc)) {
                smtp.authXoauth2(user, OAuth.accessToken(App.I, acc));
            } else {
                smtp.login(user, App.password(acc));
            }
            List<String> rcpts = new ArrayList<>(msg.to);
            rcpts.addAll(msg.cc);
            smtp.sendRaw(msg.from, rcpts, raw);
            r.ok = true;
        } catch (Exception e) {
            r.error = friendly(String.valueOf(e.getMessage()));
        } finally {
            smtp.quit();
        }
        if (!r.ok) return r;

        // 本地留档 + 服务器 APPEND
        Db.Folder sent = db.folderByRole(acc.id, "sent");
        if (sent != null) {
            Db.Mail m = new Db.Mail();
            m.accountId = acc.id;
            m.folderId = sent.id;
            m.uid = (int) (-(System.currentTimeMillis() / 1000));
            m.subject = msg.subject;
            m.fromName = acc.displayName;
            m.fromAddr = msg.from;
            m.to = join(msg.to);
            m.cc = join(msg.cc);
            m.dateTs = System.currentTimeMillis();
            m.seen = 1;
            m.snippet = Mime.snippet(msg.text);
            m.bodyText = msg.text;
            m.bodyHtml = msg.html;
            m.threadKey = Mime.threadKey(msg.subject, "");
            db.upsertMessage(m);
            if (acc.imapHost != null && !acc.imapHost.isEmpty()) {
                Imap imap = new Imap();
                try {
                    imap.connect(acc.imapHost, acc.imapPort, 30000);
                    if (imapLogin(imap, acc).ok) {
                        imap.append(sent.name, Smtp.buildRaw(msg), true);
                    }
                } catch (Exception ignored) {
                } finally {
                    imap.close();
                }
            }
        }
        return r;
    }

    // ------------------------------------------------------------ 工具
    private static Date sinceDate(int days) {
        Calendar c = Calendar.getInstance();
        c.add(Calendar.DAY_OF_YEAR, -Math.max(1, days));
        return c.getTime();
    }

    private static boolean contains(String[] arr, String value) {
        for (String s : arr) if (s.equals(value)) return true;
        return false;
    }

    private static String displayName(String name, String role) {
        switch (role) {
            case "inbox":
                return "收件箱";
            case "sent":
                return "已发送";
            case "drafts":
                return "草稿箱";
            case "junk":
                return "垃圾邮件";
            case "trash":
                return "已删除";
            default:
                int slash = Math.max(name.lastIndexOf('/'), name.lastIndexOf('.'));
                return slash >= 0 ? name.substring(slash + 1) : name;
        }
    }

    private static String join(List<String> list) {
        StringBuilder sb = new StringBuilder();
        for (String s : list) {
            if (sb.length() > 0) sb.append(", ");
            sb.append(s);
        }
        return sb.toString();
    }

    public static String friendly(String message) {
        String low = message == null ? "" : message.toLowerCase(Locale.US);
        if (low.contains("授权") || low.contains("oauth")) {
            // 授权相关的中文提示原样给出，别被下面的通用文案盖掉
            return message;
        }
        if (low.contains("auth") || low.contains("login") || low.contains("credentials")) {
            return "登录被拒绝：Outlook 请用「授权登录」，Gmail 用应用专用密码，QQ/163/126 用授权码。";
        }
        if (low.contains("unknownhost") || low.contains("failed to connect") || low.contains("timeout")) {
            return "连不上邮件服务器，请检查网络或服务器地址。";
        }
        return message == null ? "未知错误" : message;
    }
}
