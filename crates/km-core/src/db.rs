//! SQLite 存储层。
//!
//! 表结构照 Python 版 `kikimail/db.py` 的 SCHEMA 抄过来（列名完全一致），
//! 这样两边的数据模型能对着看，将来要迁移也只需要搬行、不用改列。
//! Rust 版用自己的库文件（默认 `%KIKIMAIL_RS_HOME%/mail.db`），不碰旧库。

use std::path::Path;

use rusqlite::{params, Connection, OptionalExtension};

use crate::error::{Error, Result};
use crate::model::{
    Account, AttachItem, AttachmentRow, Folder, LabelCount, MessageRow, NewAccount, ParsedMail,
    RemoteFolder, TodoItem,
};

/// 和 Python 版的 user_version 对齐（v8 = 正文图片默认加载那一版）
pub const SCHEMA_VERSION: i64 = 9;

const SCHEMA: &str = r#"
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE,
    display_name TEXT DEFAULT '',
    provider TEXT DEFAULT 'custom',
    imap_host TEXT DEFAULT '',
    imap_port INTEGER DEFAULT 993,
    smtp_host TEXT DEFAULT '',
    smtp_port INTEGER DEFAULT 465,
    smtp_ssl INTEGER DEFAULT 1,
    starttls INTEGER DEFAULT 0,
    username TEXT DEFAULT '',
    secret TEXT DEFAULT '',
    oauth TEXT DEFAULT '',
    oauth_secret TEXT DEFAULT '',
    color TEXT DEFAULT '#2f6fed',
    signature TEXT DEFAULT '',
    sync_days INTEGER DEFAULT 30,
    -- 1 = 设为常用：收件箱进侧栏「常用收件箱」
    pinned INTEGER DEFAULT 0,
    -- 这个账户单独走的 HTTP 代理；空字符串＝跟系统代理
    proxy TEXT DEFAULT '',
    created_at TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS folders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    display TEXT NOT NULL,
    role TEXT DEFAULT 'custom',
    unread INTEGER DEFAULT 0,
    total INTEGER DEFAULT 0,
    UNIQUE(account_id, name)
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL,
    folder_id INTEGER NOT NULL,
    uid INTEGER DEFAULT 0,
    message_id TEXT DEFAULT '',
    subject TEXT DEFAULT '',
    from_name TEXT DEFAULT '',
    from_addr TEXT DEFAULT '',
    to_addrs TEXT DEFAULT '',
    cc_addrs TEXT DEFAULT '',
    date_ts INTEGER DEFAULT 0,
    size INTEGER DEFAULT 0,
    seen INTEGER DEFAULT 0,
    flagged INTEGER DEFAULT 0,
    answered INTEGER DEFAULT 0,
    has_attachment INTEGER DEFAULT 0,
    attach_names TEXT DEFAULT '',
    snippet TEXT DEFAULT '',
    body_text TEXT,
    body_html TEXT,
    thread_key TEXT DEFAULT '',
    labels TEXT DEFAULT '',
    to_me INTEGER DEFAULT 1,
    snooze_until INTEGER DEFAULT 0,
    todo INTEGER DEFAULT 0,
    todo_due INTEGER DEFAULT 0,
    todo_done INTEGER DEFAULT 0,
    note TEXT DEFAULT '',
    todo_files TEXT DEFAULT '',
    viewed_at INTEGER DEFAULT 0,
    UNIQUE(account_id, folder_id, uid)
);
CREATE INDEX IF NOT EXISTS idx_msg_folder_date ON messages(folder_id, date_ts DESC);
CREATE INDEX IF NOT EXISTS idx_msg_thread ON messages(thread_key);
CREATE INDEX IF NOT EXISTS idx_msg_account ON messages(account_id, folder_id);
CREATE TABLE IF NOT EXISTS rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    enabled INTEGER DEFAULT 1,
    priority INTEGER DEFAULT 100,
    match_all INTEGER DEFAULT 1,
    account_id INTEGER,
    conditions TEXT DEFAULT '[]',
    actions TEXT DEFAULT '[]',
    source TEXT DEFAULT '',
    created_at TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS translations (
    msg_id INTEGER NOT NULL,
    lang TEXT NOT NULL,
    text TEXT DEFAULT '',
    ts INTEGER DEFAULT 0,
    PRIMARY KEY (msg_id, lang)
);
CREATE TABLE IF NOT EXISTS deleted_uids (
    account_id INTEGER NOT NULL,
    folder_name TEXT NOT NULL,
    uid INTEGER NOT NULL,
    ts INTEGER DEFAULT 0,
    PRIMARY KEY (account_id, folder_name, uid)
);
CREATE TABLE IF NOT EXISTS pending_ops (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    account_id INTEGER NOT NULL,
    folder_name TEXT NOT NULL,
    uid INTEGER DEFAULT 0,
    uids TEXT DEFAULT '',
    value TEXT DEFAULT '',
    ts INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS cloud_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id INTEGER DEFAULT 0,
    account_id INTEGER DEFAULT 0,
    name TEXT DEFAULT '',
    size INTEGER DEFAULT 0,
    remote TEXT DEFAULT '',
    url TEXT DEFAULT '',
    created_at INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS contacts (
    email TEXT PRIMARY KEY,
    name TEXT DEFAULT '',
    ts INTEGER DEFAULT 0
);
-- 附件：内容落盘，库里只留路径。删邮件时按 message_id 一起清。
CREATE TABLE IF NOT EXISTS attachments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id INTEGER NOT NULL,
    name TEXT DEFAULT '',
    ctype TEXT DEFAULT '',
    size INTEGER DEFAULT 0,
    path TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_attach_msg ON attachments(message_id);
"#;

/// 打开（必要时新建）库文件，并跑一遍建表与版本号
pub fn open(path: &Path) -> Result<Connection> {
    if let Some(dir) = path.parent() {
        if !dir.exists() {
            std::fs::create_dir_all(dir)?;
        }
    }
    let conn = Connection::open(path)?;
    // 收信这种长任务会用自己的一条连接（不占界面的那把锁），两条连接同时写同一个库时
    // 让它等一会儿再报 BUSY，而不是立刻失败。
    conn.busy_timeout(std::time::Duration::from_secs(15))?;
    conn.pragma_update(None, "journal_mode", "WAL")?;
    conn.pragma_update(None, "synchronous", "NORMAL")?;
    init(&conn)?;
    Ok(conn)
}

pub fn init(conn: &Connection) -> Result<()> {
    conn.execute_batch(SCHEMA)?;
    // 老库升级：CREATE TABLE IF NOT EXISTS 不会补列，这里按需 ALTER
    ensure_column(conn, "accounts", "pinned", "INTEGER DEFAULT 0")?;
    // 每个账户自己的代理（以前只有全局一个「网络代理」，境外邮箱常常需要单独走）
    ensure_column(conn, "accounts", "proxy", "TEXT DEFAULT ''")?;
    // 「这一封是本机主动标的已读，还没确认推上服务器」——同步时别再拿服务器的
    // 未读把它盖回去（推成功就清掉，之后重新跟随服务器）
    ensure_column(conn, "messages", "seen_local", "INTEGER NOT NULL DEFAULT 0")?;
    let v: i64 = conn.query_row("PRAGMA user_version", [], |r| r.get(0))?;
    if v < SCHEMA_VERSION {
        conn.pragma_update(None, "user_version", SCHEMA_VERSION)?;
    }
    // 已经入库的"未来邮件"：伪造发票/推广邮件把 Date 写成几百年后（用户遇到一封 2229 年的），
    // 列表里永远顶在最前。解析那边已经挡了，这里把老数据也拉回现在这一次就好。
    conn.execute(
        "UPDATE messages SET date_ts = CAST(strftime('%s','now') AS INTEGER)
          WHERE date_ts > CAST(strftime('%s','now') AS INTEGER) + 86400",
        [],
    )?;
    Ok(())
}

/// 表里没有这一列就加上（专门应付老库升级）
fn ensure_column(conn: &Connection, table: &str, column: &str, decl: &str) -> Result<()> {
    let sql = format!("PRAGMA table_info({table})");
    let mut stmt = conn.prepare(&sql)?;
    let mut exists = false;
    let rows = stmt.query_map([], |r| r.get::<_, String>(1))?;
    for name in rows.flatten() {
        if name.eq_ignore_ascii_case(column) {
            exists = true;
            break;
        }
    }
    if !exists {
        conn.execute_batch(&format!("ALTER TABLE {table} ADD COLUMN {column} {decl}"))?;
    }
    Ok(())
}

/// 设为常用的账户 id（侧栏「常用收件箱」按这个收）
pub fn pinned_accounts(conn: &Connection) -> Result<Vec<i64>> {
    let mut stmt = conn.prepare("SELECT id FROM accounts WHERE pinned = 1 ORDER BY id")?;
    let rows = stmt.query_map([], |r| r.get::<_, i64>(0))?;
    Ok(rows.flatten().collect())
}

pub fn set_account_pinned(conn: &Connection, id: i64, pinned: bool) -> Result<()> {
    conn.execute(
        "UPDATE accounts SET pinned = ?2 WHERE id = ?1",
        params![id, i32::from(pinned)],
    )?;
    Ok(())
}

/// 只改这个账户自己的代理（空字符串＝跟着系统代理走）
pub fn set_account_proxy(conn: &Connection, id: i64, proxy: &str) -> Result<()> {
    conn.execute(
        "UPDATE accounts SET proxy = ?2 WHERE id = ?1",
        params![id, proxy.trim()],
    )?;
    Ok(())
}

pub fn upsert_account(conn: &Connection, a: &NewAccount) -> Result<i64> {
    if a.email.trim().is_empty() {
        return Err(Error::Config("邮箱地址不能为空".into()));
    }
    let now = chrono::Utc::now().to_rfc3339();
    // 发信加密方式跟着端口走：465 是隐式 TLS，587 / 25 先明文再 STARTTLS。
    // 以前这里写死 smtp_ssl=1，填了 587（Outlook 只剩这条可用）也按隐式 TLS 连，发信必失败。
    let starttls = matches!(a.smtp_port, 587 | 25);
    let smtp_ssl = !starttls;
    conn.execute(
        "INSERT INTO accounts(email, display_name, provider, imap_host, imap_port, smtp_host, smtp_port,
                             smtp_ssl, starttls, username, secret, created_at, proxy)
         VALUES(?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13)
         ON CONFLICT(email) DO UPDATE SET
             display_name=excluded.display_name,
             provider=excluded.provider,
             imap_host=excluded.imap_host,
             imap_port=excluded.imap_port,
             smtp_host=excluded.smtp_host,
             smtp_port=excluded.smtp_port,
             smtp_ssl=excluded.smtp_ssl,
             starttls=excluded.starttls,
             username=excluded.username,
             secret=excluded.secret,
             proxy=excluded.proxy",
        params![
            a.email,
            if a.display_name.is_empty() { a.email.clone() } else { a.display_name.clone() },
            a.provider,
            a.imap_host,
            a.imap_port,
            a.smtp_host,
            a.smtp_port,
            i32::from(smtp_ssl),
            i32::from(starttls),
            if a.username.is_empty() { a.email.clone() } else { a.username.clone() },
            crate::secret::protect(&a.secret),
            now,
            a.proxy
        ],
    )?;
    let id: i64 = conn.query_row(
        "SELECT id FROM accounts WHERE email=?1",
        params![a.email],
        |r| r.get(0),
    )?;
    Ok(id)
}

