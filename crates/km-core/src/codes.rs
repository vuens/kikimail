//! 验证码提取：收到「您的验证码是 123456」这类邮件时，右下角弹一条带复制按钮的提示。
//!
//! 判定不靠玄学：先看主题/正文里有没有验证码类关键词，再从它附近抓 4-8 位数字。
//! 宁可漏抓也不要抓错——把订单号当验证码弹出来更烦人。

use rusqlite::{params, Connection};
use serde::Serialize;

const KEYWORDS: [&str; 12] = [
    "验证码",
    "校验码",
    "动态码",
    "确认码",
    "登录码",
    "verification code",
    "security code",
    "verify code",
    "one-time code",
    "passcode",
    "otp",
    "code is",
];

/// 从一段文字里找验证码；返回 (码, 命中关键词)
pub fn extract(text: &str) -> Option<(String, String)> {
    let lower = text.to_lowercase();
    for kw in KEYWORDS {
        let Some(pos) = lower.find(kw) else { continue };
        // 关键词后面 80 个字符内找数字（中英文都常见「验证码：123456」「code is 1234」）
        let tail: String = text.chars().skip(lower[..pos].chars().count()).take(120).collect();
        if let Some(code) = pick_number(&tail) {
            return Some((code, kw.to_string()));
        }
        // 关键词放在数字后面也常见：「123456 是您的验证码」
        let head_start = lower[..pos].chars().count().saturating_sub(40);
        let head: String = text.chars().skip(head_start).take(40).collect();
        if let Some(code) = pick_number(&head) {
            return Some((code, kw.to_string()));
        }
    }
    None
}

/// 在一小段文字里挑出最像验证码的那串数字：4-8 位、不是年份、不是一长串数字里的片段
fn pick_number(s: &str) -> Option<String> {
    let chars: Vec<char> = s.chars().collect();
    let mut i = 0;
    while i < chars.len() {
        if !chars[i].is_ascii_digit() {
            i += 1;
            continue;
        }
        let start = i;
        while i < chars.len() && chars[i].is_ascii_digit() {
            i += 1;
        }
        let run: String = chars[start..i].iter().collect();
        // 前后紧挨着字母的不算（比如 12abc、v1），前后紧挨着更多数字的也不算（已经算进 run 里了）
        let prev = if start > 0 { chars[start - 1] } else { ' ' };
        let next = if i < chars.len() { chars[i] } else { ' ' };
        if prev.is_ascii_alphanumeric() && !prev.is_ascii_digit() || next.is_ascii_alphanumeric() && !next.is_ascii_digit() {
            continue;
        }
        if (4..=8).contains(&run.len()) {
            // 排除 19xx/20xx 这种年份
            let is_year = run.len() == 4 && (run.starts_with("19") || run.starts_with("20"));
            if !is_year {
                return Some(run);
            }
        }
    }
    None
}

#[derive(Debug, Clone, Serialize)]
pub struct CodeHit {
    pub message_id: i64,
    pub subject: String,
    pub from_name: String,
    pub code: String,
    pub matched: String,
    pub date_ts: i64,
}

/// 最近半小时内收到的、带验证码的邮件（收完信直接拿去弹窗）。
/// 不要求「未读」——启动时第一封会自动打开并标已读，若按未读筛，验证码就永远弹不出来。
pub fn recent(conn: &Connection, within_secs: i64, limit: i64) -> Vec<CodeHit> {
    let since = chrono::Utc::now().timestamp() - within_secs;
    let mut out = Vec::new();
    let Ok(mut stmt) = conn.prepare(
        "SELECT id, COALESCE(subject,''), COALESCE(from_name,''), COALESCE(from_addr,''),
                COALESCE(snippet,''), COALESCE(body_text,''), COALESCE(body_html,''),
                COALESCE(date_ts,0)
           FROM messages
          WHERE date_ts >= ?1
          ORDER BY date_ts DESC LIMIT ?2",
    ) else {
        return out;
    };
    let rows = stmt.query_map(params![since, limit], |r| {
        Ok((
            r.get::<_, i64>(0)?,
            r.get::<_, String>(1)?,
            r.get::<_, String>(2)?,
            r.get::<_, String>(3)?,
            r.get::<_, String>(4)?,
            r.get::<_, String>(5)?,
            r.get::<_, String>(6)?,
            r.get::<_, i64>(7)?,
        ))
    });
    let Ok(rows) = rows else { return out };
    for row in rows.flatten() {
        let (id, subject, from_name, from_addr, snippet, body_text, body_html, date_ts) = row;
        // 主题最可信，其次纯文本正文，最后才剥 HTML（避免在样式/图片链接里抓数字）
        let mut hit = extract(&subject);
        if hit.is_none() {
            hit = extract(&snippet);
        }
        if hit.is_none() {
            hit = extract(&body_text);
        }
        if hit.is_none() {
            hit = extract(&crate::translate::html_to_text(&body_html));
        }
        if let Some((code, matched)) = hit {
            out.push(CodeHit {
                message_id: id,
                subject,
                from_name: if from_name.is_empty() { from_addr } else { from_name },
                code,
                matched,
                date_ts,
            });
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn 中文验证码能抓出来() {
        let hit = extract("尊敬的用户，您的验证码是 823941，5 分钟内有效。").unwrap();
        assert_eq!(hit.0, "823941");
    }

    #[test]
    fn 英文验证码能抓出来() {
        let hit = extract("Your verification code is 5521. Do not share it.").unwrap();
        assert_eq!(hit.0, "5521");
    }

    #[test]
    fn 数字在前也能抓() {
        let hit = extract("668812 是您的登录验证码，请勿泄露。").unwrap();
        assert_eq!(hit.0, "668812");
    }

    #[test]
    fn 没有关键词就不弹() {
        assert!(extract("本月账单共 128.40 元，订单号 20261228001。").is_none());
    }

    #[test]
    fn 年份不当验证码() {
        assert!(extract("2026 年 12 月账单已出，验证码样式的内容不在这里输出。").is_none());
    }
}
