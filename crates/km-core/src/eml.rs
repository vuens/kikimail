//! 导出一封邮件成 `.eml`：没有原始报文也能拼出一个能双击打开的合规 MIME。
//!
//! 头里放 From / To / Cc / Subject / Date / Message-ID，正文按有没有 HTML 分
//! `text/plain` 与 `multipart/alternative`；有附件就再套一层 `multipart/mixed`。

use base64::Engine;
use rusqlite::Connection;
use std::path::Path;

use crate::db;
use crate::error::{Error, Result};

fn b64(raw: &[u8]) -> String {
    base64::engine::general_purpose::STANDARD.encode(raw)
}

/// 头里的非 ASCII 一律 RFC2047 编码，否则不少客户端会把中文主题当垃圾显示
fn header_text(s: &str) -> String {
    if s.is_ascii() {
        return s.to_string();
    }
    format!("=?UTF-8?B?{}?=", b64(s.as_bytes()))
}

fn addr_list(raw: &str) -> String {
    // 已经是 a@b.com 形式就原样；带名字的中文需要编码
    let mut out = Vec::new();
    for part in raw.split(',') {
        let p = part.trim();
        if p.is_empty() {
            continue;
        }
        out.push(header_text(p));
    }
    out.join(", ")
}

fn crlf_fold(body: &str) -> String {
    // 正文统一走 base64，避免行首「.」被当成结束符、也避免长行超 998
    b64(body.as_bytes())
        .as_bytes()
        .chunks(76)
        .map(|c| String::from_utf8_lossy(c).to_string())
        .collect::<Vec<_>>()
        .join("\r\n")
}