pub fn accounts(conn: &Connection) -> Result<Vec<Account>> {
    let mut stmt = conn.prepare(
        "SELECT id, email, display_name, provider, imap_host, imap_port, smtp_host, smtp_port,
                smtp_ssl, starttls, username, secret, oauth, color, signature, sync_days, oauth_secret,
                COALESCE(proxy,'')
         FROM accounts ORDER BY id",
    )?;
    let rows = stmt.query_map([], |r| {
        Ok(Account {
            id: r.get(0)?,
            email: r.get(1)?,
            display_name: r.get(2)?,
            provider: r.get(3)?,
            imap_host: r.get(4)?,
            imap_port: r.get::<_, i64>(5)? as u16,
            smtp_host: r.get(6)?,
            smtp_port: r.get::<_, i64>(7)? as u16,
            smtp_ssl: r.get::<_, i64>(8)? != 0,
            starttls: r.get::<_, i64>(9)? != 0,
            username: r.get(10)?,
            secret: crate::secret::reveal(&r.get::<_, String>(11)?),
            oauth: r.get(12)?,
            color: r.get(13)?,
            signature: r.get(14)?,
            sync_days: r.get::<_, i64>(15)? as i32,
            oauth_secret: r.get(16)?,
            proxy: r.get(17)?,
        })
    })?;
    let mut out = Vec::new();
    for row in rows {
        out.push(row?);
    }
    // 侧栏账号顺序：用户在界面上拖动过就按 settings 里记的顺序排，
    // 没记过的（新加的账号）按 id 排在后面。拖完不用重启、也不用等到下次收信。
    if let Some(raw) = get_setting(conn, "account_order")? {
        let want: Vec<i64> = raw
            .split(',')
            .filter_map(|s| s.trim().parse::<i64>().ok())
            .collect();
        if !want.is_empty() {
            let rank = |id: i64| want.iter().position(|x| *x == id).unwrap_or(usize::MAX);
            out.sort_by_key(|a| (rank(a.id), a.id));
        }
    }
    Ok(out)
}

/// 保存侧栏账号顺序（界面上拖动排序后用 id 列表记一笔）
pub fn set_account_order(conn: &Connection, ids: &[i64]) -> Result<()> {
    let v = ids
        .iter()
        .map(|i| i.to_string())
        .collect::<Vec<_>>()
        .join(",");
    set_setting(conn, "account_order", &v)
}

pub fn account_by_email(conn: &Connection, email: &str) -> Result<Option<Account>> {
    Ok(accounts(conn)?
        .into_iter()
        .find(|a| a.email.eq_ignore_ascii_case(email)))
}

pub fn upsert_folder(conn: &Connection, account_id: i64, f: &RemoteFolder) -> Result<i64> {
    conn.execute(
        "INSERT INTO folders(account_id, name, display, role) VALUES(?1, ?2, ?3, ?4)
         ON CONFLICT(account_id, name) DO UPDATE SET display=excluded.display, role=excluded.role",
        params![account_id, f.name, f.display, f.role],
    )?;
    let id: i64 = conn.query_row(
        "SELECT id FROM folders WHERE account_id=?1 AND name=?2",
        params![account_id, f.name],
        |r| r.get(0),
    )?;
    Ok(id)
}

pub fn folders(conn: &Connection, account_id: i64) -> Result<Vec<Folder>> {
    let mut stmt = conn.prepare(
        "SELECT id, account_id, name, display, role, unread, total FROM folders
         WHERE account_id=?1 ORDER BY id",
    )?;
    let rows = stmt.query_map(params![account_id], |r| {
        Ok(Folder {
            id: r.get(0)?,
            account_id: r.get(1)?,
            name: r.get(2)?,
            display: r.get(3)?,
            role: r.get(4)?,
            unread: r.get(5)?,
            total: r.get(6)?,
        })
    })?;
    let mut out = Vec::new();
    for row in rows {
        out.push(row?);
    }
    Ok(out)
}

/// 所有账号下所有文件夹（界面侧栏要一次拿全，省得逐个账号查）
pub fn folders_all(conn: &Connection) -> Result<Vec<Folder>> {
    let mut stmt = conn.prepare(
        "SELECT id, account_id, name, display, role, unread, total FROM folders
         ORDER BY account_id, id",
    )?;
    let rows = stmt.query_map([], |r| {
        Ok(Folder {
            id: r.get(0)?,
            account_id: r.get(1)?,
            name: r.get(2)?,
            display: r.get(3)?,
            role: r.get(4)?,
            unread: r.get(5)?,
            total: r.get(6)?,
        })
    })?;
    let mut out = Vec::new();
    for row in rows {
        out.push(row?);
    }
    Ok(out)
}

/// 落一封邮件；同一个 (账号, 文件夹, uid) 已经存在就更新元数据，不重复插入。
pub fn upsert_message(
    conn: &Connection,
    account_id: i64,
    folder_id: i64,
    uid: u32,
    size: u32,
    seen: bool,
    flagged: bool,
    m: &ParsedMail,
) -> Result<i64> {
    conn.execute(
        "INSERT INTO messages(account_id, folder_id, uid, message_id, subject, from_name, from_addr,
                              to_addrs, cc_addrs, date_ts, size, seen, flagged, has_attachment,
                              attach_names, snippet, body_text, body_html)
         VALUES(?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, ?14, ?15, ?16, ?17, ?18)
         ON CONFLICT(account_id, folder_id, uid) DO UPDATE SET
             seen=CASE WHEN messages.seen_local=1 THEN 1 ELSE excluded.seen END,
             flagged=excluded.flagged,
             size=excluded.size,
             subject=CASE WHEN excluded.subject<>'' THEN excluded.subject ELSE messages.subject END,
             snippet=CASE WHEN excluded.snippet<>'' THEN excluded.snippet ELSE messages.snippet END,
             body_text=CASE WHEN excluded.body_text<>'' THEN excluded.body_text ELSE messages.body_text END,
             body_html=CASE WHEN excluded.body_html<>'' THEN excluded.body_html ELSE messages.body_html END",
        params![
            account_id,
            folder_id,
            uid,
            m.message_id,
            m.subject,
            m.from_name,
            m.from_addr,
            m.to_addrs,
            m.cc_addrs,
            m.date_ts,
            size,
            seen as i64,
            flagged as i64,
            (m.attach_count > 0) as i64,
            m.attach_names,
            m.snippet,
            m.body_text,
            m.body_html,
        ],
    )?;
    let id: i64 = conn.query_row(
        "SELECT id FROM messages WHERE account_id=?1 AND folder_id=?2 AND uid=?3",
        params![account_id, folder_id, uid],
        |r| r.get(0),
    )?;
    Ok(id)
}

/// 重新登记某封邮件的附件（同一次同步会重跑，所以先清后写）
pub fn replace_attachments(conn: &Connection, message_id: i64, items: &[AttachmentRow]) -> Result<()> {
    conn.execute("DELETE FROM attachments WHERE message_id=?1", params![message_id])?;
    for a in items {
        conn.execute(
            "INSERT INTO attachments(message_id, name, ctype, size, path)
             VALUES(?1, ?2, ?3, ?4, ?5)",
            params![message_id, a.name, a.ctype, a.size, a.path],
        )?;
    }
    Ok(())
}

/// 某封邮件的附件清单（读信页那个「附件 (n)」用）
pub fn attachments(conn: &Connection, message_id: i64) -> Result<Vec<AttachmentRow>> {
    let mut stmt = conn.prepare(
        "SELECT id, message_id, name, ctype, size, path FROM attachments
          WHERE message_id=?1 ORDER BY id",
    )?;
    let rows = stmt.query_map(params![message_id], |r| {
        Ok(AttachmentRow {
            id: r.get(0)?,
            message_id: r.get(1)?,
            name: r.get(2)?,
            ctype: r.get(3)?,
            size: r.get(4)?,
            path: r.get(5)?,
        })
    })?;
    let mut out = Vec::new();
    for r in rows {
        out.push(r?);
    }
    Ok(out)
}

/// 存一封草稿到本地的「草稿箱」：没有这个文件夹就先建一个（只在本地，不同步）
///
/// 草稿的 uid 取该文件夹内已有的最大值 +1，避免 UNIQUE(account_id, folder_id, uid) 撞车。
pub fn save_draft(conn: &Connection, account_id: i64, m: &ParsedMail) -> Result<i64> {
    let existing: Option<i64> = conn
        .query_row(
            "SELECT id FROM folders WHERE account_id=?1 AND role='drafts' ORDER BY id LIMIT 1",
            params![account_id],
            |r| r.get(0),
        )
        .optional()?;
    let folder_id = match existing {
        Some(id) => id,
        None => upsert_folder(
            conn,
            account_id,
            &RemoteFolder {
                name: "Drafts".into(),
                display: "草稿箱".into(),
                role: "drafts".into(),
            },
        )?,
    };
    let next_uid: i64 = conn.query_row(
        "SELECT COALESCE(MAX(uid), 0) + 1 FROM messages WHERE folder_id=?1",
        params![folder_id],
        |r| r.get(0),
    )?;
    let size = (m.body_text.len() + m.body_html.len()) as u32;
    let id = upsert_message(conn, account_id, folder_id, next_uid as u32, size, true, false, m)?;
    refresh_counts(conn, folder_id)?;
    Ok(id)
}

/// 刷新某个文件夹的未读/总数（列表左上角那个「N 封未读」用的就是它）
pub fn refresh_counts(conn: &Connection, folder_id: i64) -> Result<()> {
    conn.execute(
        "UPDATE folders SET
            unread = (SELECT COUNT(1) FROM messages WHERE folder_id=?1 AND seen=0),
            total  = (SELECT COUNT(1) FROM messages WHERE folder_id=?1)
         WHERE id=?1",
        params![folder_id],
    )?;
    Ok(())
}

pub fn recent_messages(conn: &Connection, folder_id: i64, limit: i64, offset: i64) -> Result<Vec<MessageRow>> {
    let mut stmt = conn.prepare(
        "SELECT id, account_id, folder_id, uid, subject, from_name, from_addr, date_ts,
                seen, flagged, has_attachment, snippet, labels
         FROM messages WHERE folder_id=?1 ORDER BY date_ts DESC, id DESC LIMIT ?2 OFFSET ?3",
    )?;
    let rows = stmt.query_map(params![folder_id, limit, offset.max(0)], |r| {
        Ok(MessageRow {
            id: r.get(0)?,
            account_id: r.get(1)?,
            folder_id: r.get(2)?,
            uid: r.get::<_, i64>(3)? as u32,
            subject: r.get(4)?,
            from_name: r.get(5)?,
            from_addr: r.get(6)?,
            date_ts: r.get(7)?,
            seen: r.get::<_, i64>(8)? != 0,
            flagged: r.get::<_, i64>(9)? != 0,
            has_attachment: r.get::<_, i64>(10)? != 0,
            snippet: r.get(11)?,
            labels: r.get(12)?,
        })
    })?;
    let mut out = Vec::new();
    for row in rows {
        out.push(row?);
    }
    Ok(out)
}

/// 一条规则对应的 WHERE 片段（发件人 / 主题 / 两者之一），参数按出现顺序绑定。
/// agg_messages / agg_ids 共用同一套口径，别各拼各的。
fn agg_where(kind: &str, kw: &str) -> (String, Vec<rusqlite::types::Value>) {
    let like = format!("%{}%", kw.to_lowercase());
    match kind {
        "subject" => (
            " AND lower(subject) LIKE ?".to_string(),
            vec![rusqlite::types::Value::Text(like)],
        ),
        "any" => (
            " AND (lower(subject) LIKE ? OR lower(from_addr || ' ' || from_name) LIKE ?)".to_string(),
            vec![
                rusqlite::types::Value::Text(like.clone()),
                rusqlite::types::Value::Text(like),
            ],
        ),
        _ => (
            " AND lower(from_addr || ' ' || from_name) LIKE ?".to_string(),
            vec![rusqlite::types::Value::Text(like)],
        ),
    }
}

/// 一条规则命中的邮件 id（只取 id，专门给「这一组多少封」这种统计用，省内存）
pub fn agg_ids(
    conn: &Connection,
    account_id: Option<i64>,
    folder_id: Option<i64>,
    kind: &str,
    kw: &str,
) -> Result<Vec<i64>> {
    let mut sql = String::from("SELECT id FROM messages WHERE 1=1");
    let mut args: Vec<rusqlite::types::Value> = Vec::new();
    if let Some(a) = account_id {
        sql.push_str(" AND account_id = ?");
        args.push(rusqlite::types::Value::Integer(a));
    }
    if let Some(f) = folder_id {
        sql.push_str(" AND folder_id = ?");
        args.push(rusqlite::types::Value::Integer(f));
    }
    let (w, mut wa) = agg_where(kind, kw);
    sql.push_str(&w);
    args.append(&mut wa);
    sql.push_str(" LIMIT 500000");

    let mut stmt = conn.prepare(&sql)?;
    let rows = stmt.query_map(rusqlite::params_from_iter(args.iter()), |r| r.get::<_, i64>(0))?;
    let mut out = Vec::new();
    for row in rows {
        out.push(row?);
    }
    Ok(out)
}

