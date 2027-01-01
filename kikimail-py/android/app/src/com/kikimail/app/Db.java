package com.kikimail.app;

import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.database.sqlite.SQLiteOpenHelper;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Set;

/** SQLite 存储，表结构与 Windows 端保持一致。 */
public class Db extends SQLiteOpenHelper {

    public static final String DB_NAME = "kikimail.db";
    public static final int DB_VERSION = 4;

    public static class Account {
        public long id;
        public String email = "", displayName = "", imapHost = "", smtpHost = "";
        public String username = "", secret = "", color = "#2f6fed", signature = "";
        public String oauth = "", oauthSecret = "";
        public int imapPort = 993, smtpPort = 465, starttls = 0, syncDays = 30;

        public String label() {
            return displayName.isEmpty() ? email : displayName + " <" + email + ">";
        }
    }

    public static class Folder {
        public long id;
        public long accountId;
        public String name = "", display = "", role = "custom";
    }

    public static class Mail {
        public long id;
        public long accountId;
        public long folderId;
        public int uid;
        public String messageId = "", subject = "", fromName = "", fromAddr = "";
        public String to = "", cc = "", snippet = "", bodyText = "", bodyHtml = "";
        public String attachNames = "", threadKey = "", labels = "";
        public String accountEmail = "", accountColor = "#2f6fed";
        public long dateTs;
        public int size, seen, flagged, hasAttachment;
        /** 列表聚合时这一行代表了几封（1 = 没合并）。 */
        public int groupCount = 1;
    }

    public static class Rule {
        public long id;
        public String name = "";
        public int enabled = 1, priority = 100, matchAll = 1;
        public Long accountId;
        public String conditions = "[]", actions = "[]";
        public String source = "";
    }

    public Db(Context context) {
        super(context, DB_NAME, null, DB_VERSION);
    }

    @Override
    public void onCreate(SQLiteDatabase db) {
        db.execSQL("CREATE TABLE accounts (id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT UNIQUE,"
                + " display_name TEXT, imap_host TEXT, imap_port INTEGER, smtp_host TEXT,"
                + " smtp_port INTEGER, starttls INTEGER, username TEXT, secret TEXT, color TEXT,"
                + " signature TEXT, sync_days INTEGER, oauth TEXT, oauth_secret TEXT, created_at TEXT)");
        db.execSQL("CREATE TABLE folders (id INTEGER PRIMARY KEY AUTOINCREMENT, account_id INTEGER,"
                + " name TEXT, display TEXT, role TEXT, UNIQUE(account_id, name))");
        db.execSQL("CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, account_id INTEGER,"
                + " folder_id INTEGER, uid INTEGER, message_id TEXT, subject TEXT, from_name TEXT,"
                + " from_addr TEXT, to_addrs TEXT, cc_addrs TEXT, date_ts INTEGER, size INTEGER,"
                + " seen INTEGER, flagged INTEGER, has_attachment INTEGER, attach_names TEXT,"
                + " snippet TEXT, body_text TEXT, body_html TEXT, thread_key TEXT, labels TEXT,"
                + " UNIQUE(account_id, folder_id, uid))");
        db.execSQL("CREATE INDEX idx_msg_folder ON messages(folder_id, date_ts DESC)");
        db.execSQL("CREATE TABLE rules (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, enabled INTEGER,"
                + " priority INTEGER, match_all INTEGER, account_id INTEGER, conditions TEXT, actions TEXT,"
                + " source TEXT)");
        db.execSQL("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)");
        db.execSQL(DELETED_UIDS_DDL);
    }

    /** 墓碑：本地已经删掉的邮件（账号 + 原文件夹 + uid），收信时别再拉回来，也要推到服务器。 */
    private static final String DELETED_UIDS_DDL =
            "CREATE TABLE IF NOT EXISTS deleted_uids (account_id INTEGER NOT NULL,"
                    + " folder_name TEXT NOT NULL, uid INTEGER NOT NULL, pushed INTEGER DEFAULT 0,"
                    + " ts INTEGER DEFAULT 0, PRIMARY KEY(account_id, folder_name, uid))";

