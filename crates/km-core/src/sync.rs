//! 同步：把服务器上的文件夹和最近几封邮件搬进本地库。
//!
//! 顺序刻意分成「先取、后写」：取数据是 async，写库是同步的 rusqlite，
//! 这样 Connection 不会跨 await 持有，将来挪到 Tauri 后台线程也安全。

use rusqlite::Connection;

use crate::db;
use crate::error::Result;
use crate::imap::{self, ImapConfig};
use crate::mime;
use crate::model::Account;

#[derive(Debug, Clone, Default)]
pub struct SyncReport {
    pub account: String,
    pub folder: String,
    pub folders_found: usize,
    pub fetched: usize,
    pub inserted: usize,
    pub skipped_tombstone: usize,
    pub failed: usize,
    /// 命中过滤规则的记录（「规则名 → uid」），给界面提示用
    pub rules_hit: Vec<String>,
}

/// 只同步文件夹列表（设置页里「刷新文件夹」用）
pub async fn sync_folders(conn: &Connection, account: &Account) -> Result<usize> {
    let cfg = ImapConfig::from_account(account);
    let remote = imap::list_folders(&cfg).await?;
    for f in &remote {
        db::upsert_folder(conn, account.id, f)?;
    }
    Ok(remote.len())
}

/// 同步一个文件夹里最新的 `limit` 封
pub async fn sync_folder(
    conn: &Connection,
    account: &Account,
    folder_name: &str,
    limit: u32,
) -> Result<SyncReport> {
    let cfg = ImapConfig::from_account(account);
    let remote_folders = imap::list_folders(&cfg).await?;
    let mut folder_id = 0;
    for f in &remote_folders {
        let id = db::upsert_folder(conn, account.id, f)?;
        if f.name == folder_name {
            folder_id = id;
        }
    }
    if folder_id == 0 {
        let f = crate::model::RemoteFolder {
            name: folder_name.to_string(),
            display: crate::folders::display_for(folder_name, "custom"),
            role: crate::folders::role_for(folder_name, ""),
        };
        folder_id = db::upsert_folder(conn, account.id, &f)?;
    }

    let mails = imap::fetch_newest(&cfg, folder_name, limit).await?;
    // 规则只在写库（同步）阶段用，读之前先取出来，后面每封都拿同一份
    let rule_list = db::rules(conn).unwrap_or_default();
    // 三件自动事只对收件箱做：垃圾箱/已发送里新出现的信不该触发自动回复
    let is_inbox = crate::folders::role_for(folder_name, "") == "inbox";
    let mut report = SyncReport {
        account: account.email.clone(),
        folder: folder_name.to_string(),
        folders_found: remote_folders.len(),
        fetched: mails.len(),
        ..Default::default()
    };

    for m in &mails {
        if db::is_tombstoned(conn, account.id, folder_name, m.uid)? {
            report.skipped_tombstone += 1;
            continue;
        }
        let parsed = match mime::parse(&m.raw) {
            Ok(p) => p,
            Err(_) => {
                report.failed += 1;
                // 解析不出来的也要占一行，标题先用服务器给的 uid 兜底
                let stub = crate::model::ParsedMail {
                    subject: format!("(无法解析的邮件 uid={})", m.uid),
                    date_ts: chrono::Utc::now().timestamp(),
                    ..Default::default()
                };
                let mid = db::upsert_message(
                    conn,
                    account.id,
                    folder_id,
                    m.uid,
                    m.size,
                    m.seen,
                    m.flagged,
                    &stub,
                )?;
                db::replace_attachments(conn, mid, &[])?;
                continue;
            }
        };
        let mid = db::upsert_message(
            conn,
            account.id,
            folder_id,
            m.uid,
            m.size,
            m.seen,
            m.flagged,
            &parsed,
        )?;
        // 附件直接落到本地磁盘，库里只记路径：读信页点一下就打开，不用再连服务器
        let stored = save_attachments(account.id, m.uid, &parsed.attachments)?;
        db::replace_attachments(conn, mid, &stored)?;

        // 新邮件入库后立刻跑一遍过滤规则：打标签 / 归档 / 标已读都在这一步落地
        if !rule_list.is_empty() {
            if let Ok(hits) = crate::rules::apply(conn, mid, &rule_list) {
                for name in hits {
                    report.rules_hit.push(format!("{name} → uid {}", m.uid));
                }
            }
        }
        // 然后是三件自动事：黑白名单 / 自动转发 / 自动回复（开关关着就什么都不做）
        if is_inbox {
            if let Ok(o) = crate::autoact::post_process(conn, account, &parsed, mid) {
                if o.junk {
                    report.rules_hit.push(format!("黑名单 → uid {} 进垃圾邮件", m.uid));
                }
                if o.forwarded {
                    report.rules_hit.push(format!("自动转发 → uid {}", m.uid));
                }
                if o.replied {
                    report.rules_hit.push(format!("自动回复 → uid {}", m.uid));
                }
            }
        }
        report.inserted += 1;
    }
    db::refresh_counts(conn, folder_id)?;
    Ok(report)
}

/// 把附件写到 `<home>/attachments/<账号>/<uid>/` 下，返回可入库的行
fn save_attachments(
    account_id: i64,
    uid: u32,
    items: &[crate::model::ParsedAttachment],
) -> Result<Vec<crate::model::AttachmentRow>> {
    if items.is_empty() {
        return Ok(Vec::new());
    }
    let dir = crate::home_dir()
        .join("attachments")
        .join(account_id.to_string())
        .join(uid.to_string());
    std::fs::create_dir_all(&dir)?;
    let mut out = Vec::with_capacity(items.len());
    for (i, a) in items.iter().enumerate() {
        let safe = sanitize(&a.name, i);
        let path = dir.join(format!("{}-{}", i + 1, safe));
        std::fs::write(&path, &a.bytes)?;
        out.push(crate::model::AttachmentRow {
            id: 0,
            message_id: 0,
            name: a.name.clone(),
            ctype: a.content_type.clone(),
            size: a.bytes.len() as i64,
            path: path.to_string_lossy().to_string(),
        });
    }
    Ok(out)
}

/// 文件名里不能出现的字符换成下划线，空名兜个底
fn sanitize(name: &str, idx: usize) -> String {
    let cleaned: String = name
        .chars()
        .map(|c| match c {
            '\\' | '/' | ':' | '*' | '?' | '"' | '<' | '>' | '|' => '_',
            c if c.is_control() => '_',
            c => c,
        })
        .collect();
    let trimmed = cleaned.trim().trim_matches('.');
    if trimmed.is_empty() {
        format!("attachment-{}", idx + 1)
    } else {
        trimmed.chars().take(80).collect()
    }
}