/// 一次算好多组的封数：`groups[i]` 是第 i 组的关键词列表（kind, kw），
/// 组内多条关键词按邮件 id 去重，不会把同一封算两遍。
/// 设置页几十上百条规则也只走一次 IPC，不用一组一次来回。
pub fn agg_group_counts(
    conn: &Connection,
    account_id: Option<i64>,
    folder_id: Option<i64>,
    groups: &[(Vec<(String, String)>)],
) -> Result<Vec<i64>> {
    let mut out = Vec::with_capacity(groups.len());
    for g in groups {
        let mut ids = std::collections::HashSet::new();
        for (kind, kw) in g {
            for id in agg_ids(conn, account_id, folder_id, kind, kw)? {
                ids.insert(id);
            }
        }
        out.push(ids.len() as i64);
    }
    Ok(out)
}

/// 一条聚合规则命中的**全部**邮件。
///
/// 主列表一次只加载一页（默认 500 封），老邮件根本不在内存里；如果只数已经加载的
/// 那些行，一个「中国石化」的组会显示 32 封，而库里其实有 137 封。所以组的角标和
/// 点开后的二级列表都以这里为准。
/// `kind`：from＝发件人（显示名或地址）含、subject＝主题含、any＝两者之一含。
pub fn agg_messages(
    conn: &Connection,
    account_id: Option<i64>,
    folder_id: Option<i64>,
    kind: &str,
    kw: &str,
    limit: i64,
) -> Result<Vec<MessageRow>> {
    let like = format!("%{}%", kw.to_lowercase());
    let mut sql = String::from(
        "SELECT id, account_id, folder_id, uid, subject, from_name, from_addr, date_ts,
                seen, flagged, has_attachment, snippet, labels
         FROM messages WHERE 1=1",
    );
    let mut args: Vec<rusqlite::types::Value> = Vec::new();
    if let Some(a) = account_id {
        sql.push_str(" AND account_id = ?");
        args.push(rusqlite::types::Value::Integer(a));
    }
    if let Some(f) = folder_id {
        sql.push_str(" AND folder_id = ?");
        args.push(rusqlite::types::Value::Integer(f));
    }
    match kind {
        "subject" => {
            sql.push_str(" AND lower(subject) LIKE ?");
            args.push(rusqlite::types::Value::Text(like));
        }
        "any" => {
            sql.push_str(" AND (lower(subject) LIKE ? OR lower(from_addr || ' ' || from_name) LIKE ?)");
            args.push(rusqlite::types::Value::Text(like.clone()));
            args.push(rusqlite::types::Value::Text(like));
        }
        _ => {
            sql.push_str(" AND lower(from_addr || ' ' || from_name) LIKE ?");
            args.push(rusqlite::types::Value::Text(like));
        }
    }
    sql.push_str(" ORDER BY date_ts DESC, id DESC LIMIT ?");
    args.push(rusqlite::types::Value::Integer(limit.max(1)));

    let mut stmt = conn.prepare(&sql)?;
    let rows = stmt.query_map(rusqlite::params_from_iter(args.iter()), |r| {
        Ok(MessageRow {
            id: r.get(0)?,
            account_id: r.get(1)?,
            folder_id: r.get(2)?,
            uid: r.get::<_, i64>(3)? as u32,
            subject: r.get(4)?,
            from_name: r.get(5)?,
            from_addr: r.get(6)?,
            date_ts: r.get(7)?,
            seen: r.get::<_, i64>(8)? != 0,
            flagged: r.get::<_, i64>(9)? != 0,
            has_attachment: r.get::<_, i64>(10)? != 0,
            snippet: r.get(11)?,
            labels: r.get(12)?,
        })
    })?;
    let mut out = Vec::new();
    for row in rows {
        out.push(row?);
    }
    Ok(out)
}

/// 正文（读信页才取，列表不碰这两列）
pub fn message_body(conn: &Connection, id: i64) -> Result<(String, String)> {
    let row: Option<(Option<String>, Option<String>)> = conn
        .query_row(
            "SELECT body_text, body_html FROM messages WHERE id=?1",
            params![id],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()?;
    let (t, h) = row.ok_or_else(|| Error::Other(format!("找不到邮件 id={id}")))?;
    Ok((t.unwrap_or_default(), h.unwrap_or_default()))
}

/// 按网易邮箱大师那套语法在本地库里搜。
///
/// 支持 `from:` `subject:` `has:attachment` `is:unread` `is:flagged`
/// 剩下不带前缀的词按「主题 / 摘要 / 发件人」四处模糊匹配，多个词是 AND 的关系。
/// 值一律走参数绑定，不拼 SQL 字符串。
/// 搜索里的日期：2026-01-05 / 2026/1/5 / 2026（只写年份就按这一年 1 月 1 日算）
/// `end=true` 取当天 23:59:59，用来做「after:」的边界。
fn day_ts(s: &str, end: bool) -> Option<i64> {
    let s = s.trim();
    let mut d = chrono::NaiveDate::parse_from_str(s, "%Y-%m-%d")
        .or_else(|_| chrono::NaiveDate::parse_from_str(s, "%Y/%m/%d"))
        .or_else(|_| chrono::NaiveDate::parse_from_str(&format!("{s}-01-01"), "%Y-%m-%d"))
        .ok()?;
    if end {
        // 只写年份/月份时，把边界推到那一段的最后一天
        let last = if s.len() == 4 {
            chrono::NaiveDate::from_ymd_opt(d.year(), 12, 31)
        } else if s.split(['-', '/']).count() == 2 {
            let (y, m) = (d.year(), d.month());
            let (ny, nm) = if m == 12 { (y + 1, 1) } else { (y, m + 1) };
            chrono::NaiveDate::from_ymd_opt(ny, nm, 1).map(|x| x.pred_opt().unwrap_or(x))
        } else {
            Some(d)
        };
        if let Some(x) = last {
            d = x;
        }
    }
    use chrono::{Datelike, TimeZone};
    let hour = if end { 23 } else { 0 };
    let min = if end { 59 } else { 0 };
    let sec = if end { 59 } else { 0 };
    chrono::Utc
        .with_ymd_and_hms(d.year(), d.month(), d.day(), hour, min, sec)
        .single()
        .map(|x| x.timestamp())
}

pub fn search_messages(
    conn: &Connection,
    folder_id: Option<i64>,
    query: &str,
    limit: i64,
    offset: i64,
) -> Result<Vec<MessageRow>> {
    let mut sql = String::from(
        "SELECT id, account_id, folder_id, uid, subject, from_name, from_addr, date_ts,
                seen, flagged, has_attachment, snippet, labels
         FROM messages WHERE (?1 IS NULL OR folder_id = ?1)",
    );
    // 不带 folder_id 就是全库搜（跨账号、跨文件夹），跟网易邮箱大师的全局搜索一致
    let folder_val = match folder_id {
        Some(v) => rusqlite::types::Value::Integer(v),
        None => rusqlite::types::Value::Null,
    };
    let mut args: Vec<rusqlite::types::Value> = vec![folder_val];

    for tok in query.split_whitespace() {
        let low = tok.to_lowercase();
        // 值两侧的引号（`label:"账单"` 这种写法）一律去掉，中文标签不会因为引号查不到
        let unq = |s: &str| s.trim_matches(|c| c == '"' || c == '“' || c == '”' || c == '\'').to_string();
        if let Some(v) = low.strip_prefix("from:") {
            let v = unq(v);
            sql.push_str(" AND (lower(from_addr) LIKE ? OR lower(from_name) LIKE ?)");
            args.push(rusqlite::types::Value::Text(format!("%{v}%")));
            args.push(rusqlite::types::Value::Text(format!("%{v}%")));
        } else if let Some(v) = low.strip_prefix("subject:") {
            let v = unq(v);
            sql.push_str(" AND lower(subject) LIKE ?");
            args.push(rusqlite::types::Value::Text(format!("%{v}%")));
        } else if low == "has:attachment" || low == "has:att" {
            sql.push_str(" AND has_attachment = 1");
        } else if low == "is:unread" {
            sql.push_str(" AND seen = 0");
        } else if low == "is:read" {
            sql.push_str(" AND seen != 0");
        } else if low == "is:flagged" || low == "is:starred" {
            sql.push_str(" AND flagged = 1");
        } else if let Some(v) = low.strip_prefix("to:") {
            let v = unq(v);
            sql.push_str(" AND lower(to_addrs) LIKE ?");
            args.push(rusqlite::types::Value::Text(format!("%{v}%")));
        } else if let Some(v) = low.strip_prefix("label:") {
            let v = unq(v);
            sql.push_str(" AND lower(COALESCE(labels,'')) LIKE ?");
            args.push(rusqlite::types::Value::Text(format!("%{v}%")));
        } else if let Some(v) = low.strip_prefix("acc:") {
            // acc:15 ＝ 只看 15 号账户（侧栏某个邮箱下面的「标签」行用它限定账户）
            if let Ok(id) = unq(v).parse::<i64>() {
                sql.push_str(&format!(" AND account_id = {id}"));
            }
        } else if let Some(v) = low.strip_prefix("body:") {
            let v = unq(v);
            sql.push_str(
                " AND (lower(COALESCE(body_text,'')) LIKE ?
                       OR lower(COALESCE(body_html,'')) LIKE ?)",
            );
            let p = rusqlite::types::Value::Text(format!("%{v}%"));
            args.push(p.clone());
            args.push(p);
        } else if let Some(v) = low.strip_prefix("before:") {
            if let Some(ts) = day_ts(v, false) {
                sql.push_str(&format!(" AND date_ts < {ts}"));
            }
        } else if let Some(v) = low.strip_prefix("after:") {
            if let Some(ts) = day_ts(v, true) {
                sql.push_str(&format!(" AND date_ts > {ts}"));
            }
        } else if let Some(v) = low.strip_prefix("larger:") {
            // larger:500 ＝ 大于 500KB
            if let Ok(kb) = v.trim_end_matches("kb").trim_end_matches('k').parse::<i64>() {
                sql.push_str(&format!(" AND size > {}", kb * 1024));
            }
        } else {
            sql.push_str(
                " AND (lower(subject) LIKE ? OR lower(snippet) LIKE ?
                       OR lower(from_name) LIKE ? OR lower(from_addr) LIKE ?)",
            );
            let v = format!("%{low}%");
            for _ in 0..4 {
                args.push(rusqlite::types::Value::Text(v.clone()));
            }
        }
    }
    sql.push_str(" ORDER BY date_ts DESC, id DESC LIMIT ? OFFSET ?");
    args.push(rusqlite::types::Value::Integer(limit));
    args.push(rusqlite::types::Value::Integer(offset.max(0)));

    let mut stmt = conn.prepare(&sql)?;
    let rows = stmt.query_map(rusqlite::params_from_iter(args.iter()), |r| {
        Ok(MessageRow {
            id: r.get(0)?,
            account_id: r.get(1)?,
            folder_id: r.get(2)?,
            uid: r.get::<_, i64>(3)? as u32,
            subject: r.get(4)?,
            from_name: r.get(5)?,
            from_addr: r.get(6)?,
            date_ts: r.get(7)?,
            seen: r.get::<_, i64>(8)? != 0,
            flagged: r.get::<_, i64>(9)? != 0,
            has_attachment: r.get::<_, i64>(10)? != 0,
            snippet: r.get(11)?,
            labels: r.get(12)?,
        })
    })?;
    let mut out = Vec::new();
    for row in rows {
        out.push(row?);
    }
    Ok(out)
}