    @Override
    public void onUpgrade(SQLiteDatabase db, int oldVersion, int newVersion) {
        if (oldVersion < 2) {
            // 老库补上 OAuth 两列（授权登录用）
            try {
                db.execSQL("ALTER TABLE accounts ADD COLUMN oauth TEXT");
            } catch (Exception ignored) {
            }
            try {
                db.execSQL("ALTER TABLE accounts ADD COLUMN oauth_secret TEXT");
            } catch (Exception ignored) {
            }
        }
        if (oldVersion < 3) {
            // 老库补上 rules.source（规则包用）
            try {
                db.execSQL("ALTER TABLE rules ADD COLUMN source TEXT");
            } catch (Exception ignored) {
            }
        }
        if (oldVersion < 4) {
            // 老库补上墓碑表（本地已删的邮件，收信别拉回来，也要同步到服务器）
            try {
                db.execSQL(DELETED_UIDS_DDL);
            } catch (Exception ignored) {
            }
        }
    }

    // ------------------------------------------------------------ 账户
    public long saveAccount(Account a) {
        ContentValues v = new ContentValues();
        v.put("email", a.email);
        v.put("display_name", a.displayName);
        v.put("imap_host", a.imapHost);
        v.put("imap_port", a.imapPort);
        v.put("smtp_host", a.smtpHost);
        v.put("smtp_port", a.smtpPort);
        v.put("starttls", a.starttls);
        v.put("username", a.username.isEmpty() ? a.email : a.username);
        v.put("secret", a.secret);
        v.put("color", a.color);
        v.put("signature", a.signature);
        v.put("sync_days", a.syncDays);
        v.put("oauth", a.oauth == null ? "" : a.oauth);
        v.put("oauth_secret", a.oauthSecret == null ? "" : a.oauthSecret);
        v.put("created_at", String.valueOf(System.currentTimeMillis()));
        SQLiteDatabase db = getWritableDatabase();
        if (a.id > 0) {
            db.update("accounts", v, "id=?", new String[]{String.valueOf(a.id)});
            return a.id;
        }
        return db.insertWithOnConflict("accounts", null, v, SQLiteDatabase.CONFLICT_REPLACE);
    }

    public List<Account> accounts() {
        List<Account> list = new ArrayList<>();
        Cursor c = getReadableDatabase().rawQuery("SELECT * FROM accounts ORDER BY id", null);
        while (c.moveToNext()) {
            Account a = new Account();
            a.id = c.getLong(c.getColumnIndexOrThrow("id"));
            a.email = str(c, "email");
            a.displayName = str(c, "display_name");
            a.imapHost = str(c, "imap_host");
            a.imapPort = c.getInt(c.getColumnIndexOrThrow("imap_port"));
            a.smtpHost = str(c, "smtp_host");
            a.smtpPort = c.getInt(c.getColumnIndexOrThrow("smtp_port"));
            a.starttls = c.getInt(c.getColumnIndexOrThrow("starttls"));
            a.username = str(c, "username");
            a.secret = str(c, "secret");
            a.color = str(c, "color");
            a.signature = str(c, "signature");
            a.syncDays = c.getInt(c.getColumnIndexOrThrow("sync_days"));
            a.oauth = str(c, "oauth");
            a.oauthSecret = str(c, "oauth_secret");
            list.add(a);
        }
        c.close();
        return list;
    }

    public Account account(long id) {
        for (Account a : accounts()) if (a.id == id) return a;
        return null;
    }

    public void deleteAccount(long id) {
        SQLiteDatabase db = getWritableDatabase();
        db.delete("messages", "account_id=?", new String[]{String.valueOf(id)});
        db.delete("folders", "account_id=?", new String[]{String.valueOf(id)});
        db.delete("accounts", "id=?", new String[]{String.valueOf(id)});
    }

