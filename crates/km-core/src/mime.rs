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

    // 有些邮件（尤其伪造的发票/推广）把 Date 头写成几百年后，用户就收到过一封显示
    // 「2229 年」的。照它排会永远顶在列表最前，所以明显不合理的日期不用：
    // 未来一小时以上的、1979 年以前的，一律按"刚收到"算；真没写 Date 头的仍记 0（排最后）。
    let now_ts = chrono::Utc::now().timestamp();
    let date_ts = match msg.date() {
        None => 0,
        Some(d) => {
            let t = d.to_timestamp();
            if t > now_ts + 3600 || t < 315532800 {
                now_ts
            } else {
                t
            }
        }
    };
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

    // 网易那类营销邮件常把 HTML 源码塞进 text/plain，正文一取就是 CSS；
    // 这时要改用 HTML 提取（见 best_plain）
    let plain = best_plain(&body_text, &body_html);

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

/// 把 `<!-- … -->`、`<style …>…</style>`、`<script …>…</script>`、`<head>…</head>`
/// 这些「人看不见但带一堆代码」的块整段删掉。营销邮件常常只有 HTML 正文，
/// 不删的话摘要第一行就是 CSS（网易那类 edm 邮件尤为明显）。
pub(crate) fn drop_hidden_blocks(html: &str) -> String {
    let mut out = String::with_capacity(html.len());
    let mut i = 0usize;
    let len = html.len();
    while i < len {
        // 找最近的起始标记（大小写不敏感，标签名一定是 ASCII）
        let mut hit: Option<(usize, &str, &str)> = None;
        for (open, close) in [
            ("<!--", "-->"),
            ("<style", "</style>"),
            ("<script", "</script>"),
            ("<head", "</head>"),
        ] {
            if let Some(p) = find_ci(html, open, i) {
                if hit.map_or(true, |(q, _, _)| p < q) {
                    hit = Some((p, open, close));
                }
            }
        }
        match hit {
            Some((p, _, close)) => {
                out.push_str(&html[i..p]);
                // 收尾标记找不到就当这块一直到结尾（残缺 HTML 也能出个干净摘要）
                i = match find_ci(html, close, p) {
                    Some(q) => q + close.len(),
                    None => len,
                };
            }
            None => {
                out.push_str(&html[i..]);
                break;
            }
        }
    }
    out
}

/// 在 haystack 里从 from 开始找 needle（只对 ASCII 做大小写不敏感，够 HTML 标签用了）
fn find_ci(hay: &str, needle: &str, from: usize) -> Option<usize> {
    let hb = hay.as_bytes();
    let nb = needle.as_bytes();
    if nb.is_empty() || hb.len() < nb.len() {
        return None;
    }
    let mut i = from;
    while i + nb.len() <= hb.len() {
        if hb[i].eq_ignore_ascii_case(&nb[0])
            && hb[i..i + nb.len()]
                .iter()
                .zip(nb)
                .all(|(a, b)| a.eq_ignore_ascii_case(b))
        {
            return Some(i);
        }
        i += 1;
    }
    None
}

/// 这段文字像不像 CSS / HTML 源码（而不是给人读的正文）。
/// 用来决定「这段能不能当摘要」：是代码就换一路取正文。
pub(crate) fn looks_like_code(s: &str) -> bool {
    let s = s.trim();
    if s.is_empty() {
        return false;
    }
    let t = s.to_ascii_lowercase();
    if t.contains("!important")
        || t.contains("@media")
        || t.contains("<style")
        || t.contains("<html")
        || t.contains("display:")
        || t.contains("font-family")
        || t.contains("margin:")
    {
        return true;
    }
    // 大括号成对 + 有分号：典型的一串 CSS 规则
    s.contains('{') && s.contains('}') && s.contains(';')
}

/// 只给 HTML 的邮件取摘要用：先扔掉 style/script/head/注释，再去标签。
/// 老数据修复（db::repair_bad_snippets）也用这一份，保证跟新解析一个结果。
pub(crate) fn plain_of_html(html: &str) -> String {
    strip_html(&drop_hidden_blocks(html))
}

/// 「这是一封HTML格式邮件，请切换到HTML视图」这类占位句，本身没有信息量。
fn is_html_placeholder(s: &str) -> bool {
    let t = s.to_ascii_lowercase();
    s.contains("请切换到HTML视图") || t.contains("html格式邮件") || t.contains("html 格式")
}