/// 批量把若干封标成已读/未读（二级列表里「⋯ → 全部标为已读」用）
pub fn set_seen_many(conn: &Connection, ids: &[i64], seen: bool) -> Result<usize> {
    if ids.is_empty() {
        return Ok(0);
    }
    let marks = vec!["?"; ids.len()].join(",");
    // 先把涉及到的文件夹记下来：侧栏的未读数字读的是 folders.unread 这一列缓存，
    // 只改 messages.seen 不重算它，数字就会一直停在旧值（点了已读也不掉）。
    let folders: Vec<i64> = {
        let fsql = format!("SELECT DISTINCT folder_id FROM messages WHERE id IN ({marks})");
        let mut stmt = conn.prepare(&fsql)?;
        let mut rows = stmt.query(rusqlite::params_from_iter(ids.iter()))?;
        let mut got = Vec::new();
        while let Some(row) = rows.next()? {
            got.push(row.get::<_, i64>(0)?);
        }
        got
    };
    let sql = format!("UPDATE messages SET seen = ?, seen_local = ? WHERE id IN ({marks})");
    let mut args: Vec<i64> = vec![if seen { 1 } else { 0 }, if seen { 1 } else { 0 }];
    args.extend_from_slice(ids);
    let n = conn.execute(&sql, rusqlite::params_from_iter(args.iter()))?;
    for fid in folders {
        refresh_counts(conn, fid)?;
    }
    Ok(n)
}

/// 这封邮件在本地库里有没有（同步时用来区分「真新增」和「老信又取了一遍」）
pub fn message_exists(conn: &Connection, account_id: i64, folder_id: i64, uid: u32) -> Result<bool> {
    let n: i64 = conn.query_row(
        "SELECT COUNT(*) FROM messages WHERE account_id=?1 AND folder_id=?2 AND uid=?3",
        params![account_id, folder_id, uid],
        |r| r.get(0),
    )?;
    Ok(n > 0)
}

/// 本地库里这封邮件记的已读状态；本地还没这封就返回 None。
/// 同步时拿它跟服务器的 FLAGS 对一下：本地已读、服务器还是未读，
/// 说明上一次「推已读」没成功（OAuth token 过期、代理断了都会这样），要补推一次。
/// 这一封是不是「本机刚标了已读、还没确认推上服务器」（`seen_local = 1`）。
///
/// 补推只针对这种：服务器说未读、本地也确实是本机刚点的已读，才去把它标上。
/// 要是本地的已读是从服务器同步下来的（网页/手机读的），那反推回去就成了
/// 「本机把自己的旧状态强塞给服务器」，网页上刚标的未读会被又吃掉。
pub fn seen_local_pending(
    conn: &Connection,
    account_id: i64,
    folder_id: i64,
    uid: u32,
) -> Result<Option<bool>> {
    let mut stmt = conn.prepare(
        "SELECT seen_local FROM messages
          WHERE account_id=?1 AND folder_id=?2 AND uid=?3 LIMIT 1",
    )?;
    let mut rows = stmt.query(params![account_id, folder_id, uid as i64])?;
    match rows.next()? {
        Some(r) => Ok(Some(r.get::<_, Option<i64>>(0)?.unwrap_or(0) != 0)),
        None => Ok(None),
    }
}

pub fn local_seen(
    conn: &Connection,
    account_id: i64,
    folder_id: i64,
    uid: u32,
) -> Result<Option<bool>> {
    Ok(conn
        .query_row(
            "SELECT seen FROM messages WHERE account_id=?1 AND folder_id=?2 AND uid=?3",
            params![account_id, folder_id, uid],
            |r| r.get::<_, i64>(0),
        )
        .optional()?
        .map(|v| v != 0))
}

/// 某个文件夹里已经落库的全部 uid：全量收取时拿它跟服务器对差集，只拉本地没有的
pub fn folder_uids(conn: &Connection, folder_id: i64) -> Result<std::collections::HashSet<u32>> {
    let mut stmt = conn.prepare("SELECT uid FROM messages WHERE folder_id=?1")?;
    let rows = stmt.query_map(params![folder_id], |r| r.get::<_, i64>(0))?;
    let mut out = std::collections::HashSet::new();
    for row in rows {
        out.insert(row? as u32);
    }
    Ok(out)
}

/// 取若干封邮件对应的（账号 id、文件夹名、uid），用来把「已读」推回服务器
pub fn seen_targets(conn: &Connection, ids: &[i64]) -> Result<Vec<(i64, String, u32)>> {
    if ids.is_empty() {
        return Ok(Vec::new());
    }
    let marks = vec!["?"; ids.len()].join(",");
    let sql = format!(
        "SELECT m.account_id, f.name, m.uid FROM messages m
           JOIN folders f ON f.id = m.folder_id
          WHERE m.id IN ({marks})"
    );
    let mut stmt = conn.prepare(&sql)?;
    let rows = stmt.query_map(rusqlite::params_from_iter(ids.iter()), |r| {
        Ok((
            r.get::<_, i64>(0)?,
            r.get::<_, String>(1)?,
            r.get::<_, i64>(2)? as u32,
        ))
    })?;
    let mut out = Vec::new();
    for row in rows {
        out.push(row?);
    }
    Ok(out)
}

/// 把一行 messages 查询结果（列顺序固定）读成 MessageRow
fn map_message_row(r: &rusqlite::Row<'_>) -> rusqlite::Result<MessageRow> {
    Ok(MessageRow {
        id: r.get(0)?,
        account_id: r.get(1)?,
        folder_id: r.get(2)?,
        uid: r.get::<_, i64>(3)? as u32,
        subject: r.get(4)?,
        from_name: r.get(5)?,
        from_addr: r.get(6)?,
        date_ts: r.get(7)?,
        seen: r.get::<_, i64>(8)? != 0,
        flagged: r.get::<_, i64>(9)? != 0,
        has_attachment: r.get::<_, i64>(10)? != 0,
        snippet: r.get(11)?,
        labels: r.get(12)?,
    })
}

/// 侧栏那几个「视图」：跨账号跨文件夹的固定筛选。
///
/// 收件箱 / 未读 / 红旗都不该混进已删除、垃圾、已发送、草稿里的邮件——
/// 这是 Python 版踩过一次的地方（视图把垃圾桶里的信也算进去了）。
/// 视图对应的 WHERE 条件。`view_messages` 和「视图 × 账户」计数共用这一份，
/// 免得两处 SQL 各写一遍、以后改条件漏掉一处。
fn view_cond(conn: &Connection, view: &str) -> String {
    // 侧栏账户下的「标签」行：view 写成 `label:订阅`，只挑带这个标签的邮件（跨文件夹）
    if let Some(name) = view.strip_prefix("label:") {
        let esc = name.replace('\'', "''");
        return format!("(',' || COALESCE(m.labels,'') || ',') LIKE '%,{esc},%'");
    }
    // 有没有设「常用」的账户：inbox_all 要不要按常用过滤全看这个
    let has_pinned: bool = conn
        .query_row("SELECT COUNT(*) FROM accounts WHERE pinned = 1", [], |r| r.get::<_, i64>(0))
        .map(|n| n > 0)
        .unwrap_or(false);
    let cond = match view {
        "unread_all" => "m.seen = 0 AND f.role NOT IN ('trash','junk','sent','drafts')",
        "flagged_all" => "m.flagged = 1 AND f.role NOT IN ('trash','junk','sent','drafts')",
        "todo_all" => "m.todo = 1 AND f.role NOT IN ('trash','junk','sent','drafts')",
        "snoozed_all" | "snooze_all" => "m.snooze_until > 0 AND f.role NOT IN ('trash','junk','sent','drafts')",
        "attach_all" => "m.has_attachment = 1 AND f.role NOT IN ('trash','junk','sent','drafts')",
        "noted_all" => "COALESCE(m.note,'') <> '' AND f.role NOT IN ('trash','junk','sent','drafts')",
        "recent_all" => "COALESCE(m.viewed_at,0) > 0 AND f.role NOT IN ('trash','junk','sent','drafts')",
        "inbox_all" => {
        // 「常用收件箱」＝设为常用的那些账户的收件箱；一个都没设就退回全部（别给个空列表）
        if has_pinned {
            "f.role = 'inbox' AND f.account_id IN (SELECT id FROM accounts WHERE pinned = 1)"
        } else {
            "f.role = 'inbox'"
        }
    }
        "all_all" => "f.role NOT IN ('trash','junk','sent','drafts')",
        "junk_all" => "f.role = 'junk'",
        "sent_all" => "f.role = 'sent'",
        "drafts_all" => "f.role = 'drafts'",
        "trash_all" => "f.role = 'trash'",
        _ => "1 = 1",
    };
    cond.to_string()
}

/// 侧栏视图的邮件列表。`account` 给了就只在这个账户里筛（普通版侧栏
/// 「所有未读」展开后点某个邮箱，看的就是「这个邮箱的未读」）。
pub fn view_messages(
    conn: &Connection,
    view: &str,
    account: Option<i64>,
    limit: i64,
    offset: i64,
) -> Result<Vec<MessageRow>> {
    let cond = view_cond(conn, view);
    let sql = format!(
        "SELECT m.id, m.account_id, m.folder_id, m.uid, m.subject, m.from_name, m.from_addr,
                m.date_ts, m.seen, m.flagged, m.has_attachment, m.snippet, m.labels
           FROM messages m JOIN folders f ON f.id = m.folder_id
          WHERE ({cond}) AND (?2 = 0 OR m.account_id = ?2)
          ORDER BY m.date_ts DESC, m.id DESC LIMIT ?1 OFFSET ?3"
    );
    let mut stmt = conn.prepare(&sql)?;
    let rows = stmt.query_map(
        params![limit, account.unwrap_or(0), offset.max(0)],
        map_message_row,
    )?;
    let mut out = Vec::new();
    for row in rows {
        out.push(row?);
    }
    Ok(out)
}

/// 每个跨账户视图在各个账户里各有多少封：(视图, 账户, 封数)。
/// 侧栏把「所有未读」点开之后，每个邮箱后面那个灰色数字就是它。
pub fn view_account_counts(conn: &Connection, views: &[&str]) -> Result<Vec<(String, i64, i64)>> {
    let mut out = Vec::new();
    for view in views {
        let cond = view_cond(conn, view);
        let sql = format!(
            "SELECT m.account_id, COUNT(*)
               FROM messages m JOIN folders f ON f.id = m.folder_id
              WHERE {cond}
              GROUP BY m.account_id"
        );
        let mut stmt = conn.prepare(&sql)?;
        let rows = stmt.query_map([], |r| Ok((r.get::<_, i64>(0)?, r.get::<_, i64>(1)?)))?;
        for row in rows {
            let (acc, n) = row?;
            out.push((view.to_string(), acc, n));
        }
    }
    Ok(out)
}

/// 老邮件只更新「已读 / 星标」两列（正文已经在本库里，不用再下载一遍）。
///
/// 已读以服务器为准：网页/手机上读走了，本机就跟着变已读；网页上又标回未读，
/// 本机也跟着变未读——只升不降会让「Gmail 网页 2 封未读、本机 0」这种永远对不上。
/// 唯一的例外是本机刚点过已读、还没确认推上服务器的（`seen_local = 1`）：那时候
/// 按住本地的已读，等 `push_seen` 成功再把它交还给服务器（见 `set_seen_local_done`）。
pub fn update_flags(
    conn: &Connection,
    folder_id: i64,
    uid: u32,
    seen: bool,
    flagged: bool,
) -> Result<()> {
    conn.execute(
        "UPDATE messages
            SET seen = CASE WHEN seen_local = 1 THEN 1 ELSE ?2 END,
                flagged = ?3
          WHERE folder_id = ?1 AND uid = ?4",
        params![
            folder_id,
            if seen { 1 } else { 0 },
            if flagged { 1 } else { 0 },
            uid as i64
        ],
    )?;
    Ok(())
}