    // ------------------------------------------------------------ 文件夹
    public long ensureFolder(long accountId, String name, String display, String role) {
        SQLiteDatabase db = getWritableDatabase();
        Cursor c = db.rawQuery("SELECT id FROM folders WHERE account_id=? AND name=?",
                new String[]{String.valueOf(accountId), name});
        if (c.moveToFirst()) {
            long id = c.getLong(0);
            c.close();
            ContentValues v = new ContentValues();
            v.put("display", display);
            v.put("role", role);
            db.update("folders", v, "id=?", new String[]{String.valueOf(id)});
            return id;
        }
        c.close();
        ContentValues v = new ContentValues();
        v.put("account_id", accountId);
        v.put("name", name);
        v.put("display", display);
        v.put("role", role);
        return db.insert("folders", null, v);
    }

    public Folder folderByRole(long accountId, String role) {
        Cursor c = getReadableDatabase().rawQuery(
                "SELECT * FROM folders WHERE account_id=? AND role=? LIMIT 1",
                new String[]{String.valueOf(accountId), role});
        Folder f = c.moveToFirst() ? folder(c) : null;
        c.close();
        return f;
    }

    public Folder folder(long id) {
        Cursor c = getReadableDatabase().rawQuery("SELECT * FROM folders WHERE id=?",
                new String[]{String.valueOf(id)});
        Folder f = c.moveToFirst() ? folder(c) : null;
        c.close();
        return f;
    }

    public List<Folder> folders(long accountId) {
        List<Folder> list = new ArrayList<>();
        Cursor c = getReadableDatabase().rawQuery(
                "SELECT * FROM folders WHERE account_id=? ORDER BY id",
                new String[]{String.valueOf(accountId)});
        while (c.moveToNext()) list.add(folder(c));
        c.close();
        return list;
    }

    private Folder folder(Cursor c) {
        Folder f = new Folder();
        f.id = c.getLong(c.getColumnIndexOrThrow("id"));
        f.accountId = c.getLong(c.getColumnIndexOrThrow("account_id"));
        f.name = str(c, "name");
        f.display = str(c, "display");
        f.role = str(c, "role");
        return f;
    }

    /** 统一视图 -> INBOX 的文件夹 id 列表。 */
    public List<Long> inboxFolderIds(Long accountId) {
        List<Long> ids = new ArrayList<>();
        String sql = "SELECT id FROM folders WHERE role='inbox'";
        if (accountId != null) sql += " AND account_id=" + accountId;
        Cursor c = getReadableDatabase().rawQuery(sql, null);
        while (c.moveToNext()) ids.add(c.getLong(0));
        c.close();
        return ids;
    }

    // ------------------------------------------------------------ 邮件
    public List<Integer> existingUids(long folderId) {
        List<Integer> out = new ArrayList<>();
        Cursor c = getReadableDatabase().rawQuery("SELECT uid FROM messages WHERE folder_id=?",
                new String[]{String.valueOf(folderId)});
        while (c.moveToNext()) out.add(c.getInt(0));
        c.close();
        return out;
    }

