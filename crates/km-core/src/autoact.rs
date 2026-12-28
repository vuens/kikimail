//! 收信之后的三个自动动作：黑白名单 → 自动转发 → 自动回复。
//!
//! 口径跟普通版一致：三个开关默认全关，关了就是什么都不做，绝不会误删信；
//! 黑名单只是把新收到的这封挪进「垃圾邮件」，服务器上的副本下次收信再对齐。

use rusqlite::Connection;

use crate::db;
use crate::error::Result;
use crate::model::{Account, ParsedMail};
use crate::smtp::{self, OutgoingMail};

/// 这一封触发了哪些动作（同步报告里会写出来，方便确认到底做了什么）
#[derive(Debug, Default, Clone)]
pub struct Outcome {
    pub junk: bool,
    pub forwarded: bool,
    pub replied: bool,
}

/// 名单里的一项：`a@b.com` 精确匹配，`@b.com` 只比域名后缀
pub fn sender_matches(addr: &str, patterns: &[String]) -> bool {
    let addr = addr.trim().to_lowercase();
    if addr.is_empty() {
        return false;
    }
    for p in patterns {
        let p = p.trim().to_lowercase();
        if p.is_empty() {
            continue;
        }
        if let Some(dom) = p.strip_prefix('@') {
            if addr.ends_with(&format!("@{dom}")) {
                return true;
            }
        } else if addr == p || addr.ends_with(&format!("@{p}")) {
            return true;
        }
    }
    false
}

fn split_list(raw: Option<String>) -> Vec<String> {
    raw.unwrap_or_default()
        .split(',')
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
        .collect()
}

/// 账户级设置优先，没有就回退全局同名项
fn acc_setting(conn: &Connection, account_id: i64, key: &str) -> String {
    if let Ok(Some(v)) = db::get_setting(conn, &format!("{key}.{account_id}")) {
        if !v.is_empty() {
            return v;
        }
    }
    db::get_setting(conn, key).ok().flatten().unwrap_or_default()
}

/// 收下一封新邮件后调一次。发信失败只当没发（不能因为自动回复失败就丢掉这封信）
pub fn post_process(
    conn: &Connection,
    account: &Account,
    parsed: &ParsedMail,
    msg_id: i64,
) -> Result<Outcome> {
    let mut out = Outcome::default();
    let addr = parsed.from_addr.trim().to_lowercase();
    let me = account.email.trim().to_lowercase();
    if addr.is_empty() || addr == me {
        return Ok(out);
    }

    // 1) 黑白名单：命中黑名单且没命中白名单 → 挪进垃圾邮件（不删）
    let black = split_list(db::get_setting(conn, "black_senders")?);
    let white = split_list(db::get_setting(conn, "white_senders")?);
    if !black.is_empty() && sender_matches(&addr, &black) && !sender_matches(&addr, &white) {
        if let Ok(list) = db::folders(conn, account.id) {
            if let Some(junk) = list.iter().find(|f| f.role == "junk") {
                db::move_messages(conn, &[msg_id], junk.id)?;
                out.junk = true;
            }
        }
    }

    // 2) 自动转发：开关 + 目标地址都填了才做，被判进垃圾箱的不转
    if !out.junk && acc_setting(conn, account.id, "auto_forward_on") == "1" {
        let targets = split_list(Some(acc_setting(conn, account.id, "auto_forward_to")));
        if !targets.is_empty() {
            let header = format!(
                "---------- 自动转发 ----------\n发件人：{} <{}>\n收件箱：{}\n\n{}",
                parsed.from_name,
                parsed.from_addr,
                account.email,
                parsed.body_text
            );
            let mail = OutgoingMail {
                to: targets,
                cc: Vec::new(),
                subject: format!("转发：{}", parsed.subject),
                body_text: header,
                body_html: String::new(),
                attachments: Vec::new(),
            };
            if smtp::send(account, &mail).is_ok() {
                out.forwarded = true;
            }
        }
    }

    // 3) 自动回复：同一个发件人 24 小时内只回一次，避免两个客户端互相回
    if !out.junk && acc_setting(conn, account.id, "autoreply_on") == "1" {
        let body = acc_setting(conn, account.id, "autoreply_body");
        if !body.trim().is_empty() {
            let log_key = format!("autoreply_log.{}", account.id);
            let now = chrono::Utc::now().timestamp();
            let old = db::get_setting(conn, &log_key)?.unwrap_or_default();
            let fresh: Vec<String> = old
                .split('|')
                .filter(|s| !s.is_empty())
                .filter(|s| {
                    s.rsplit(':')
                        .next()
                        .and_then(|t| t.parse::<i64>().ok())
                        .map(|t| now - t < 86_400)
                        .unwrap_or(false)
                })
                .map(|s| s.to_string())
                .collect();
            let already = fresh
                .iter()
                .any(|s| s.rsplit_once(':').map(|(a, _)| a == addr).unwrap_or(false));
            if !already {
                let subject = {
                    let s = acc_setting(conn, account.id, "autoreply_subject");
                    if s.trim().is_empty() {
                        format!("自动回复：{}", parsed.subject)
                    } else {
                        s
                    }
                };
                let mail = OutgoingMail {
                    to: vec![parsed.from_addr.clone()],
                    cc: Vec::new(),
                    subject,
                    body_text: body,
                    body_html: String::new(),
                    attachments: Vec::new(),
                };
                if smtp::send(account, &mail).is_ok() {
                    out.replied = true;
                    let mut next = fresh;
                    next.push(format!("{addr}:{now}"));
                    let tail: Vec<&String> = next.iter().rev().take(50).collect::<Vec<_>>();
                    let joined = tail.into_iter().rev().map(|s| s.as_str()).collect::<Vec<_>>().join("|");
                    db::set_setting(conn, &log_key, &joined)?;
                }
            }
        }
    }
    Ok(out)
}