/// 推送确认完成后交还控制权：之后这一封的已读状态完全跟着服务器走
pub fn set_seen_local_done(conn: &Connection, ids: &[i64]) -> Result<usize> {
    if ids.is_empty() {
        return Ok(0);
    }
    let marks = vec!["?"; ids.len()].join(",");
    let sql = format!("UPDATE messages SET seen_local = 0 WHERE id IN ({marks})");
    let n = conn.execute(&sql, rusqlite::params_from_iter(ids.iter()))?;
    Ok(n)
}

/// 按「账号 + 文件夹名 + uid」清掉本地已读标记（push_seen 那一侧只知道 uid）
pub fn set_seen_local_done_uids(
    conn: &Connection,
    account_id: i64,
    folder_name: &str,
    uids: &[u32],
) -> Result<usize> {
    if uids.is_empty() {
        return Ok(0);
    }
    // 参数位要显式编号：?1 账号，?2..?k 各 uid，?k+1 文件夹名
    let ph: Vec<String> = (0..uids.len()).map(|i| format!("?{}", i + 2)).collect();
    let fn_idx = uids.len() + 2;
    let sql = format!(
        "UPDATE messages SET seen_local = 0
          WHERE account_id = ?1 AND uid IN ({})
            AND folder_id IN (SELECT id FROM folders WHERE account_id = ?1 AND name = ?{fn_idx})",
        ph.join(",")
    );
    let mut vals: Vec<rusqlite::types::Value> = Vec::with_capacity(uids.len() + 2);
    vals.push(rusqlite::types::Value::Integer(account_id));
    for u in uids {
        vals.push(rusqlite::types::Value::Integer(*u as i64));
    }
    vals.push(rusqlite::types::Value::Text(folder_name.to_string()));
    let mut stmt = conn.prepare(&sql)?;
    let n = stmt.execute(rusqlite::params_from_iter(vals.iter()))?;
    Ok(n)
}

/// 服务器上已经不存在的邮件：本地那一行直接清掉。
///
/// 跟 `delete_messages` 的区别是**不写墓碑**——墓碑的语义是「用户删了它，别再拉回来」，
/// 这里是被别的客户端（手机、网页）删掉或移走了，服务器本来就没有它了，写墓碑没意义。
pub fn purge_missing(
    conn: &Connection,
    folder_id: i64,
    keep: &std::collections::HashSet<u32>,
) -> Result<usize> {
    let mut ids: Vec<i64> = Vec::new();
    {
        let mut stmt = conn.prepare("SELECT id, uid FROM messages WHERE folder_id=?1")?;
        let mut rows = stmt.query(params![folder_id])?;
        while let Some(r) = rows.next()? {
            let id: i64 = r.get(0)?;
            let uid: i64 = r.get(1)?;
            if !keep.contains(&(uid as u32)) {
                ids.push(id);
            }
        }
    }
    if ids.is_empty() {
        return Ok(0);
    }
    for id in &ids {
        // 附件文件跟登记行一起清，别在磁盘上留孤儿
        if let Ok(list) = attachments(conn, *id) {
            for a in list {
                let _ = std::fs::remove_file(&a.path);
            }
        }
        conn.execute("DELETE FROM attachments WHERE message_id=?1", params![id])?;
    }
    let mut n = 0usize;
    for chunk in ids.chunks(500) {
        let list = chunk
            .iter()
            .map(|i| i.to_string())
            .collect::<Vec<_>>()
            .join(",");
        n += conn.execute(&format!("DELETE FROM messages WHERE id IN ({list})"), [])?;
    }
    refresh_counts(conn, folder_id)?;
    Ok(n)
}


/// 删掉若干封。删之前按 (账号, 文件夹名, uid) 写墓碑，
/// 否则下一轮同步会把它们从服务器上又拉回来（Python 版的老毛病）。
pub fn delete_messages(conn: &Connection, ids: &[i64]) -> Result<usize> {
    if ids.is_empty() {
        return Ok(0);
    }
    let mut marks = Vec::new();
    for id in ids {
        let row: Option<(i64, String, u32)> = conn
            .query_row(
                "SELECT m.account_id, f.name, m.uid FROM messages m
                   JOIN folders f ON f.id = m.folder_id WHERE m.id = ?1",
                params![id],
                |r| Ok((r.get(0)?, r.get(1)?, r.get::<_, i64>(2)? as u32)),
            )
            .optional()?;
        if let Some((acc, fname, uid)) = row {
            if uid > 0 {
                add_tombstone(conn, acc, &fname, uid)?;
            }
            // 附件文件和登记行跟着一起清，不然磁盘会越攒越多
            if let Ok(list) = attachments(conn, *id) {
                for a in list {
                    let _ = std::fs::remove_file(&a.path);
                }
            }
            conn.execute("DELETE FROM attachments WHERE message_id=?1", params![id])?;
            marks.push(id.to_string());
        }
    }
    let list = marks.join(",");
    let n = conn.execute(&format!("DELETE FROM messages WHERE id IN ({list})"), [])?;
    // 统计数（收件箱未读数）跟着走
    let mut folders: Vec<i64> = Vec::new();
    let mut stmt = conn.prepare("SELECT id FROM folders")?;
    let rows = stmt.query_map([], |r| r.get(0))?;
    for r in rows {
        folders.push(r?);
    }
    for fid in folders {
        refresh_counts(conn, fid)?;
    }
    Ok(n)
}

/// 批量标红旗
pub fn set_flagged_many(conn: &Connection, ids: &[i64], flagged: bool) -> Result<usize> {
    if ids.is_empty() {
        return Ok(0);
    }
    let marks = vec!["?"; ids.len()].join(",");
    let sql = format!("UPDATE messages SET flagged = ? WHERE id IN ({marks})");
    let mut args: Vec<i64> = vec![if flagged { 1 } else { 0 }];
    args.extend_from_slice(ids);
    Ok(conn.execute(&sql, rusqlite::params_from_iter(args.iter()))?)
}

/// 把账号标成微软 OAuth，并记下 refresh_token（密码位留空）
pub fn set_account_oauth(conn: &Connection, id: i64, refresh: &str) -> Result<()> {
    conn.execute(
        "UPDATE accounts SET oauth='ms', oauth_secret=?1, secret='' WHERE id=?2",
        params![refresh, id],
    )?;
    Ok(())
}

/// 按 id 取一个账号（发信要用它的 SMTP 配置）
pub fn account_by_id(conn: &Connection, id: i64) -> Result<Option<Account>> {
    let mut stmt = conn.prepare(
        "SELECT id, email, display_name, provider, imap_host, imap_port, smtp_host, smtp_port,
                smtp_ssl, starttls, username, secret, oauth, color, signature, sync_days, oauth_secret,
                COALESCE(proxy,'')
           FROM accounts WHERE id = ?1",
    )?;
    let acc = stmt
        .query_row(params![id], |r| {
            Ok(Account {
                id: r.get(0)?,
                email: r.get(1)?,
                display_name: r.get(2)?,
                provider: r.get(3)?,
                imap_host: r.get(4)?,
                imap_port: r.get::<_, i64>(5)? as u16,
                smtp_host: r.get(6)?,
                smtp_port: r.get::<_, i64>(7)? as u16,
                smtp_ssl: r.get::<_, i64>(8)? != 0,
                starttls: r.get::<_, i64>(9)? != 0,
                username: r.get(10)?,
                secret: crate::secret::reveal(&r.get::<_, String>(11)?),
                oauth: r.get(12)?,
                color: r.get(13)?,
                signature: r.get(14)?,
                sync_days: r.get::<_, i64>(15)? as i32,
                oauth_secret: r.get(16)?,
                proxy: r.get(17)?,
            })
        })
        .optional()?;
    Ok(acc)
}

pub fn get_setting(conn: &Connection, key: &str) -> Result<Option<String>> {
    Ok(conn
        .query_row("SELECT value FROM settings WHERE key=?1", params![key], |r| r.get(0))
        .optional()?)
}

pub fn set_setting(conn: &Connection, key: &str, value: &str) -> Result<()> {
    conn.execute(
        "INSERT INTO settings(key, value) VALUES(?1, ?2)
         ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        params![key, value],
    )?;
    Ok(())
}

/// 修一次「列表摘要里是 CSS / HTML 代码」的老邮件。
///
/// 早期只给 HTML 正文的邮件取摘要时只去了标签、没先扔掉 `<style>`/`<script>`，
/// 于是 `.fix_media,.netease_mail_readhtml{display:block!important}` 这种 CSS
/// 就跑到列表第二行去了（用户报的乱码）。只挑明显是代码的行重算，正常摘要不碰。
pub fn repair_bad_snippets(conn: &Connection) -> Result<usize> {
    let mut stmt = conn.prepare(
        "SELECT id, COALESCE(body_text,''), COALESCE(body_html,'') FROM messages
          WHERE snippet LIKE '%{%' OR snippet LIKE '%<%'
             OR snippet LIKE '%!important%' OR snippet LIKE '%@media%'
             OR snippet LIKE '%display:%' OR snippet LIKE '%font-family%'
             OR snippet LIKE '%[cid:%' OR snippet LIKE '%mailto:%'
             OR snippet LIKE '%HTML%' OR snippet LIKE '%.css%'",
    )?;
    let rows: Vec<(i64, String, String)> = stmt
        .query_map([], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))?
        .collect::<std::result::Result<Vec<_>, _>>()?;
    drop(stmt);
    let mut fixed = 0usize;
    for (id, body_text, body_html) in rows {
        let plain = crate::mime::best_plain(&body_text, &body_html);
        let sn = crate::mime::make_snippet(&plain);
        // 换一路还是代码/空的：宁可不动，别写回同样的垃圾
        if sn.trim().is_empty() || crate::mime::looks_like_code(&sn) {
            continue;
        }
        conn.execute("UPDATE messages SET snippet=?1 WHERE id=?2", params![sn, id])?;
        fixed += 1;
    }
    Ok(fixed)
}

/// 删掉的 uid 记成墓碑，下一轮同步不会再把它拉回来（Python 版踩过的坑）
pub fn add_tombstone(conn: &Connection, account_id: i64, folder_name: &str, uid: u32) -> Result<()> {
    conn.execute(
        "INSERT OR REPLACE INTO deleted_uids(account_id, folder_name, uid, ts) VALUES(?1, ?2, ?3, ?4)",
        params![account_id, folder_name, uid, chrono::Utc::now().timestamp()],
    )?;
    Ok(())
}

pub fn is_tombstoned(conn: &Connection, account_id: i64, folder_name: &str, uid: u32) -> Result<bool> {
    let n: i64 = conn.query_row(
        "SELECT COUNT(1) FROM deleted_uids WHERE account_id=?1 AND folder_name=?2 AND uid=?3",
        params![account_id, folder_name, uid],
        |r| r.get(0),
    )?;
    Ok(n > 0)
}

/// 这个账户这个文件夹里本地删过、但还没推到服务器的 uid（按时间从旧到新）
pub fn tombstones(conn: &Connection, account_id: i64, folder_name: &str) -> Result<Vec<u32>> {
    let mut stmt = conn.prepare(
        "SELECT uid FROM deleted_uids WHERE account_id=?1 AND folder_name=?2 ORDER BY ts ASC",
    )?;
    let rows = stmt.query_map(params![account_id, folder_name], |r| r.get::<_, u32>(0))?;
    let mut out = Vec::new();
    for r in rows {
        out.push(r?);
    }
    Ok(out)
}

/// 推成功之后把墓碑撤掉（服务器那边已经没了，再留着只会一直重推）
pub fn clear_tombstones(
    conn: &Connection,
    account_id: i64,
    folder_name: &str,
    uids: &[u32],
) -> Result<()> {
    for uid in uids {
        conn.execute(
            "DELETE FROM deleted_uids WHERE account_id=?1 AND folder_name=?2 AND uid=?3",
            params![account_id, folder_name, uid],
        )?;
    }
    Ok(())
}