    /** 返回 true 表示新插入。 */
    public boolean upsertMessage(Mail m) {
        SQLiteDatabase db = getWritableDatabase();
        Cursor c = db.rawQuery("SELECT id FROM messages WHERE account_id=? AND folder_id=? AND uid=?",
                new String[]{String.valueOf(m.accountId), String.valueOf(m.folderId),
                        String.valueOf(m.uid)});
        ContentValues v = new ContentValues();
        v.put("account_id", m.accountId);
        v.put("folder_id", m.folderId);
        v.put("uid", m.uid);
        v.put("message_id", m.messageId);
        v.put("subject", m.subject);
        v.put("from_name", m.fromName);
        v.put("from_addr", m.fromAddr);
        v.put("to_addrs", m.to);
        v.put("cc_addrs", m.cc);
        v.put("date_ts", m.dateTs);
        v.put("size", m.size);
        v.put("seen", m.seen);
        v.put("flagged", m.flagged);
        v.put("has_attachment", m.hasAttachment);
        v.put("attach_names", m.attachNames);
        v.put("snippet", m.snippet);
        v.put("body_text", m.bodyText);
        v.put("body_html", m.bodyHtml);
        v.put("thread_key", m.threadKey.isEmpty() ? Mime.threadKey(m.subject, m.messageId) : m.threadKey);
        v.put("labels", m.labels);
        boolean isNew;
        if (c.moveToFirst()) {
            m.id = c.getLong(0);
            db.update("messages", v, "id=?", new String[]{String.valueOf(m.id)});
            isNew = false;
        } else {
            m.id = db.insert("messages", null, v);
            isNew = true;
        }
        c.close();
        return isNew;
    }

    public Mail message(long id) {
        Cursor c = getReadableDatabase().rawQuery(
                "SELECT m.*, a.email AS account_email, a.color AS account_color FROM messages m "
                        + "JOIN accounts a ON m.account_id=a.id WHERE m.id=?",
                new String[]{String.valueOf(id)});
        Mail m = c.moveToFirst() ? mail(c) : null;
        c.close();
        return m;
    }

    public List<Mail> query(String view, Long accountId, String search, int limit) {
        return query(view, accountId, null, search, limit);
    }

    /**
     * 列表查询。{@code onlyAccounts} 非空时只在这些账户里查（「常用收件箱」用它只算 ★ 设为常用的账户）；
     * 传 null 表示不限账户。
     */
    public List<Mail> query(String view, Long accountId, java.util.Collection<Long> onlyAccounts,
                            String search, int limit) {
        StringBuilder sql = new StringBuilder(
                "SELECT m.*, a.email AS account_email, a.color AS account_color FROM messages m "
                        + "JOIN folders f ON m.folder_id=f.id JOIN accounts a ON m.account_id=a.id WHERE ");
        List<String> args = new ArrayList<>();
        if ("inbox".equals(view)) {
            sql.append("f.role='inbox'");
        } else if ("unread".equals(view)) {
            sql.append("f.role='inbox' AND m.seen=0");
        } else if ("flagged".equals(view)) {
            sql.append("m.flagged=1");
        } else if ("attach".equals(view)) {
            sql.append("f.role='inbox' AND m.has_attachment=1");
        } else if ("junk".equals(view)) {
            sql.append("f.role='junk'");
        } else if ("trash".equals(view)) {
            sql.append("f.role='trash'");
        } else {
            sql.append("f.role<>'trash'");
        }
        if (accountId != null) {
            sql.append(" AND m.account_id=?");
            args.add(String.valueOf(accountId));
        }
        if (onlyAccounts != null) {
            if (onlyAccounts.isEmpty()) return new ArrayList<>();
            sql.append(" AND m.account_id IN (");
            int i = 0;
            for (Long id : onlyAccounts) {
                if (i++ > 0) sql.append(',');
                sql.append('?');
                args.add(String.valueOf(id));
            }
            sql.append(')');
        }
        if (search != null && !search.trim().isEmpty()) {
            Query.Parsed parsed = Query.parse(search);
            if (!parsed.isEmpty()) {
                sql.append(" AND (").append(parsed.where).append(")");
                args.addAll(parsed.args);
            }
        }
        sql.append(" ORDER BY m.date_ts DESC LIMIT ").append(limit);
        List<Mail> list = new ArrayList<>();
        Cursor c = getReadableDatabase().rawQuery(sql.toString(), args.toArray(new String[0]));
        while (c.moveToNext()) list.add(mail(c));
        c.close();
        return list;
    }

