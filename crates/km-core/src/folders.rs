//! 文件夹角色与中文显示名。
//!
//! 规则来自 Python 版 `netmail.detect_role / folder_display`：先看服务器给的
//! special-use 属性，再看名字里的关键词，最后才当成自建文件夹。

use base64::engine::general_purpose::STANDARD as B64;
use base64::Engine;

/// IMAP 修改版 UTF-7 解码（`&XfJSIJZkkK5O9g-` → `Sent Mail`）。
///
/// Gmail 的 `[Gmail]/&V4NXPpCuTvY-` 这种名字直接显示就是一串乱码，必须先解。
/// 只用于显示和角色识别，跟服务器对话时仍然用原始名字。
pub fn utf7_decode(value: &str) -> String {
    if !value.contains('&') {
        return value.to_string();
    }
    let chars: Vec<char> = value.chars().collect();
    let mut out = String::new();
    let mut i = 0;
    while i < chars.len() {
        if chars[i] != '&' {
            out.push(chars[i]);
            i += 1;
            continue;
        }
        let mut j = i + 1;
        while j < chars.len() && chars[j] != '-' {
            j += 1;
        }
        if j >= chars.len() {
            // 结尾孤零零一个 &：原样留着
            out.extend(&chars[i..]);
            break;
        }
        let chunk: String = chars[i + 1..j].iter().collect();
        if chunk.is_empty() {
            out.push('&');
        } else {
            let mut b64 = chunk.replace(',', "/");
            let pad = (4 - b64.len() % 4) % 4;
            b64.push_str(&"=".repeat(pad));
            match B64.decode(b64.as_bytes()) {
                Ok(raw) => out.push_str(&utf16be_to_string(&raw)),
                Err(_) => {
                    out.push('&');
                    out.push_str(&chunk);
                    out.push('-');
                }
            }
        }
        i = j + 1;
    }
    out
}

/// IMAP 修改版 UTF-7 编码：非 ASCII 段写成 `&<base64(UTF-16BE), 去掉补零的 =>-`。
///
/// Gmail 的标签名在服务器上就是这么存的（「订阅」＝`&i6KWBQ-`），
/// 发中文标签必须先转成这种纯 ASCII 形式，否则服务器一律 BAD「Could not parse command」。
pub fn utf7_encode(value: &str) -> String {
    let mut out = String::new();
    let mut buf: Vec<u16> = Vec::new();
    for ch in value.chars() {
        if ch == '&' {
            push_b64(&mut out, &mut buf);
            out.push_str("&-");
        } else if ('\u{20}'..='\u{7e}').contains(&ch) {
            push_b64(&mut out, &mut buf);
            out.push(ch);
        } else {
            let mut tmp = [0u16; 2];
            buf.extend_from_slice(ch.encode_utf16(&mut tmp));
        }
    }
    push_b64(&mut out, &mut buf);
    out
}

fn push_b64(out: &mut String, buf: &mut Vec<u16>) {
    if buf.is_empty() {
        return;
    }
    let raw: Vec<u8> = buf.iter().flat_map(|u| u.to_be_bytes()).collect();
    let b64 = B64.encode(&raw).trim_end_matches('=').replace('/', ",");
    out.push('&');
    out.push_str(&b64);
    out.push('-');
    buf.clear();
}

fn utf16be_to_string(raw: &[u8]) -> String {
    let units: Vec<u16> = raw
        .chunks(2)
        .map(|c| if c.len() == 2 { u16::from_be_bytes([c[0], c[1]]) } else { c[0] as u16 })
        .collect();
    String::from_utf16_lossy(&units)
}