/// 把一个文件夹的墓碑全清掉。
///
/// 用在「全量收取」之前：全量的意思就是照服务器重新对一遍，本地删过但服务器
/// 还留着的邮件必须能回来。误删、或者墓碑被误记一封（本地没有、服务器还在），
/// 都靠点一次全量自愈；平时每分钟的增量同步照旧尊重墓碑，删掉的不往回拉。
pub fn clear_tombstones_all(
    conn: &Connection,
    account_id: i64,
    folder_name: &str,
) -> Result<usize> {
    let n = conn.execute(
        "DELETE FROM deleted_uids WHERE account_id=?1 AND folder_name=?2",
        params![account_id, folder_name],
    )?;
    Ok(n)
}

/* --------------------------------------------------------------- 通讯录 */

#[derive(Debug, Clone, serde::Serialize)]
pub struct Contact {
    pub email: String,
    pub name: String,
    pub ts: i64,
}

pub fn contacts(conn: &Connection, like: Option<&str>) -> Result<Vec<Contact>> {
    let pattern = format!("%{}%", like.unwrap_or("").trim());
    let mut stmt = conn.prepare(
        "SELECT email, COALESCE(name,''), COALESCE(ts,0) FROM contacts
          WHERE ?1='%%' OR email LIKE ?1 OR COALESCE(name,'') LIKE ?1
          ORDER BY ts DESC LIMIT 500",
    )?;
    let rows = stmt.query_map(params![pattern], |r| {
        Ok(Contact { email: r.get(0)?, name: r.get(1)?, ts: r.get(2)? })
    })?;
    let mut out = Vec::new();
    for r in rows {
        out.push(r?);
    }
    Ok(out)
}

/// 加一条；已经在里面就只更新名字。返回 true 表示这次是新加的
pub fn add_contact(conn: &Connection, email: &str, name: &str) -> Result<bool> {
    let email = email.trim().to_lowercase();
    if email.is_empty() || !email.contains('@') {
        return Err(Error::Config("这个地址不像邮箱".into()));
    }
    let exists: i64 = conn.query_row(
        "SELECT COUNT(1) FROM contacts WHERE email=?1",
        params![email],
        |r| r.get(0),
    )?;
    conn.execute(
        "INSERT INTO contacts(email, name, ts) VALUES(?1, ?2, ?3)
         ON CONFLICT(email) DO UPDATE SET name=CASE WHEN excluded.name<>'' THEN excluded.name ELSE contacts.name END",
        params![email, name.trim(), chrono::Utc::now().timestamp()],
    )?;
    Ok(exists == 0)
}

pub fn delete_contact(conn: &Connection, email: &str) -> Result<()> {
    conn.execute("DELETE FROM contacts WHERE email=?1", params![email.trim().to_lowercase()])?;
    Ok(())
}

/* ------------------------------------------------------- 翻译缓存（translations） */

pub fn translation_get(conn: &Connection, msg_id: i64, lang: &str) -> Result<Option<String>> {
    Ok(conn
        .query_row(
            "SELECT text FROM translations WHERE msg_id=?1 AND lang=?2",
            params![msg_id, lang],
            |r| r.get::<_, String>(0),
        )
        .optional()?)
}

pub fn translation_put(conn: &Connection, msg_id: i64, lang: &str, text: &str) -> Result<()> {
    conn.execute(
        "INSERT INTO translations(msg_id, lang, text, ts) VALUES(?1, ?2, ?3, ?4)
         ON CONFLICT(msg_id, lang) DO UPDATE SET text=excluded.text, ts=excluded.ts",
        params![msg_id, lang, text, chrono::Utc::now().timestamp()],
    )?;
    Ok(())
}

/* ------------------------------------------------- 备注 / 待办 / 标签 / 延后 */

/// 邮件备注（读信页「备注」写一段，列表里给个铅笔标记）
pub fn set_note(conn: &Connection, id: i64, note: &str) -> Result<()> {
    conn.execute("UPDATE messages SET note=?2 WHERE id=?1", params![id, note])?;
    Ok(())
}

/// 标为待办 / 取消待办（due 是毫秒时间戳，0 表示不提醒）
pub fn set_todo(conn: &Connection, id: i64, todo: bool, due: i64) -> Result<()> {
    conn.execute(
        "UPDATE messages SET todo=?2, todo_due=?3, todo_done=0 WHERE id=?1",
        params![id, if todo { 1 } else { 0 }, due],
    )?;
    Ok(())
}

/// 标签：逗号分隔的一串，空就是清掉
pub fn set_labels(conn: &Connection, id: i64, labels: &str) -> Result<()> {
    conn.execute("UPDATE messages SET labels=?2 WHERE id=?1", params![id, labels])?;
    Ok(())
}

/// 一封邮件现在的标签（推送前算增删用）
pub fn message_labels(conn: &Connection, id: i64) -> Result<String> {
    Ok(conn
        .query_row("SELECT COALESCE(labels,'') FROM messages WHERE id=?1", params![id], |r| r.get(0))
        .unwrap_or_default())
}

/// 一批本地邮件在服务器上的落点：(账号, 邮箱路径, uid)，uid>0 的才推得动
pub fn label_targets(conn: &Connection, ids: &[i64]) -> Result<Vec<(i64, String, u32)>> {
    let mut out = Vec::new();
    for chunk in ids.chunks(300) {
        let marks = vec!["?"; chunk.len()].join(",");
        let sql = format!(
            "SELECT m.account_id, f.name, m.uid FROM messages m JOIN folders f ON f.id=m.folder_id \
             WHERE m.uid>0 AND m.id IN ({marks})"
        );
        let mut stmt = conn.prepare(&sql)?;
        let rows = stmt.query_map(rusqlite::params_from_iter(chunk.iter()), |r| {
            Ok((r.get::<_, i64>(0)?, r.get::<_, String>(1)?, r.get::<_, u32>(2)?))
        })?;
        for row in rows {
            out.push(row?);
        }
    }
    Ok(out)
}

/// 带某个标签的邮件 id（改名前先记下来，改完照着这些推服务器）
pub fn ids_with_label(conn: &Connection, name: &str) -> Result<Vec<i64>> {
    let like = format!("%{name}%");
    let mut stmt = conn.prepare(
        "SELECT id FROM messages WHERE uid>0 AND labels LIKE ?1
           AND (',' || COALESCE(labels,'') || ',') LIKE ?2",
    )?;
    let rows = stmt.query_map(params![like, format!("%,{name},%")], |r| r.get::<_, i64>(0))?;
    let mut out = Vec::new();
    for r in rows {
        out.push(r?);
    }
    Ok(out)
}

/// 某账号里所有带标签的邮件 id（「把标签全推到服务器」用）
pub fn ids_with_any_label(conn: &Connection, account_id: i64) -> Result<Vec<i64>> {
    let mut stmt = conn.prepare(
        "SELECT id FROM messages WHERE uid>0 AND account_id=?1 AND COALESCE(labels,'')<>''",
    )?;
    let rows = stmt.query_map(params![account_id], |r| r.get::<_, i64>(0))?;
    let mut out = Vec::new();
    for r in rows {
        out.push(r?);
    }
    Ok(out)
}

/// 稍后处理：到点后从「延后」视图回到收件箱
pub fn set_snooze(conn: &Connection, id: i64, until: i64) -> Result<()> {
    conn.execute("UPDATE messages SET snooze_until=?2 WHERE id=?1", params![id, until])?;
    Ok(())
}

/// 记一下「最近查看」时间
pub fn touch_viewed(conn: &Connection, id: i64) -> Result<()> {
    conn.execute(
        "UPDATE messages SET viewed_at=?2 WHERE id=?1",
        params![id, chrono::Utc::now().timestamp()],
    )?;
    Ok(())
}

/// 最近查看过的邮件（按查看时间倒序；侧栏「最近查看」用）
pub fn recent_viewed(conn: &Connection, limit: i64) -> Result<Vec<MessageRow>> {
    let mut stmt = conn.prepare(
        "SELECT m.id, m.account_id, m.folder_id, m.uid, m.subject, m.from_name, m.from_addr,
                m.date_ts, m.seen, m.flagged, m.has_attachment, m.snippet, m.labels
           FROM messages m
          WHERE COALESCE(m.viewed_at,0) > 0
          ORDER BY m.viewed_at DESC LIMIT ?1",
    )?;
    let rows = stmt.query_map(params![limit], map_message_row)?;
    let mut out = Vec::new();
    for row in rows {
        out.push(row?);
    }
    Ok(out)
}

/// 「最近查看的邮件」弹窗一行：查看时间、主题、发件人、邮箱、备注
#[derive(Debug, Clone, serde::Serialize)]
pub struct RecentRow {
    pub id: i64,
    pub subject: String,
    pub from_name: String,
    pub from_addr: String,
    pub account: String,
    pub viewed_at: i64,
    pub note: String,
}

/// 最近看过的邮件（按查看时间倒序），带账号与备注，给独立弹窗用
pub fn recent_viewed_rows(conn: &Connection, limit: i64) -> Result<Vec<RecentRow>> {
    let mut stmt = conn.prepare(
        "SELECT m.id, COALESCE(m.subject,''), COALESCE(m.from_name,''), COALESCE(m.from_addr,''),
                COALESCE(a.email,''), COALESCE(m.viewed_at,0), COALESCE(m.note,'')
           FROM messages m LEFT JOIN accounts a ON a.id = m.account_id
          WHERE COALESCE(m.viewed_at,0) > 0
          ORDER BY m.viewed_at DESC, m.id DESC LIMIT ?1",
    )?;
    let rows = stmt.query_map(params![limit], |r| {
        Ok(RecentRow {
            id: r.get(0)?,
            subject: r.get(1)?,
            from_name: r.get(2)?,
            from_addr: r.get(3)?,
            account: r.get(4)?,
            viewed_at: r.get(5)?,
            note: r.get(6)?,
        })
    })?;
    let mut out = Vec::new();
    for row in rows {
        out.push(row?);
    }
    Ok(out)
}
/// 有备注/待办/标签的邮件（侧栏「备注」「待办」视图用）
pub fn view_extra(conn: &Connection, kind: &str, limit: i64, offset: i64) -> Result<Vec<MessageRow>> {
    let cond = match kind {
        "notes" => "TRIM(COALESCE(m.note,'')) <> ''",
        "todos" => "m.todo = 1 AND m.todo_done = 0",
        _ => "1 = 1",
    };
    let sql = format!(
        "SELECT m.id, m.account_id, m.folder_id, m.uid, m.subject, m.from_name, m.from_addr,
                m.date_ts, m.seen, m.flagged, m.has_attachment, m.snippet, m.labels
           FROM messages m WHERE {cond}
          ORDER BY m.date_ts DESC, m.id DESC LIMIT ?1 OFFSET ?2"
    );
    let mut stmt = conn.prepare(&sql)?;
    let rows = stmt.query_map(params![limit, offset.max(0)], map_message_row)?;
    let mut out = Vec::new();
    for row in rows {
        out.push(row?);
    }
    Ok(out)
}

/// 一封邮件的备注/待办/标签（读信页要显示）
#[derive(Debug, Clone, Default, serde::Serialize)]
pub struct MessageExtra {
    pub note: String,
    pub labels: String,
    pub todo: bool,
    pub todo_due: i64,
}

pub fn message_extra(conn: &Connection, id: i64) -> Result<MessageExtra> {
    let out = conn
        .query_row(
            "SELECT COALESCE(note,''), COALESCE(labels,''), COALESCE(todo,0), COALESCE(todo_due,0)
               FROM messages WHERE id=?1",
            params![id],
            |r| {
                Ok(MessageExtra {
                    note: r.get(0)?,
                    labels: r.get(1)?,
                    todo: r.get::<_, i64>(2)? != 0,
                    todo_due: r.get(3)?,
                })
            },
        )
        .optional()?;
    Ok(out.unwrap_or_default())
}

/// 归档：把邮件挪到该账号的「归档」文件夹，没有就建一个
pub fn archive_messages(conn: &Connection, ids: &[i64]) -> Result<usize> {
    let mut n = 0;
    for id in ids {
        let acc: Option<i64> = conn
            .query_row("SELECT account_id FROM messages WHERE id=?1", params![id], |r| r.get(0))
            .optional()?;
        let Some(acc) = acc else { continue };
        let fid = ensure_role_folder(conn, acc, "archive", "Archive", "归档")?;
        conn.execute("UPDATE messages SET folder_id=?2 WHERE id=?1", params![id, fid])?;
        n += 1;
    }
    let _ = refresh_all_counts(conn);
    Ok(n)
}