    private Mail mail(Cursor c) {
        Mail m = new Mail();
        m.id = c.getLong(c.getColumnIndexOrThrow("id"));
        m.accountId = c.getLong(c.getColumnIndexOrThrow("account_id"));
        m.folderId = c.getLong(c.getColumnIndexOrThrow("folder_id"));
        m.uid = c.getInt(c.getColumnIndexOrThrow("uid"));
        m.messageId = str(c, "message_id");
        m.subject = str(c, "subject");
        m.fromName = str(c, "from_name");
        m.fromAddr = str(c, "from_addr");
        m.to = str(c, "to_addrs");
        m.cc = str(c, "cc_addrs");
        m.dateTs = c.getLong(c.getColumnIndexOrThrow("date_ts"));
        m.size = c.getInt(c.getColumnIndexOrThrow("size"));
        m.seen = c.getInt(c.getColumnIndexOrThrow("seen"));
        m.flagged = c.getInt(c.getColumnIndexOrThrow("flagged"));
        m.hasAttachment = c.getInt(c.getColumnIndexOrThrow("has_attachment"));
        m.attachNames = str(c, "attach_names");
        m.snippet = str(c, "snippet");
        m.bodyText = str(c, "body_text");
        m.bodyHtml = str(c, "body_html");
        m.threadKey = str(c, "thread_key");
        m.labels = str(c, "labels");
        m.accountEmail = str(c, "account_email");
        m.accountColor = str(c, "account_color");
        return m;
    }

    public void saveBody(long id, String text, String html, String snippet, String attachNames) {
        ContentValues v = new ContentValues();
        v.put("body_text", text);
        v.put("body_html", html);
        if (snippet != null) v.put("snippet", snippet);
        if (attachNames != null) v.put("attach_names", attachNames);
        getWritableDatabase().update("messages", v, "id=?", new String[]{String.valueOf(id)});
    }

    public void setInt(long id, String column, int value) {
        ContentValues v = new ContentValues();
        v.put(column, value);
        getWritableDatabase().update("messages", v, "id=?", new String[]{String.valueOf(id)});
    }

    public void deleteMessage(long id) {
        getWritableDatabase().delete("messages", "id=?", new String[]{String.valueOf(id)});
    }

    public void moveMessage(long id, long folderId) {
        ContentValues v = new ContentValues();
        v.put("folder_id", folderId);
        getWritableDatabase().update("messages", v, "id=?", new String[]{String.valueOf(id)});
    }

    // ------------------------------------------------------------ 墓碑（本地已删）
    public void addDeletedUid(long accountId, String folderName, int uid) {
        if (uid <= 0) return;
        SQLiteDatabase db = getWritableDatabase();
        ContentValues v = new ContentValues();
        v.put("account_id", accountId);
        v.put("folder_name", folderName);
        v.put("uid", uid);
        v.put("pushed", 0);
        v.put("ts", System.currentTimeMillis());
        db.insertWithOnConflict("deleted_uids", null, v, SQLiteDatabase.CONFLICT_REPLACE);
    }

    public void addDeletedUids(long accountId, String folderName, List<Integer> uids) {
        SQLiteDatabase db = getWritableDatabase();
        db.beginTransaction();
        try {
            for (Integer uid : uids) addDeletedUid(accountId, folderName, uid);
            db.setTransactionSuccessful();
        } finally {
            db.endTransaction();
        }
    }

    public java.util.Set<Integer> deletedUids(long accountId, String folderName) {
        java.util.Set<Integer> out = new java.util.HashSet<>();
        Cursor c = getReadableDatabase().rawQuery(
                "SELECT uid FROM deleted_uids WHERE account_id=? AND folder_name=?",
                new String[]{String.valueOf(accountId), folderName});
        while (c.moveToNext()) out.add(c.getInt(0));
        c.close();
        return out;
    }

