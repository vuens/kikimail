//! MIME 解析：一封原始邮件 → 标题/发件人/收件人/时间/纯文本/HTML/附件清单。
//!
//! 用 `mail-parser`（纯 Rust，无 C 依赖），它比 Python 版手写的解析更稳，
//! 特别是营销邮件那种 multipart/alternative + quoted-printable 混着来的。

use mail_parser::{MessageParser, MimeHeaders};

use crate::error::{Error, Result};
use crate::model::{ParsedAttachment, ParsedMail};

/// 摘要长度：列表第二行那一段，太长会把行撑开
const SNIPPET_CHARS: usize = 180;

pub fn parse(raw: &[u8]) -> Result<ParsedMail> {
    let msg = MessageParser::default()
        .parse(raw)
        .ok_or_else(|| Error::Mime("这封邮件解析不出来（可能是残缺的 MIME）".into()))?;

    let subject = msg.subject().unwrap_or("").to_string();
    let (from_name, from_addr) = match msg.from().and_then(|f| f.first()) {
        Some(a) => (
            a.name().unwrap_or("").to_string(),
            a.address().unwrap_or("").to_string(),
        ),
        None => (String::new(), String::new()),
    };

    let to_addrs = msg
        .to()
        .map(|t| {
            t.iter()
                .filter_map(|a| a.address().map(|s| s.to_string()))
                .collect::<Vec<_>>()
                .join(", ")
        })
        .unwrap_or_default();
    let cc_addrs = msg
        .cc()
        .map(|t| {
            t.iter()
                .filter_map(|a| a.address().map(|s| s.to_string()))
                .collect::<Vec<_>>()
                .join(", ")
        })
        .unwrap_or_default();

    let date_ts = msg.date().map(|d| d.to_timestamp()).unwrap_or(0);
    let message_id = msg.message_id().unwrap_or("").to_string();

    let body_text = msg.body_text(0).map(|s| s.to_string()).unwrap_or_default();
    let body_html = msg.body_html(0).map(|s| s.to_string()).unwrap_or_default();

    let mut names: Vec<String> = Vec::new();
    let mut attachments: Vec<ParsedAttachment> = Vec::new();
    for (i, part) in msg.attachments().enumerate() {
        let name = part
            .attachment_name()
            .map(|s| s.to_string())
            .unwrap_or_else(|| format!("附件-{}", i + 1));
        names.push(name.clone());
        let ctype = part
            .content_type()
            .map(|c| match c.subtype() {
                Some(sub) => format!("{}/{}", c.ctype(), sub),
                None => c.ctype().to_string(),
            })
            .unwrap_or_else(|| "application/octet-stream".into());
        attachments.push(ParsedAttachment {
            name,
            content_type: ctype,
            bytes: part.contents().to_vec(),
        });
    }

    let plain = if !body_text.trim().is_empty() {
        body_text.clone()
    } else {
        strip_html(&body_html)
    };

    Ok(ParsedMail {
        subject,
        from_name,
        from_addr,
        to_addrs,
        cc_addrs,
        message_id,
        date_ts,
        snippet: make_snippet(&plain),
        body_text,
        body_html,
        attach_names: names.join("|"),
        attach_count: names.len(),
        attachments,
    })
}

/// 把 HTML 变成纯文本，只为了取摘要：去标签、压空白、解几个常见实体
fn strip_html(html: &str) -> String {
    let mut out = String::with_capacity(html.len() / 2);
    let mut in_tag = false;
    let mut last_space = false;
    for ch in html.chars() {
        match ch {
            '<' => in_tag = true,
            '>' => {
                in_tag = false;
                if !last_space {
                    out.push(' ');
                    last_space = true;
                }
            }
            _ if in_tag => {}
            '\n' | '\r' | '\t' | ' ' => {
                if !last_space {
                    out.push(' ');
                    last_space = true;
                }
            }
            _ => {
                out.push(ch);
                last_space = false;
            }
        }
    }
    out.replace("&nbsp;", " ")
        .replace("&amp;", "&")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", "\"")
        .trim()
        .to_string()
}

fn make_snippet(text: &str) -> String {
    let flat: String = text.split_whitespace().collect::<Vec<_>>().join(" ");
    if flat.chars().count() <= SNIPPET_CHARS {
        return flat;
    }
    let cut: String = flat.chars().take(SNIPPET_CHARS).collect();
    format!("{cut}…")
}

#[cfg(test)]
mod tests {
    use super::*;

    const RAW: &str = "From: =?UTF-8?B?546L5bel?= <wang.gong@example.com>\r\n\
To: demo@example.com\r\n\
Subject: =?UTF-8?B?T1ROIOeOr+e9keWJsuaOpeeql+WPo+ehruiupA==?=\r\n\
Date: Mon, 28 Dec 2026 20:44:00 +0800\r\n\
Message-ID: <abc@example.com>\r\n\
MIME-Version: 1.0\r\n\
Content-Type: multipart/mixed; boundary=\"B\"\r\n\
\r\n\
--B\r\n\
Content-Type: text/plain; charset=utf-8\r\n\
\r\n\
老用户，机房的割接窗口批下来了，周三凌晨 0 点到 4 点。\r\n\
--B\r\n\
Content-Type: application/pdf; name=\"jieduan.pdf\"\r\n\
Content-Transfer-Encoding: base64\r\n\
Content-Disposition: attachment; filename=\"jieduan.pdf\"\r\n\
\r\n\
JVBERi0xLjQK\r\n\
--B--\r\n";

    #[test]
    fn 能解出标题发件人正文与附件名() {
        let m = parse(RAW.as_bytes()).unwrap();
        assert_eq!(m.subject, "OTN 环网割接窗口确认");
        assert_eq!(m.from_name, "王工");
        assert_eq!(m.from_addr, "wang.gong@example.com");
        assert!(m.body_text.contains("割接窗口"));
        assert!(m.snippet.contains("割接"));
        assert_eq!(m.attach_names, "jieduan.pdf");
        assert_eq!(m.attach_count, 1);
        assert!(m.date_ts > 0);
    }

    #[test]
    fn 只有_html_时摘要来自_html() {
        let raw = "From: a@b.com\r\nSubject: hi\r\nContent-Type: text/html; charset=utf-8\r\n\r\n\
<p>Hello&nbsp;<b>world</b></p>";
        let m = parse(raw.as_bytes()).unwrap();
        assert_eq!(m.snippet, "Hello world");
    }
}