/// 拼一整封原始报文（bytes）
pub fn build(conn: &Connection, msg_id: i64) -> Result<Vec<u8>> {
    let row = conn
        .query_row(
            "SELECT COALESCE(subject,''), COALESCE(from_name,''), COALESCE(from_addr,''),
                    COALESCE(to_addrs,''), COALESCE(cc_addrs,''), COALESCE(message_id,''),
                    COALESCE(date_ts,0), COALESCE(body_text,''), COALESCE(body_html,'')
               FROM messages WHERE id=?1",
            rusqlite::params![msg_id],
            |r| {
                Ok((
                    r.get::<_, String>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, String>(2)?,
                    r.get::<_, String>(3)?,
                    r.get::<_, String>(4)?,
                    r.get::<_, String>(5)?,
                    r.get::<_, i64>(6)?,
                    r.get::<_, String>(7)?,
                    r.get::<_, String>(8)?,
                ))
            },
        )
        .map_err(|_| Error::Config("这封邮件不在本地库里".into()))?;
    let (subject, from_name, from_addr, to_addrs, cc_addrs, mid, ts, body_text, body_html) = row;

    let date = chrono::DateTime::from_timestamp(ts, 0)
        .unwrap_or_else(|| chrono::DateTime::from_timestamp(0, 0).unwrap())
        .with_timezone(&chrono::Local)
        .format("%a, %d %b %Y %H:%M:%S %z")
        .to_string();

    let from = if from_name.trim().is_empty() {
        header_text(&from_addr)
    } else {
        format!("{} <{}>", header_text(&from_name), from_addr)
    };

    let atts = db::attachments(conn, msg_id).unwrap_or_default();
    let mut head = String::new();
    head.push_str(&format!("From: {from}\r\n"));
    if !to_addrs.trim().is_empty() {
        head.push_str(&format!("To: {}\r\n", addr_list(&to_addrs)));
    }
    if !cc_addrs.trim().is_empty() {
        head.push_str(&format!("Cc: {}\r\n", addr_list(&cc_addrs)));
    }
    head.push_str(&format!("Subject: {}\r\n", header_text(&subject)));
    head.push_str(&format!("Date: {date}\r\n"));
    if !mid.trim().is_empty() {
        let id = if mid.starts_with('<') { mid.clone() } else { format!("<{mid}>") };
        head.push_str(&format!("Message-ID: {id}\r\n"));
    }
    head.push_str("MIME-Version: 1.0\r\n");

    let boundary_alt = format!("=_alt_{}", msg_id);
    let boundary_mix = format!("=_mix_{}", msg_id);

    // 正文：有 HTML 就 text + html 两段，没有就纯文本
    let mut body = String::new();
    let has_att = !atts.is_empty();
    if has_att {
        head.push_str(&format!(
            "Content-Type: multipart/mixed; boundary=\"{boundary_mix}\"\r\n\r\n\
             This is a multi-part message in MIME format.\r\n"
        ));
        body.push_str(&format!("--{boundary_mix}\r\n"));
    }
    if body_html.trim().is_empty() {
        head.push_str("Content-Type: text/plain; charset=UTF-8\r\nContent-Transfer-Encoding: base64\r\n\r\n");
        body.push_str(&crlf_fold(&body_text));
    } else {
        head.push_str(&format!(
            "Content-Type: multipart/alternative; boundary=\"{boundary_alt}\"\r\n\r\n"
        ));
        body.push_str(&format!(
            "--{boundary_alt}\r\nContent-Type: text/plain; charset=UTF-8\r\n\
             Content-Transfer-Encoding: base64\r\n\r\n{}\r\n",
            crlf_fold(&body_text)
        ));
        body.push_str(&format!(
            "--{boundary_alt}\r\nContent-Type: text/html; charset=UTF-8\r\n\
             Content-Transfer-Encoding: base64\r\n\r\n{}\r\n",
            crlf_fold(&body_html)
        ));
        body.push_str(&format!("--{boundary_alt}--\r\n"));
    }
    if has_att {
        for a in atts {
            let name = header_text(&a.name);
            let ctype = if a.ctype.trim().is_empty() {
                "application/octet-stream".to_string()
            } else {
                a.ctype.clone()
            };
            let bytes = std::fs::read(&a.path).unwrap_or_default();
            body.push_str(&format!(
                "--{boundary_mix}\r\nContent-Type: {ctype}; name=\"{name}\"\r\n\
                 Content-Disposition: attachment; filename=\"{name}\"\r\n\
                 Content-Transfer-Encoding: base64\r\n\r\n{}\r\n",
                crlf_fold_bytes(&bytes)
            ));
        }
        body.push_str(&format!("--{boundary_mix}--\r\n"));
    }

    Ok(format!("{head}\r\n{body}").into_bytes())
}

fn crlf_fold_bytes(raw: &[u8]) -> String {
    b64(raw)
        .as_bytes()
        .chunks(76)
        .map(|c| String::from_utf8_lossy(c).to_string())
        .collect::<Vec<_>>()
        .join("\r\n")
}

/// 写到磁盘；返回实际写入的字节数
pub fn export(conn: &Connection, msg_id: i64, dest: &Path) -> Result<usize> {
    let raw = build(conn, msg_id)?;
    std::fs::write(dest, &raw).map_err(|e| Error::Other(format!("写文件失败：{e}")))?;
    Ok(raw.len())
}

/// 导出时给个默认文件名：主题里不能用的字符换成下划线
pub fn suggest_name(conn: &Connection, msg_id: i64) -> String {
    let subject: String = conn
        .query_row(
            "SELECT COALESCE(subject,'') FROM messages WHERE id=?1",
            rusqlite::params![msg_id],
            |r| r.get(0),
        )
        .unwrap_or_default();
    let cleaned: String = subject
        .chars()
        .map(|c| match c {
            '\\' | '/' | ':' | '*' | '?' | '"' | '<' | '>' | '|' => '_',
            c if c.is_control() => '_',
            c => c,
        })
        .collect();
    let t = cleaned.trim().trim_matches('.').chars().take(60).collect::<String>();
    format!("{}.eml", if t.is_empty() { "mail".to_string() } else { t })
}