/// 服务器给出的属性（转成字符串再判断，免得跟着 async-imap 的枚举变体名到处改）
pub fn role_for(name: &str, attrs_debug: &str) -> String {
    let decoded = utf7_decode(name);
    let n = decoded.to_ascii_lowercase();
    let a = attrs_debug.to_ascii_lowercase();

    // 1) special-use 属性最可信
    if a.contains("sent") {
        return "sent".into();
    }
    if a.contains("drafts") {
        return "drafts".into();
    }
    if a.contains("trash") {
        return "trash".into();
    }
    if a.contains("junk") {
        return "junk".into();
    }
    if a.contains("archive") {
        return "archive".into();
    }
    if a.contains("flagged") {
        return "starred".into();
    }
    if a.contains("all") {
        return "all".into();
    }

    // 2) 名字里的关键词（中文 / 英文都认）
    let hit = |keys: &[&str]| keys.iter().any(|k| n.contains(k));
    if n == "inbox" || hit(&["收件箱", "inbox"]) {
        "inbox".into()
    } else if hit(&["已发送", "sent"]) {
        "sent".into()
    } else if hit(&["草稿", "draft"]) {
        "drafts".into()
    } else if hit(&["已删除", "删除邮件", "trash", "deleted"]) {
        "trash".into()
    } else if hit(&["垃圾", "junk", "spam"]) {
        "junk".into()
    } else if hit(&["已加星标", "星标", "starred"]) {
        "starred".into()
    } else if hit(&["归档", "archive"]) {
        "archive".into()
    } else if hit(&["所有邮件", "全部邮件", "all mail"]) {
        "all".into()
    } else {
        "custom".into()
    }
}

/// 侧栏上显示的中文名；自建文件夹就用服务器名字的最后一段
pub fn display_for(name: &str, role: &str) -> String {
    match role {
        "inbox" => "收件箱".into(),
        "sent" => "已发送".into(),
        "drafts" => "草稿箱".into(),
        "trash" => "已删除".into(),
        "junk" => "垃圾邮件".into(),
        "starred" => "已加星标".into(),
        "archive" => "归档".into(),
        "all" => "所有邮件".into(),
        _ => {
            // 先解 IMAP 的 UTF-7，再取最后一段（`INBOX/&XfJT0ZAB-` 这种也能读）
            let decoded = utf7_decode(name);
            let last = decoded.rsplit('/').next().unwrap_or(&decoded);
            last.rsplit('.').next().unwrap_or(last).to_string()
        }
    }
}

/// Gmail 的 `[Gmail]` 这种纯容器（自己没邮件、只装子文件夹）不显示
pub fn is_container(name: &str, attrs_debug: &str) -> bool {
    let a = attrs_debug.to_ascii_lowercase();
    (a.contains("noselect") || a.contains("haschildren")) && !name.is_empty()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn 角色靠属性和名字都能认() {
        assert_eq!(role_for("[Gmail]/Sent Mail", "NoSelect"), "sent");
        assert_eq!(role_for("已删除邮件", ""), "trash");
        assert_eq!(role_for("INBOX", ""), "inbox");
        assert_eq!(role_for("我的项目", ""), "custom");
    }

    #[test]
    fn 自建文件夹显示名取最后一段() {
        assert_eq!(display_for("INBOX/项目/割接", "custom"), "割接");
        assert_eq!(display_for("INBOX", "inbox"), "收件箱");
    }

    #[test]
    fn utf7_名字能解开() {
        // 这四个就是本机 Gmail 账号服务器上真回来的名字
        assert_eq!(utf7_decode("&XfJSIJZkkK5O9g-"), "已删除邮件");
        assert_eq!(utf7_decode("&V4NXPpCuTvY-"), "垃圾邮件");
        assert_eq!(utf7_decode("&XfJT0ZCuTvY-"), "已发邮件");
        assert_eq!(utf7_decode("&g0l6Pw-"), "草稿");
        // 不带 & 的原样返回，"&-" 是字面量 &
        assert_eq!(utf7_decode("plain/name"), "plain/name");
        assert_eq!(utf7_decode("a&-b"), "a&b");
        assert_eq!(display_for("[Gmail]/&XfJT0ZCuTvY-", "custom"), "已发邮件");
    }
}