/// 挪到指定文件夹（右键「移动到」）
pub fn move_messages(conn: &Connection, ids: &[i64], folder_id: i64) -> Result<usize> {
    if ids.is_empty() {
        return Ok(0);
    }
    let marks = vec!["?"; ids.len()].join(",");
    let sql = format!("UPDATE messages SET folder_id=? WHERE id IN ({marks})");
    let mut args: Vec<i64> = vec![folder_id];
    args.extend_from_slice(ids);
    let n = conn.execute(&sql, rusqlite::params_from_iter(args.iter()))?;
    let _ = refresh_all_counts(conn);
    Ok(n)
}

/// 单个文件夹（按 id）
pub fn folder_by_id(conn: &Connection, id: i64) -> Result<Option<Folder>> {
    let out = conn
        .query_row(
            "SELECT id, account_id, name, COALESCE(display,''), COALESCE(role,'custom'),
                    COALESCE(unread,0), COALESCE(total,0)
               FROM folders WHERE id=?1",
            params![id],
            |r| {
                Ok(Folder {
                    id: r.get(0)?,
                    account_id: r.get(1)?,
                    name: r.get(2)?,
                    display: r.get(3)?,
                    role: r.get(4)?,
                    unread: r.get(5)?,
                    total: r.get(6)?,
                })
            },
        )
        .optional()?;
    Ok(out)
}

/// 删掉本地这个文件夹（以及里面的邮件和附件）。服务器那边由调用方先删。
pub fn remove_folder(conn: &Connection, folder_id: i64) -> Result<usize> {
    let n: i64 =
        conn.query_row("SELECT COUNT(*) FROM messages WHERE folder_id=?1", params![folder_id], |r| r.get(0))?;
    conn.execute(
        "DELETE FROM attachments WHERE message_id IN (SELECT id FROM messages WHERE folder_id=?1)",
        params![folder_id],
    )?;
    conn.execute("DELETE FROM messages WHERE folder_id=?1", params![folder_id])?;
    conn.execute("DELETE FROM folders WHERE id=?1", params![folder_id])?;
    Ok(n as usize)
}

pub fn ensure_folder(
    conn: &Connection,
    account_id: i64,
    name: &str,
    display: &str,
    role: &str,
) -> Result<i64> {
    if let Some(id) = conn
        .query_row(
            "SELECT id FROM folders WHERE account_id=?1 AND name=?2",
            params![account_id, name],
            |r| r.get::<_, i64>(0),
        )
        .optional()?
    {
        return Ok(id);
    }
    conn.execute(
        "INSERT INTO folders(account_id, name, display, role, unread, total)
         VALUES(?1, ?2, ?3, ?4, 0, 0)",
        params![account_id, name, display, role],
    )?;
    Ok(conn.last_insert_rowid())
}

/// 找/建一个按角色定位的文件夹：
/// 先按 role 认（服务器上同一种夹可能有两个名字，163 就有「垃圾邮件」和 Junk），
/// 认到就直接用，认不到才按给定的名字建，免得规则动作又凿出第三个同名夹。
pub fn ensure_role_folder(
    conn: &Connection,
    account_id: i64,
    role: &str,
    name: &str,
    display: &str,
) -> Result<i64> {
    if let Some(id) = conn
        .query_row(
            "SELECT id FROM folders WHERE account_id=?1 AND role=?2 ORDER BY id LIMIT 1",
            params![account_id, role],
            |r| r.get::<_, i64>(0),
        )
        .optional()?
    {
        return Ok(id);
    }
    ensure_folder(conn, account_id, name, display, role)
}

/// 服务器改名成功后改本地：这条夹子换名字，挂在它下面的子夹前缀也跟着换。
pub fn rename_folder_local(
    conn: &Connection,
    folder_id: i64,
    new_path: &str,
    new_display: &str,
) -> Result<()> {
    let (account_id, old, old_disp): (i64, String, String) = conn.query_row(
        "SELECT account_id, name, COALESCE(NULLIF(display,''), name) FROM folders WHERE id=?1",
        params![folder_id],
        |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
    )?;
    conn.execute(
        "UPDATE folders SET name=?2, display=?3 WHERE id=?1",
        params![folder_id, new_path, new_display],
    )?;
    let sep = if old.contains('/') || !old.contains('\\') { "/" } else { "\\" };
    let prefix = format!("{old}{sep}");
    let mut stmt = conn.prepare(
        "SELECT id, name, COALESCE(NULLIF(display,''), name) FROM folders
          WHERE account_id=?1 AND name LIKE ?2",
    )?;
    let kids: Vec<(i64, String, String)> = stmt
        .query_map(params![account_id, format!("{prefix}%")], |r| {
            Ok((r.get(0)?, r.get(1)?, r.get(2)?))
        })?
        .collect::<std::result::Result<Vec<_>, _>>()?;
    for (id, name, disp) in kids {
        let tail = name.strip_prefix(&prefix).unwrap_or("");
        conn.execute(
            "UPDATE folders SET name=?2, display=?3 WHERE id=?1",
            params![
                id,
                format!("{new_path}{sep}{tail}"),
                disp.replacen(&old_disp, new_display, 1)
            ],
        )?;
    }
    Ok(())
}

fn refresh_all_counts(conn: &Connection) -> Result<()> {
    let mut ids: Vec<i64> = Vec::new();
    {
        let mut stmt = conn.prepare("SELECT id FROM folders")?;
        let rows = stmt.query_map([], |r| r.get(0))?;
        for r in rows {
            ids.push(r?);
        }
    }
    for fid in ids {
        refresh_counts(conn, fid)?;
    }
    Ok(())
}

/* ------------------------------------------------------------------ 规则 */

#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
pub struct RuleRow {
    pub id: i64,
    pub name: String,
    pub enabled: bool,
    pub priority: i64,
    pub match_all: bool,
    /// 只对某个账户生效；None＝全部账户
    pub account_id: Option<i64>,
    /// JSON：`[{"field":"from","op":"contains","value":"aliyun"}]`
    pub conditions: String,
    /// JSON：`[{"kind":"label","value":"账单"}]`
    pub actions: String,
    pub source: String,
}

/// 改账户资料：显示名、颜色、签名、同步天数（密码/服务器参数不动，那些走添加流程）
pub fn update_account(
    conn: &Connection,
    id: i64,
    display_name: &str,
    color: &str,
    signature: &str,
    sync_days: i32,
) -> Result<()> {
    conn.execute(
        "UPDATE accounts SET display_name=?2, color=?3, signature=?4, sync_days=?5 WHERE id=?1",
        params![id, display_name, color, signature, sync_days],
    )?;
    Ok(())
}

/// 邮箱设置窗（普通版 AccountsDialog 右侧 5 个 tab）：连接参数、密码、显示、签名一起改。
/// 密码框留空 = 不改原来的；IMAP/SMTP 主机留空 = 保持原值。
#[allow(clippy::too_many_arguments)]
pub fn update_account_full(
    conn: &Connection,
    id: i64,
    display_name: &str,
    color: &str,
    signature: &str,
    sync_days: i32,
    imap_host: &str,
    imap_port: i32,
    smtp_host: &str,
    smtp_port: i32,
    smtp_ssl: bool,
    starttls: bool,
    secret: &str,
) -> Result<()> {
    conn.execute(
        "UPDATE accounts SET
            display_name=?2, color=?3, signature=?4, sync_days=?5,
            imap_host=CASE WHEN ?6='' THEN imap_host ELSE ?6 END,
            imap_port=?7,
            smtp_host=CASE WHEN ?8='' THEN smtp_host ELSE ?8 END,
            smtp_port=?9, smtp_ssl=?10, starttls=?11,
            secret=CASE WHEN ?12='' THEN secret ELSE ?12 END,
            username=CASE WHEN ?12='' THEN username ELSE ?13 END
         WHERE id=?1",
        params![
            id,
            display_name,
            color,
            signature,
            sync_days,
            imap_host,
            imap_port,
            smtp_host,
            smtp_port,
            smtp_ssl as i32,
            starttls as i32,
            secret,
            if secret.is_empty() {
                String::new()
            } else {
                conn.query_row(
                    "SELECT email FROM accounts WHERE id=?1",
                    params![id],
                    |r| r.get::<_, String>(0),
                )
                .unwrap_or_default()
            }
        ],
    )?;
    Ok(())
}

/// 删账户：这个账号的邮件、附件、文件夹、墓碑一起清掉（库里的东西不留孤儿）
pub fn delete_account(conn: &Connection, id: i64) -> Result<usize> {
    let keep: i64 =
        conn.query_row("SELECT COUNT(*) FROM messages WHERE account_id=?1", params![id], |r| r.get(0))?;
    conn.execute(
        "DELETE FROM attachments WHERE message_id IN (SELECT id FROM messages WHERE account_id=?1)",
        params![id],
    )?;
    conn.execute("DELETE FROM messages WHERE account_id=?1", params![id])?;
    conn.execute("DELETE FROM folders WHERE account_id=?1", params![id])?;
    conn.execute("DELETE FROM deleted_uids WHERE account_id=?1", params![id])?;
    conn.execute("DELETE FROM accounts WHERE id=?1", params![id])?;
    Ok(keep as usize)
}

/// 附件中心：全库附件按邮件时间倒序，可按文件名/主题/发件人过滤
pub fn attachments_all(conn: &Connection, q: &str, limit: i64) -> Result<Vec<AttachItem>> {
    let like = format!("%{}%", q.trim());
    let mut stmt = conn.prepare(
        "SELECT a.id, a.message_id, COALESCE(a.name,''), COALESCE(a.ctype,''), COALESCE(a.size,0),
                COALESCE(a.path,''), COALESCE(m.subject,''), COALESCE(m.from_name,''),
                COALESCE(m.from_addr,''), COALESCE(m.date_ts,0), COALESCE(m.account_id,0),
                COALESCE(m.folder_id,0)
           FROM attachments a JOIN messages m ON m.id = a.message_id
          WHERE (?1 = '%%' OR a.name LIKE ?1 OR m.subject LIKE ?1 OR m.from_name LIKE ?1 OR m.from_addr LIKE ?1)
          ORDER BY m.date_ts DESC, a.id DESC LIMIT ?2",
    )?;
    let rows = stmt.query_map(params![like, limit], |r| {
        Ok(AttachItem {
            id: r.get(0)?,
            message_id: r.get(1)?,
            name: r.get(2)?,
            ctype: r.get(3)?,
            size: r.get(4)?,
            path: r.get(5)?,
            subject: r.get(6)?,
            from_name: r.get(7)?,
            from_addr: r.get(8)?,
            date_ts: r.get(9)?,
            account_id: r.get(10)?,
            folder_id: r.get(11)?,
        })
    })?;
    let mut out = Vec::new();
    for row in rows {
        out.push(row?);
    }
    Ok(out)
}

/// 标签统计：labels 是逗号分隔串，这里拉全表在内存里数
pub fn labels_summary(conn: &Connection) -> Result<Vec<LabelCount>> {
    labels_summary_of(conn, None)
}

/// 标签汇总；传 account_id 就只统计这个账户下用过的标签（侧栏「标签」那一组要用）
pub fn labels_summary_of(conn: &Connection, account_id: Option<i64>) -> Result<Vec<LabelCount>> {
    let mut stmt = conn.prepare(
        "SELECT COALESCE(labels,'') FROM messages
          WHERE COALESCE(labels,'') <> '' AND (?1 IS NULL OR account_id = ?1)",
    )?;
    let rows = stmt.query_map(params![account_id], |r| r.get::<_, String>(0))?;
    let mut map: std::collections::BTreeMap<String, i64> = std::collections::BTreeMap::new();
    for row in rows {
        for part in row?.split(',') {
            let name = part.trim();
            if !name.is_empty() {
                *map.entry(name.to_string()).or_insert(0) += 1;
            }
        }
    }
    Ok(map
        .into_iter()
        .map(|(label, count)| LabelCount { label, count })
        .collect())
}