    /** 按原文件夹分组的墓碑：这些邮件本地已经删了，服务器上可能还留着。 */
    public LinkedHashMap<String, List<Integer>> deletedUidGroups(long accountId, boolean onlyUnpushed) {
        LinkedHashMap<String, List<Integer>> out = new LinkedHashMap<>();
        String sql = "SELECT folder_name, uid FROM deleted_uids WHERE account_id=?"
                + (onlyUnpushed ? " AND COALESCE(pushed,0)=0" : "") + " ORDER BY folder_name, uid";
        Cursor c = getReadableDatabase().rawQuery(sql, new String[]{String.valueOf(accountId)});
        while (c.moveToNext()) {
            String name = c.getString(0);
            if (!out.containsKey(name)) out.put(name, new ArrayList<Integer>());
            out.get(name).add(c.getInt(1));
        }
        c.close();
        return out;
    }

    public void markDeletedPushed(long accountId, String folderName, List<Integer> uids) {
        SQLiteDatabase db = getWritableDatabase();
        db.beginTransaction();
        try {
            for (Integer uid : uids) {
                db.execSQL("UPDATE deleted_uids SET pushed=1 WHERE account_id=? AND folder_name=? AND uid=?",
                        new Object[]{accountId, folderName, uid});
            }
            db.setTransactionSuccessful();
        } finally {
            db.endTransaction();
        }
    }

    /** 同一封（同 Message-ID）在本地是不是已经躺在「已删除 / 垃圾邮件」里了。 */
    public boolean isDeletedLocally(long accountId, String messageId) {
        if (messageId == null || messageId.trim().isEmpty()) return false;
        Cursor c = getReadableDatabase().rawQuery(
                "SELECT 1 FROM messages m JOIN folders f ON m.folder_id=f.id"
                        + " WHERE m.account_id=? AND m.message_id=? AND f.role IN ('trash','junk') LIMIT 1",
                new String[]{String.valueOf(accountId), messageId});
        boolean hit = c.moveToFirst();
        c.close();
        return hit;
    }

    public int unreadTotal() {
        return unreadTotal(null);
    }

    /** 未读数；{@code onlyAccounts} 非空时只算这些账户（「常用收件箱」的角标）。 */
    public int unreadTotal(java.util.Collection<Long> onlyAccounts) {
        StringBuilder sql = new StringBuilder(
                "SELECT COUNT(*) FROM messages m JOIN folders f ON m.folder_id=f.id "
                        + "WHERE f.role='inbox' AND m.seen=0");
        List<String> args = new ArrayList<>();
        if (onlyAccounts != null) {
            if (onlyAccounts.isEmpty()) return 0;
            sql.append(" AND m.account_id IN (");
            int i = 0;
            for (Long id : onlyAccounts) {
                if (i++ > 0) sql.append(',');
                sql.append('?');
                args.add(String.valueOf(id));
            }
            sql.append(')');
        }
        Cursor c = getReadableDatabase().rawQuery(sql.toString(), args.toArray(new String[0]));
        int n = c.moveToFirst() ? c.getInt(0) : 0;
        c.close();
        return n;
    }

    // ------------------------------------------------------------ 常用账户（★）
    /** 存成 settings 里的「pinned=1,3」，不动表结构，老库不用迁移。 */
    public List<Long> pinnedAccountIds() {
        List<Long> out = new ArrayList<>();
        String raw = setting("pinned", "");
        if (raw == null || raw.trim().isEmpty()) return out;
        for (String s : raw.split(",")) {
            try {
                if (!s.trim().isEmpty()) out.add(Long.parseLong(s.trim()));
            } catch (NumberFormatException ignored) {
            }
        }
        return out;
    }

    public boolean isPinned(long accountId) {
        return pinnedAccountIds().contains(accountId);
    }