/// 正文里混进 HTML 源码的样子：text/plain 里直接塞了 <div>/<br>/<b style=...>
/// 判得宽一点没关系——判成 HTML 只是换一路取正文，不会更差。
fn has_html_tags(s: &str) -> bool {
    let t = s.to_ascii_lowercase();
    if t.contains("<div") || t.contains("<br") || t.contains("<p>") || t.contains("<span")
        || t.contains("<table") || t.contains("<a href") || t.contains("<img")
        || t.contains("<!doctype")
    {
        return true;
    }
    // 泛化：< 后面紧跟 / 或字母，且 24 字节内收尾，基本就是一个标签
    let b = s.as_bytes();
    let mut i = 0usize;
    while i + 1 < b.len() {
        if b[i] == b'<' {
            let mut j = i + 1;
            if j < b.len() && b[j] == b'/' {
                j += 1;
            }
            if j < b.len() && b[j].is_ascii_alphabetic() {
                if let Some(e) = s[i..].find('>') {
                    if e <= 24 {
                        return true;
                    }
                }
            }
        }
        i += 1;
    }
    false
}

/// 摘要用正文的最终选择：纯文本 / HTML 两路里挑一条「人读得懂」的，再清一遍杂讯。
/// 解析新邮件和修复老数据都走这里。
pub(crate) fn best_plain(body_text: &str, body_html: &str) -> String {
    let bt = body_text.trim();
    let from_html = plain_of_html(body_html);
    let prefer_html = bt.is_empty()
        || looks_like_code(bt)
        || is_html_placeholder(bt)
        || has_html_tags(bt);
    let raw = if prefer_html {
        if !from_html.trim().is_empty() {
            from_html
        } else {
            strip_html(bt)
        }
    } else {
        body_text.to_string()
    };
    // 三道清洗：杂讯 → 残留 CSS 规则段 → 兜底去标签，最后再压一次空白
    let s1 = clean_plain(&raw);
    let s2 = strip_css_rules(&s1);
    let s3 = if s2.contains('<') && s2.contains('>') {
        strip_html(&s2)
    } else {
        s2
    };
    clean_plain(&s3)
}

/// 删掉粘在正文里的残留 CSS 规则，形如 `p { text-indent: 1cm }`、`td img { display:block; }`。
/// 只动「大括号里有冒号」的块，连它左边的选择器一起吃掉；中文正文不会命中。
fn strip_css_rules(s: &str) -> String {
    let bytes = s.as_bytes();
    let mut res = String::with_capacity(s.len());
    let mut pos = 0usize;
    let mut i = 0usize;
    while i < s.len() {
        if bytes[i] == b'{' {
            if let Some(e) = s[i..].find('}') {
                let inner = &s[i + 1..i + e];
                if inner.contains(':') && inner.len() < 400 {
                    let mut start = i;
                    for (idx, ch) in s[..i].char_indices().rev() {
                        if i - idx > 60 {
                            break;
                        }
                        if ch.is_ascii_alphanumeric()
                            || matches!(ch, '.' | '#' | ',' | '@' | '-' | '_' | ' ')
                        {
                            start = idx;
                        } else {
                            break;
                        }
                    }
                    if start >= pos {
                        res.push_str(&s[pos..start]);
                    }
                    pos = i + e + 1;
                    i = pos;
                    continue;
                }
            }
        }
        let ch = match s[i..].chars().next() {
            Some(c) => c,
            None => break,
        };
        i += ch.len_utf8();
    }
    res.push_str(&s[pos.min(s.len())..]);
    res
}

/// 清掉正文里的尖括号 URL、[cid:...] 内联图标记，压掉多余空白。
/// Google Voice 通知、Outlook 转发的营销邮件都靠这一步才能读出人话。
pub(crate) fn clean_plain(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    let mut i = 0usize;
    while i < s.len() {
        if s.as_bytes()[i] == b'<' {
            if let Some(end) = s[i..].find('>') {
                let inner = s[i + 1..i + end].trim().to_ascii_lowercase();
                if inner.contains("://") || inner.starts_with("mailto:") {
                    i += end + 1;
                    continue;
                }
            }
        }
        if s.as_bytes()[i] == b'[' {
            let low = s[i + 1..].to_ascii_lowercase();
            if low.starts_with("cid:") || low.starts_with("image:") {
                if let Some(end) = s[i..].find(']') {
                    i += end + 1;
                    continue;
                }
            }
        }
        let ch = match s[i..].chars().next() {
            Some(c) => c,
            None => break,
        };
        out.push(ch);
        i += ch.len_utf8();
    }
    let mut res = String::with_capacity(out.len());
    let mut prev_ws = false;
    for ch in out.chars() {
        if ch.is_whitespace() {
            if !prev_ws {
                res.push(' ');
                prev_ws = true;
            }
        } else {
            res.push(ch);
            prev_ws = false;
        }
    }
    res.trim().to_string()
}

/// 把 HTML 变成纯文本，只为了取摘要：去标签、压空白、解几个常见实体
pub(crate) fn strip_html(html: &str) -> String {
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

pub(crate) fn make_snippet(text: &str) -> String {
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