/// 改标签名：把所有邮件 labels 里的 old 换成 new（new 为空就是删这个标签）
pub fn rename_label(conn: &Connection, old: &str, new: &str) -> Result<usize> {
    let old = old.trim();
    if old.is_empty() {
        return Ok(0);
    }
    let mut stmt = conn.prepare("SELECT id, COALESCE(labels,'') FROM messages WHERE labels LIKE ?1")?;
    let rows: Vec<(i64, String)> = stmt
        .query_map(params![format!("%{}%", old)], |r| Ok((r.get(0)?, r.get(1)?)))?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    drop(stmt);
    let new = new.trim();
    let mut changed = 0usize;
    for (id, labels) in rows {
        let mut items: Vec<String> = labels
            .split(',')
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty())
            .collect();
        let before = items.clone();
        items.retain(|s| s != old);
        if !new.is_empty() && !items.iter().any(|s| s == new) {
            items.push(new.to_string());
        }
        if items != before {
            conn.execute(
                "UPDATE messages SET labels=?1 WHERE id=?2",
                params![items.join(","), id],
            )?;
            changed += 1;
        }
    }
    Ok(changed)
}

pub fn delete_label(conn: &Connection, name: &str) -> Result<usize> {
    rename_label(conn, name, "")
}

/// 到点的待办（within 秒内到期的那种），提醒用；within=0 表示所有未到期的
pub fn due_todos(conn: &Connection, within: i64, limit: i64) -> Result<Vec<TodoItem>> {
    let now = chrono::Utc::now().timestamp();
    let edge = if within > 0 { now + within } else { i64::MAX };
    let mut stmt = conn.prepare(
        "SELECT id, COALESCE(subject,''), COALESCE(from_name,''), COALESCE(from_addr,''),
                COALESCE(date_ts,0), COALESCE(todo_due,0)
           FROM messages
          WHERE COALESCE(todo,0) = 1 AND COALESCE(todo_done,0) = 0
            AND COALESCE(todo_due,0) > 0 AND COALESCE(todo_due,0) <= ?1
          ORDER BY todo_due ASC LIMIT ?2",
    )?;
    let rows = stmt.query_map(params![edge, limit], |r| {
        Ok(TodoItem {
            id: r.get(0)?,
            subject: r.get(1)?,
            from_name: r.get(2)?,
            from_addr: r.get(3)?,
            date_ts: r.get(4)?,
            todo_due: r.get(5)?,
        })
    })?;
    let mut out = Vec::new();
    for row in rows {
        out.push(row?);
    }
    Ok(out)
}

/// 清空「最近查看」记录
pub fn clear_viewed(conn: &Connection) -> Result<usize> {
    Ok(conn.execute("UPDATE messages SET viewed_ts=0 WHERE COALESCE(viewed_ts,0) <> 0", [])?)
}

pub fn rules(conn: &Connection) -> Result<Vec<RuleRow>> {
    let mut stmt = conn.prepare(
        "SELECT id, name, COALESCE(enabled,1), COALESCE(priority,100), COALESCE(match_all,1),
                COALESCE(conditions,'[]'), COALESCE(actions,'[]'), COALESCE(source,''), account_id
           FROM rules ORDER BY priority ASC, id ASC",
    )?;
    let rows = stmt.query_map([], |r| {
        Ok(RuleRow {
            id: r.get(0)?,
            name: r.get(1)?,
            enabled: r.get::<_, i64>(2)? != 0,
            priority: r.get(3)?,
            match_all: r.get::<_, i64>(4)? != 0,
            conditions: r.get(5)?,
            actions: r.get(6)?,
            source: r.get(7)?,
            account_id: r.get::<_, Option<i64>>(8)?,
        })
    })?;
    let mut out = Vec::new();
    for r in rows {
        out.push(r?);
    }
    Ok(out)
}

pub fn save_rule(
    conn: &Connection,
    name: &str,
    enabled: bool,
    match_all: bool,
    conditions: &str,
    actions: &str,
) -> Result<i64> {
    conn.execute(
        "INSERT INTO rules(name, enabled, priority, match_all, conditions, actions, source, created_at)
         VALUES(?1, ?2, 100, ?3, ?4, ?5, 'local', ?6)",
        params![name, if enabled { 1 } else { 0 }, if match_all { 1 } else { 0 }, conditions, actions,
                chrono::Utc::now().to_rfc3339()],
    )?;
    Ok(conn.last_insert_rowid())
}

/// 新建一条规则，带启用/优先级/适用账户（编辑器用这个；老的 save_rule 给规则包灌入用）
#[allow(clippy::too_many_arguments)]
pub fn save_rule_full(
    conn: &Connection,
    name: &str,
    enabled: bool,
    match_all: bool,
    priority: i64,
    account_id: Option<i64>,
    conditions: &str,
    actions: &str,
) -> Result<i64> {
    conn.execute(
        "INSERT INTO rules(name, enabled, priority, match_all, account_id, conditions, actions, source, created_at)
         VALUES(?1, ?2, ?3, ?4, ?5, ?6, ?7, 'local', ?8)",
        params![
            name,
            if enabled { 1 } else { 0 },
            priority,
            if match_all { 1 } else { 0 },
            account_id,
            conditions,
            actions,
            chrono::Utc::now().to_rfc3339()
        ],
    )?;
    Ok(conn.last_insert_rowid())
}

/// 改一条规则的名称/启用/优先级/适用账户/条件/动作
#[allow(clippy::too_many_arguments)]
pub fn update_rule_full(
    conn: &Connection,
    id: i64,
    name: &str,
    enabled: bool,
    match_all: bool,
    priority: i64,
    account_id: Option<i64>,
    conditions: &str,
    actions: &str,
) -> Result<()> {
    let source: String = conn
        .query_row("SELECT COALESCE(source,'') FROM rules WHERE id=?1", params![id], |r| r.get(0))
        .unwrap_or_default();
    if source.starts_with("pack:") {
        return Err(Error::Config("这条规则是规则包带的，改不了；要自己定就先整包停用".into()));
    }
    conn.execute(
        "UPDATE rules SET name=?2, enabled=?3, priority=?4, match_all=?5, account_id=?6,
                conditions=?7, actions=?8 WHERE id=?1",
        params![
            id,
            name,
            if enabled { 1 } else { 0 },
            priority,
            if match_all { 1 } else { 0 },
            account_id,
            conditions,
            actions
        ],
    )?;
    Ok(())
}

pub fn delete_rule(conn: &Connection, id: i64) -> Result<()> {
    conn.execute("DELETE FROM rules WHERE id=?1", params![id])?;
    Ok(())
}

pub fn toggle_rule(conn: &Connection, id: i64, enabled: bool) -> Result<()> {
    conn.execute(
        "UPDATE rules SET enabled=?2 WHERE id=?1",
        params![id, if enabled { 1 } else { 0 }],
    )?;
    Ok(())
}

/// 改一条规则的名称/条件/动作（规则包带进来的不许改，返回错误让界面提示整包停用）
pub fn update_rule(
    conn: &Connection,
    id: i64,
    name: &str,
    match_all: bool,
    conditions: &str,
    actions: &str,
) -> Result<()> {
    let source: String = conn
        .query_row("SELECT COALESCE(source,'') FROM rules WHERE id=?1", params![id], |r| r.get(0))
        .unwrap_or_default();
    if source.starts_with("pack:") {
        return Err(Error::Config("这条规则是规则包带的，改不了；要自己定就先整包停用".into()));
    }
    conn.execute(
        "UPDATE rules SET name=?2, match_all=?3, conditions=?4, actions=?5 WHERE id=?1",
        params![id, name, if match_all { 1 } else { 0 }, conditions, actions],
    )?;
    Ok(())
}

/// 上移/下移一条规则：整体重排 priority，保证顺序真落库（规则按 priority 从上到下匹配）
pub fn move_rule(conn: &Connection, id: i64, delta: i64) -> Result<()> {
    let mut stmt = conn.prepare("SELECT id FROM rules ORDER BY priority ASC, id ASC")?;
    let ids: Vec<i64> = stmt
        .query_map([], |r| r.get::<_, i64>(0))?
        .flatten()
        .collect();
    let Some(i) = ids.iter().position(|x| *x == id) else { return Ok(()) };
    let j = if delta < 0 {
        i.saturating_sub(1)
    } else {
        (i + 1).min(ids.len().saturating_sub(1))
    };
    if i == j {
        return Ok(());
    }
    let mut next = ids.clone();
    next.swap(i, j);
    for (k, rid) in next.iter().enumerate() {
        conn.execute(
            "UPDATE rules SET priority=?2 WHERE id=?1",
            params![rid, ((k as i64) + 1) * 10],
        )?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::model::ParsedMail;

    fn mem() -> Connection {
        let conn = Connection::open_in_memory().unwrap();
        init(&conn).unwrap();
        conn
    }

    #[test]
    fn 建表后版本号是_8() {
        let conn = mem();
        let v: i64 = conn.query_row("PRAGMA user_version", [], |r| r.get(0)).unwrap();
        assert_eq!(v, SCHEMA_VERSION);
    }

    #[test]
    fn 账号能存能读_显示名称默认等于邮箱() {
        let conn = mem();
        let na = NewAccount::with_defaults("demo.account@gmail.com", "x");
        let id = upsert_account(&conn, &na).unwrap();
        assert!(id > 0);
        let a = account_by_email(&conn, "demo.account@gmail.com").unwrap().unwrap();
        assert_eq!(a.display_name, "demo.account@gmail.com");
        assert_eq!(a.imap_host, "imap.gmail.com");
    }

    #[test]
    fn 发信加密方式跟着端口走_587走starttls() {
        let conn = mem();
        // Outlook 只能走 587 STARTTLS，落库后不能还被当成隐式 TLS
        upsert_account(&conn, &NewAccount::with_defaults("me@outlook.com", "p")).unwrap();
        let a = account_by_email(&conn, "me@outlook.com").unwrap().unwrap();
        assert_eq!(a.smtp_port, 587);
        assert!(a.starttls, "587 必须标成 STARTTLS");
        assert!(!a.smtp_ssl, "587 不能同时标成隐式 TLS");

        // 老服务商仍是 465 隐式 TLS
        upsert_account(&conn, &NewAccount::with_defaults("me@163.com", "p")).unwrap();
        let b = account_by_email(&conn, "me@163.com").unwrap().unwrap();
        assert_eq!(b.smtp_port, 465);
        assert!(b.smtp_ssl && !b.starttls);

        // 改端口再存一次，加密方式要跟着改
        let mut na = NewAccount::with_defaults("me@outlook.com", "p");
        na.smtp_port = 465;
        upsert_account(&conn, &na).unwrap();
        let c = account_by_email(&conn, "me@outlook.com").unwrap().unwrap();
        assert!(c.smtp_ssl && !c.starttls, "改回 465 要回到隐式 TLS");
    }

    #[test]
    fn 同一封邮件重复落库不会变两条() {
        let conn = mem();
        let id = upsert_account(&conn, &NewAccount::with_defaults("a@b.com", "p")).unwrap();
        let fid = upsert_folder(
            &conn,
            id,
            &RemoteFolder { name: "INBOX".into(), display: "收件箱".into(), role: "inbox".into() },
        )
        .unwrap();
        let m = ParsedMail { subject: "测试".into(), snippet: "你好".into(), ..Default::default() };
        let m1 = upsert_message(&conn, id, fid, 7, 100, false, false, &m).unwrap();
        let m2 = upsert_message(&conn, id, fid, 7, 120, true, false, &m).unwrap();
        assert_eq!(m1, m2);
        refresh_counts(&conn, fid).unwrap();
        let rows = recent_messages(&conn, fid, 10, 0).unwrap();
        assert_eq!(rows.len(), 1);
        assert!(rows[0].seen);
    }
}