    /** 设为 / 取消常用；账户被删掉后，下一次写回时顺手把已不存在的 id 清理掉。 */
    public void setPinned(long accountId, boolean on) {
        List<Long> ids = pinnedAccountIds();
        ids.remove(accountId);
        if (on) ids.add(accountId);
        List<Long> alive = new ArrayList<>();
        for (Account a : accounts()) if (ids.contains(a.id)) alive.add(a.id);
        StringBuilder sb = new StringBuilder();
        for (Long id : alive) {
            if (sb.length() > 0) sb.append(',');
            sb.append(id);
        }
        setSetting("pinned", sb.toString());
    }

    public int totalCount() {
        Cursor c = getReadableDatabase().rawQuery("SELECT COUNT(*) FROM messages", null);
        int n = c.moveToFirst() ? c.getInt(0) : 0;
        c.close();
        return n;
    }

    // ------------------------------------------------------------ 规则
    public List<Rule> rules() {
        List<Rule> list = new ArrayList<>();
        Cursor c = getReadableDatabase().rawQuery("SELECT * FROM rules ORDER BY priority, id", null);
        while (c.moveToNext()) {
            Rule r = new Rule();
            r.id = c.getLong(c.getColumnIndexOrThrow("id"));
            r.name = str(c, "name");
            r.enabled = c.getInt(c.getColumnIndexOrThrow("enabled"));
            r.priority = c.getInt(c.getColumnIndexOrThrow("priority"));
            r.matchAll = c.getInt(c.getColumnIndexOrThrow("match_all"));
            int ai = c.getColumnIndexOrThrow("account_id");
            r.accountId = c.isNull(ai) ? null : c.getLong(ai);
            r.conditions = str(c, "conditions");
            r.actions = str(c, "actions");
            r.source = str(c, "source");
            list.add(r);
        }
        c.close();
        return list;
    }

    public long saveRule(Rule r) {
        ContentValues v = new ContentValues();
        v.put("name", r.name);
        v.put("enabled", r.enabled);
        v.put("priority", r.priority);
        v.put("match_all", r.matchAll);
        if (r.accountId == null) v.putNull("account_id");
        else v.put("account_id", r.accountId);
        v.put("conditions", r.conditions);
        v.put("actions", r.actions);
        v.put("source", r.source == null ? "" : r.source);
        if (r.id > 0) {
            getWritableDatabase().update("rules", v, "id=?", new String[]{String.valueOf(r.id)});
            return r.id;
        }
        return getWritableDatabase().insert("rules", null, v);
    }

    public java.util.List<Rule> rules(String source) {
        java.util.List<Rule> list = new ArrayList<>();
        for (Rule r : rules()) {
            if (source == null || source.equals(r.source)) list.add(r);
        }
        return list;
    }

    public void deleteRulesOf(String source) {
        getWritableDatabase().delete("rules", "source=?", new String[]{source});
    }

    public void deleteRule(long id) {
        getWritableDatabase().delete("rules", "id=?", new String[]{String.valueOf(id)});
    }

    // ------------------------------------------------------------ 设置
    public String setting(String key, String def) {
        Cursor c = getReadableDatabase().rawQuery("SELECT value FROM settings WHERE key=?",
                new String[]{key});
        String v = c.moveToFirst() ? c.getString(0) : def;
        c.close();
        return v;
    }

    public void setSetting(String key, String value) {
        ContentValues v = new ContentValues();
        v.put("key", key);
        v.put("value", value);
        getWritableDatabase().insertWithOnConflict("settings", null, v, SQLiteDatabase.CONFLICT_REPLACE);
    }

    private static String str(Cursor c, String column) {
        int i = c.getColumnIndex(column);
        if (i < 0 || c.isNull(i)) return "";
        return c.getString(i);
    }

    /** 简单模糊匹配，供规则引擎使用。 */
    public static boolean like(String haystack, String needle) {
        return haystack != null && needle != null
                && haystack.toLowerCase(Locale.US).contains(needle.toLowerCase(Locale.US));
    }
}
