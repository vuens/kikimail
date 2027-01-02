//! 同步：把服务器上的文件夹和邮件搬进本地库。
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
    /// 服务器上已经没有了、本地被清掉的封数（别的客户端删了/移走的）
    pub purged: usize,
    /// 这一轮真正新入库的邮件 id（按入库顺序）：右下角「N 封新邮件」的卡片就按它列，
    /// 否则标题写着 1 封、列表里却是这个文件夹最近的 3 封老信
    pub new_ids: Vec<i64>,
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

/// 把远端文件夹表落库，返回（本次要收的那个文件夹 id、远端文件夹总数）
async fn ensure_folders(conn: &Connection, account: &Account, folder_name: &str) -> Result<(i64, usize)> {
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
    Ok((folder_id, remote_folders.len()))
}

/// 拿文件夹 id：库里已经有就直接用，没有才去服务器 LIST 一遍。
///
/// 全量收几千封时，省掉这次 LIST 就少一次 IMAP 登录（Gmail 一次登录要二三十秒）。
async fn folder_id_or_list(conn: &Connection, account: &Account, folder_name: &str) -> Result<(i64, usize)> {
    if let Ok(list) = db::folders_all(conn) {
        if let Some(f) = list
            .iter()
            .find(|f| f.account_id == account.id && f.name == folder_name)
        {
            let mine = list.iter().filter(|x| x.account_id == account.id).count();
            return Ok((f.id, mine));
        }
    }
    ensure_folders(conn, account, folder_name).await
}

/// 一封邮件落库：解析、写正文、附件落盘、跑规则、三件自动事。
///
/// 增量收取和全量收取共用这一段，省得两边的落库逻辑（尤其是「真新增」判定）走偏。
fn store_one(
    conn: &Connection,
    account: &Account,
    folder_id: i64,
    folder_name: &str,
    m: &crate::model::RemoteMail,
    rule_list: &[db::RuleRow],
    is_inbox: bool,
    report: &mut SyncReport,
) -> Result<()> {
    if db::is_tombstoned(conn, account.id, folder_name, m.uid)? {
        report.skipped_tombstone += 1;
        return Ok(());
    }
    // 老信每次同步都会被重新取下来，这里要先看一眼它在不在库里，
    // 只有真新增才计入 inserted —— 否则每轮同步都会当「有新邮件」弹一遍。
    let existed = db::message_exists(conn, account.id, folder_id, m.uid)?;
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
            if !existed {
                report.inserted += 1;
                report.new_ids.push(mid);
            }
            return Ok(());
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
        if let Ok(hits) = crate::rules::apply(conn, mid, rule_list) {
            for name in hits {
                report.rules_hit.push(format!("{name} → uid {}", m.uid));
            }
        }
    }
    // 然后是三件自动事：黑白名单 / 自动转发 / 自动回复（开关关着就什么都不做）。
    // 全量补历史时这些老信不该再触发一封自动回复，所以只有真新增才跑。
    if is_inbox && !existed {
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
    if !existed {
        report.inserted += 1;
        report.new_ids.push(mid);
    }
    Ok(())
}

/// 同步一个文件夹里最新的 `limit` 封（`limit == 0` 时该文件夹全量）
///
/// 分两步走：先只取这一批的 uid + flags（不下载正文），本地已有的老信只更新
/// 「已读 / 星标」两列，缺的那几封才单独去取正文。这一处以前是每轮把最新 N 封
/// 的完整正文都重下一遍——一分钟一轮同步时，光 Gmail 一家就白烧几 MB 流量，
/// 也容易被服务器限流。
pub async fn sync_folder(
    conn: &Connection,
    account: &Account,
    folder_name: &str,
    limit: u32,
) -> Result<SyncReport> {
    let cfg = ImapConfig::from_account(account);
    // 本地库里已经有这个文件夹就不再去服务器 LIST 一遍（LIST 也是一次登录，二十几秒）
    let (folder_id, folders_found) = folder_id_or_list(conn, account, folder_name).await?;

    let known = db::folder_uids(conn, folder_id).unwrap_or_default();
    let (heads, mails) = imap::fetch_window(&cfg, folder_name, limit, &known).await?;
    // 规则只在写库（同步）阶段用，读之前先取出来，后面每封都拿同一份
    let rule_list = db::rules(conn).unwrap_or_default();
    // 三件自动事只对收件箱做：垃圾箱/已发送里新出现的信不该触发自动回复
    let is_inbox = crate::folders::role_for(folder_name, "") == "inbox";
    let mut report = SyncReport {
        account: account.email.clone(),
        folder: folder_name.to_string(),
        folders_found,
        ..Default::default()
    };

    let mut repush: Vec<u32> = Vec::new();
    // 已经在库里的：只同步 flags，已读状态整体跟着服务器走（网页读走了就变已读、
    // 网页标回未读也变未读）。唯一补推的是「本机刚点过已读、上次没推成功」那种，
    // 靠 seen_local 认；否则本机把旧状态反推回去，会把网页刚标的未读又吃掉。
    for (uid, seen, flagged, _size) in &heads {
        if known.contains(uid) {
            if !seen {
                if let Ok(Some(true)) = db::seen_local_pending(conn, account.id, folder_id, *uid) {
                    repush.push(*uid);
                }
            }
            let _ = db::update_flags(conn, folder_id, *uid, *seen, *flagged);
        }
    }
    for m in &mails {
        report.fetched += 1;
        store_one(conn, account, folder_id, folder_name, m, &rule_list, is_inbox, &mut report)?;
    }
    db::refresh_counts(conn, folder_id)?;
    if !repush.is_empty() {
        let _ = imap::push_seen(&cfg, folder_name, &repush, true).await;
    }
    Ok(report)
}

