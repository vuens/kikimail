//! SQLite 存储层。
//!
//! 表结构照 Python 版 `kikimail/db.py` 的 SCHEMA 抄过来（列名完全一致），
//! 这样两边的数据模型能对着看，将来要迁移也只需要搬行、不用改列。
//! Rust 版用自己的库文件（默认 `%KIKIMAIL_RS_HOME%/mail.db`），不碰旧库。

use std::path::Path;

use rusqlite::{params, Connection, OptionalExtension};

use crate::error::{Error, Result};
use crate::model::{Account, AttachmentRow, Folder, MessageRow, NewAccount, ParsedMail, RemoteFolder};

/// 和 Python 版的 user_version 对齐（v8 = 正文图片默认加载那一版）
pub const SCHEMA_VERSION: i64 = 8;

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
    conn.pragma_update(None, "journal_mode", "WAL")?;
    conn.pragma_update(None, "synchronous", "NORMAL")?;
    init(&conn)?;
    Ok(conn)
}

pub fn init(conn: &Connection) -> Result<()> {
    conn.execute_batch(SCHEMA)?;
    let v: i64 = conn.query_row("PRAGMA user_version", [], |r| r.get(0))?;
    if v < SCHEMA_VERSION {
        conn.pragma_update(None, "user_version", SCHEMA_VERSION)?;
    }
    Ok(())
}

pub fn upsert_account(conn: &Connection, a: &NewAccount) -> Result<i64> {
    if a.email.trim().is_empty() {
        return Err(Error::Config("邮箱地址不能为空".into()));
    }
    let now = chrono::Utc::now().to_rfc3339();
    conn.execute(
        "INSERT INTO accounts(email, display_name, provider, imap_host, imap_port, smtp_host, smtp_port,
                             smtp_ssl, starttls, username, secret, created_at)
         VALUES(?1, ?2, ?3, ?4, ?5, ?6, ?7, 1, 0, ?8, ?9, ?10)
         ON CONFLICT(email) DO UPDATE SET
             display_name=excluded.display_name,
             provider=excluded.provider,
             imap_host=excluded.imap_host,
             imap_port=excluded.imap_port,
             smtp_host=excluded.smtp_host,
             smtp_port=excluded.smtp_port,
             username=excluded.username,
             secret=excluded.secret",
        params![
            a.email,
            if a.display_name.is_empty() { a.email.clone() } else { a.display_name.clone() },
            a.provider,
            a.imap_host,
            a.imap_port,
            a.smtp_host,
            a.smtp_port,
            if a.username.is_empty() { a.email.clone() } else { a.username.clone() },
            crate::secret::protect(&a.secret),
            now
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
                smtp_ssl, starttls, username, secret, oauth, color, signature, sync_days, oauth_secret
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
             seen=excluded.seen,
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

pub fn recent_messages(conn: &Connection, folder_id: i64, limit: i64) -> Result<Vec<MessageRow>> {
    let mut stmt = conn.prepare(
        "SELECT id, account_id, folder_id, uid, subject, from_name, from_addr, date_ts,
                seen, flagged, has_attachment, snippet, labels
         FROM messages WHERE folder_id=?1 ORDER BY date_ts DESC, id DESC LIMIT ?2",
    )?;
    let rows = stmt.query_map(params![folder_id, limit], |r| {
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
pub fn search_messages(
    conn: &Connection,
    folder_id: Option<i64>,
    query: &str,
    limit: i64,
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
        if let Some(v) = low.strip_prefix("from:") {
            sql.push_str(" AND (lower(from_addr) LIKE ? OR lower(from_name) LIKE ?)");
            args.push(rusqlite::types::Value::Text(format!("%{v}%")));
            args.push(rusqlite::types::Value::Text(format!("%{v}%")));
        } else if let Some(v) = low.strip_prefix("subject:") {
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
    sql.push_str(" ORDER BY date_ts DESC, id DESC LIMIT ?");
    args.push(rusqlite::types::Value::Integer(limit));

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
    let sql = format!("UPDATE messages SET seen = ? WHERE id IN ({marks})");
    let mut args: Vec<i64> = vec![if seen { 1 } else { 0 }];
    args.extend_from_slice(ids);
    let n = conn.execute(&sql, rusqlite::params_from_iter(args.iter()))?;
    Ok(n)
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
pub fn view_messages(conn: &Connection, view: &str, limit: i64) -> Result<Vec<MessageRow>> {
    let cond = match view {
        "unread_all" => "m.seen = 0 AND f.role NOT IN ('trash','junk','sent','drafts')",
        "flagged_all" => "m.flagged = 1 AND f.role NOT IN ('trash','junk','sent','drafts')",
        "inbox_all" => "f.role = 'inbox'",
        "sent_all" => "f.role = 'sent'",
        "drafts_all" => "f.role = 'drafts'",
        "trash_all" => "f.role = 'trash'",
        _ => "1 = 1",
    };
    let sql = format!(
        "SELECT m.id, m.account_id, m.folder_id, m.uid, m.subject, m.from_name, m.from_addr,
                m.date_ts, m.seen, m.flagged, m.has_attachment, m.snippet, m.labels
           FROM messages m JOIN folders f ON f.id = m.folder_id
          WHERE {cond}
          ORDER BY m.date_ts DESC, m.id DESC LIMIT ?1"
    );
    let mut stmt = conn.prepare(&sql)?;
    let rows = stmt.query_map(params![limit], map_message_row)?;
    let mut out = Vec::new();
    for row in rows {
        out.push(row?);
    }
    Ok(out)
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
                smtp_ssl, starttls, username, secret, oauth, color, signature, sync_days, oauth_secret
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

/// 有备注/待办/标签的邮件（侧栏「备注」「待办」视图用）
pub fn view_extra(conn: &Connection, kind: &str, limit: i64) -> Result<Vec<MessageRow>> {
    let cond = match kind {
        "notes" => "TRIM(COALESCE(m.note,'')) <> ''",
        "todos" => "m.todo = 1 AND m.todo_done = 0",
        _ => "1 = 1",
    };
    let sql = format!(
        "SELECT m.id, m.account_id, m.folder_id, m.uid, m.subject, m.from_name, m.from_addr,
                m.date_ts, m.seen, m.flagged, m.has_attachment, m.snippet, m.labels
           FROM messages m WHERE {cond}
          ORDER BY m.date_ts DESC, m.id DESC LIMIT ?1"
    );
    let mut stmt = conn.prepare(&sql)?;
    let rows = stmt.query_map(params![limit], map_message_row)?;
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
        let fid = ensure_folder(conn, acc, "Archive", "归档", "archive")?;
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

/// 找/建一个按角色定位的文件夹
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
    /// JSON：`[{"field":"from","op":"contains","value":"aliyun"}]`
    pub conditions: String,
    /// JSON：`[{"kind":"label","value":"账单"}]`
    pub actions: String,
    pub source: String,
}

pub fn rules(conn: &Connection) -> Result<Vec<RuleRow>> {
    let mut stmt = conn.prepare(
        "SELECT id, name, COALESCE(enabled,1), COALESCE(priority,100), COALESCE(match_all,1),
                COALESCE(conditions,'[]'), COALESCE(actions,'[]'), COALESCE(source,'')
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
        let na = NewAccount::with_defaults("demo@example.com", "x");
        let id = upsert_account(&conn, &na).unwrap();
        assert!(id > 0);
        let a = account_by_email(&conn, "demo@example.com").unwrap().unwrap();
        assert_eq!(a.display_name, "demo@example.com");
        assert_eq!(a.imap_host, "imap.gmail.com");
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
        let rows = recent_messages(&conn, fid, 10).unwrap();
        assert_eq!(rows.len(), 1);
        assert!(rows[0].seen);
    }
}