/// 全量补齐：把服务器这个文件夹里「本地还没有」的邮件全拉下来。
///
/// 跟 `sync_folder` 的区别是取信方式——那边取「最新 N 封」（老信会重复下载），
/// 这边先跟本地 uid 对差集，只下载缺的，所以第一次能一次收完几千封历史，
/// 之后再点也只是查一下 uid、几乎不下载正文。`limit == 0` 表示不限条数。
/// 每 200 封一批，收完一批就落库并回调一次 `progress(已拉, 已新增)`，界面能跟着涨。
pub async fn sync_folder_full(
    conn: &Connection,
    account: &Account,
    folder_name: &str,
    limit: u32,
    mut progress: impl FnMut(usize, usize),
) -> Result<SyncReport> {
    let cfg = ImapConfig::from_account(account);
    let (folder_id, folders_found) = folder_id_or_list(conn, account, folder_name).await?;

    // 全量＝照服务器重新对一遍：先把本地「删过」的记忆清掉，这样服务器上还在、
    // 本地却缺的邮件（误删、或者上一版同步漏掉的）能补回来 —— 界面上数不上
    // Gmail 网页那种"少几封、未读也对不上"就靠这一下自愈。增量同步不动墓碑。
    if limit == 0 {
        let _ = db::clear_tombstones_all(conn, account.id, folder_name);
    }

    // 本地已有的 + 用户删过的（墓碑）都算「不用再拉」：墓碑那封服务器上还在，
    // 不排掉的话每次全量都会把它重新下下来、再被跳过一遍，白跑。
    let mut known = db::folder_uids(conn, folder_id)?;
    if let Ok(deleted) = db::tombstones(conn, account.id, folder_name) {
        known.extend(deleted);
    }
    let rule_list = db::rules(conn).unwrap_or_default();
    let is_inbox = crate::folders::role_for(folder_name, "") == "inbox";
    let mut report = SyncReport {
        account: account.email.clone(),
        folder: folder_name.to_string(),
        folders_found,
        ..Default::default()
    };

    let mut repush: Vec<u32> = Vec::new();
    let (pulled, server_uids) = imap::fetch_missing_batched(&cfg, folder_name, &known, limit, |batch| {
        report.fetched += batch.len();
        for m in &batch {
            // 本机刚点过已读、还没推成功的，整轮收完统一补推（口径同 sync_folder）
            if !m.seen {
                if let Ok(Some(true)) = db::seen_local_pending(conn, account.id, folder_id, m.uid) {
                    repush.push(m.uid);
                }
            }
            // 落库失败不中断整轮：单封解析/写盘出问题不该把几千封的活儿整死
            let _ = store_one(conn, account, folder_id, folder_name, m, &rule_list, is_inbox, &mut report);
        }
        progress(report.fetched, report.inserted);
    })
    .await?;

    db::refresh_counts(conn, folder_id)?;
    // 补推「已读」：一次别塞太多 uid，服务器会拒
    for chunk in repush.chunks(200) {
        let _ = imap::push_seen(&cfg, folder_name, chunk, true).await;
    }
    // 服务器上已经没有的邮件（手机/网页那边删了、移走了）：本地那一行也要清掉，
    // 否则界面上会一直躺着一封"点开已经不存在"的幽灵邮件。
    // 只在服务器给出的 uid 表基本完整时才清（少于本地三成视为服务器抽风，别乱删）。
    if !server_uids.is_empty() && limit == 0 {
        let before = db::folder_uids(conn, folder_id).unwrap_or_default().len();
        let mut keep: std::collections::HashSet<u32> = server_uids.iter().copied().collect();
        if let Ok(td) = db::tombstones(conn, account.id, folder_name) {
            keep.extend(td);
        }
        if before > 0 && (before as f64) * 0.7 <= keep.len() as f64 {
            if let Ok(n) = db::purge_missing(conn, folder_id, &keep) {
                report.purged = n;
            }
        }
    }
    let _ = pulled;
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
