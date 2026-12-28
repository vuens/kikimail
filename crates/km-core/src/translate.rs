//! 正文翻译：Google 公开端（gtx）优先，MyMemory 兜底。
//!
//! 写法和 Python 版 `kikimail/translate.py` 对齐：不依赖任何密钥，单次上限
//! Google 1800 字符 / MyMemory 450 字符，长正文按句切段逐段翻；译文按
//! （邮件 id, 目标语言）落库缓存，同一封第二次打开不再走网络。
//!
//! 代理：先看 `KIKIMAIL_PROXY` 设置，再看环境变量，最后读注册表里的
//! WinINET 系统代理——本机常挂 Clash，环境变量往往是空的、注册表里才有。

use std::time::Duration;

use rusqlite::{params, Connection};

use crate::error::{Error, Result};

const UA: &str = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) KikiMail-RS";

/// 支持的目标语言（界面上的「翻译成…」就是这几个）
pub const LANGS: [(&str, &str); 5] =
    [("zh-CN", "中文"), ("en", "英文"), ("ja", "日文"), ("ko", "韩文"), ("ru", "俄文")];

/// 系统代理。返回 `http://host:port` 形式，没有就 None。
pub fn system_proxy() -> Option<String> {
    if let Ok(v) = std::env::var("KIKIMAIL_PROXY") {
        let v = v.trim().to_string();
        if !v.is_empty() {
            return Some(if v.starts_with("http") { v } else { format!("http://{v}") });
        }
    }
    for key in ["HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY"] {
        if let Ok(v) = std::env::var(key) {
            let v = v.trim().to_string();
            if !v.is_empty() {
                return Some(if v.starts_with("http") { v } else { format!("http://{v}") });
            }
        }
    }
    registry_proxy()
}

#[cfg(windows)]
fn registry_proxy() -> Option<String> {
    let key = winreg::RegKey::predef(winreg::enums::HKEY_CURRENT_USER)
        .open_subkey(r"Software\Microsoft\Windows\CurrentVersion\Internet Settings")
        .ok()?;
    let enable: u32 = key.get_value("ProxyEnable").ok()?;
    if enable == 0 {
        return None;
    }
    let server: String = key.get_value("ProxyServer").ok()?;
    let server = server.split(';').next()?.to_string();
    let server = if let Some((_, v)) = server.split_once('=') { v.to_string() } else { server };
    if server.trim().is_empty() {
        return None;
    }
    Some(if server.starts_with("http") { server } else { format!("http://{server}") })
}

#[cfg(not(windows))]
fn registry_proxy() -> Option<String> {
    None
}

pub fn client() -> Result<reqwest::blocking::Client> {
    let mut b = reqwest::blocking::Client::builder()
        .user_agent(UA)
        .timeout(Duration::from_secs(12))
        .connect_timeout(Duration::from_secs(8));
    if let Some(p) = system_proxy() {
        let proxy = reqwest::Proxy::all(&p).map_err(|e| Error::Other(format!("代理地址不对：{e}")))?;
        b = b.proxy(proxy);
    }
    b.build().map_err(|e| Error::Other(format!("HTTP 客户端建不起来：{e}")))
}

/// 粗略判断是不是中文：中文字符占比超过 12% 就当它是中文
pub fn looks_chinese(text: &str) -> bool {
    let mut letters = 0usize;
    let mut cjk = 0usize;
    for ch in text.chars().take(2000) {
        if ch.is_alphabetic() {
            letters += 1;
        }
        if ('\u{4e00}'..='\u{9fff}').contains(&ch) {
            cjk += 1;
        }
    }
    letters > 0 && cjk as f32 / letters as f32 > 0.12
}

/// 没指定就中英互译：中文正文译成英文，其他译成中文
pub fn pick_target(text: &str, preferred: &str) -> String {
    if LANGS.iter().any(|(k, _)| *k == preferred) {
        return preferred.to_string();
    }
    if looks_chinese(text) {
        "en".into()
    } else {
        "zh-CN".into()
    }
}

fn ggl_lang(target: &str) -> &str {
    match target {
        "en" => "en",
        "ja" => "ja",
        "ko" => "ko",
        "ru" => "ru",
        _ => "zh-CN",
    }
}

fn mm_lang(target: &str) -> &str {
    match target {
        "en" => "en-GB",
        "ja" => "ja-JP",
        "ko" => "ko-KR",
        "ru" => "ru-RU",
        _ => "zh-CN",
    }
}

/// 按句切开再拼到 limit 以内，尽量不把一句话切两半
pub fn split_chunks(text: &str, limit: usize) -> Vec<String> {
    let text = text.replace("\r\n", "\n");
    let text = text.trim();
    if text.is_empty() {
        return Vec::new();
    }
    if text.chars().count() <= limit {
        return vec![text.to_string()];
    }

    let mut pieces: Vec<String> = Vec::new();
    let mut buf = String::new();
    for ch in text.chars() {
        buf.push(ch);
        if "。！？；!?;.\n".contains(ch) {
            pieces.push(std::mem::take(&mut buf));
        }
    }
    if !buf.is_empty() {
        pieces.push(buf);
    }

    let mut chunks: Vec<String> = Vec::new();
    let mut acc = String::new();
    for mut piece in pieces {
        // 单句就超长，硬切
        while piece.chars().count() > limit {
            let head: String = piece.chars().take(limit).collect();
            let rest: String = piece.chars().skip(limit).collect();
            if !acc.is_empty() {
                chunks.push(std::mem::take(&mut acc));
            }
            chunks.push(head);
            piece = rest;
        }
        if acc.chars().count() + piece.chars().count() <= limit {
            acc.push_str(&piece);
        } else {
            if !acc.is_empty() {
                chunks.push(std::mem::take(&mut acc));
            }
            acc = piece;
        }
    }
    if !acc.is_empty() {
        chunks.push(acc);
    }
    chunks.into_iter().filter(|c| !c.trim().is_empty()).collect()
}

fn google(cli: &reqwest::blocking::Client, chunk: &str, target: &str) -> Result<String> {
    let resp = cli
        .get("https://translate.googleapis.com/translate_a/single")
        .query(&[
            ("client", "gtx"),
            ("sl", "auto"),
            ("tl", ggl_lang(target)),
            ("dt", "t"),
            ("q", chunk),
        ])
        .send()
        .map_err(|e| Error::Other(format!("连不上 Google：{e}")))?;
    let data: serde_json::Value = resp
        .json()
        .map_err(|e| Error::Other(format!("Google 返回的不是 JSON：{e}")))?;
    let mut out = String::new();
    if let Some(segs) = data.get(0).and_then(|v| v.as_array()) {
        for seg in segs {
            if let Some(t) = seg.get(0).and_then(|v| v.as_str()) {
                out.push_str(t);
            }
        }
    }
    let out = out.trim().to_string();
    if out.is_empty() {
        return Err(Error::Other("Google 没有返回译文".into()));
    }
    Ok(out)
}

fn mymemory(cli: &reqwest::blocking::Client, chunk: &str, target: &str) -> Result<String> {
    let resp = cli
        .get("https://api.mymemory.translated.net/get")
        .query(&[("q", chunk), ("langpair", &format!("autodetect|{}", mm_lang(target)))])
        .send()
        .map_err(|e| Error::Other(format!("连不上 MyMemory：{e}")))?;
    let data: serde_json::Value = resp
        .json()
        .map_err(|e| Error::Other(format!("MyMemory 返回的不是 JSON：{e}")))?;
    let status = data.get("responseStatus").and_then(|v| v.as_i64()).unwrap_or(0);
    if status != 200 {
        let detail = data
            .get("responseDetails")
            .and_then(|v| v.as_str())
            .unwrap_or("MyMemory 拒绝了请求");
        return Err(Error::Other(detail.to_string()));
    }
    let out = data
        .get("responseData")
        .and_then(|v| v.get("translatedText"))
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .trim()
        .to_string();
    if out.is_empty() || out.to_uppercase().contains("MYMEMORY WARNING") {
        return Err(Error::Other("MyMemory 配额用尽".into()));
    }
    Ok(out)
}

/// 把整段文字译成 target；Google 先上，哪一段它不行就那一段走 MyMemory
pub fn translate_text(text: &str, target: &str) -> Result<String> {
    let text = text.trim();
    if text.is_empty() {
        return Ok(String::new());
    }
    if target.starts_with("zh") && looks_chinese(text) {
        return Ok(text.to_string());
    }
    let cli = client()?;
    let mut out = String::new();
    let mut last = String::new();
    for chunk in split_chunks(text, 1700) {
        let mut done = String::new();
        match google(&cli, &chunk, target) {
            Ok(t) => done = t,
            Err(e) => {
                last = e.to_string();
                // Google 挂了（被墙/限流）就换 MyMemory，它单次只要 450 字符
                for small in split_chunks(&chunk, 440) {
                    match mymemory(&cli, &small, target) {
                        Ok(t) => done.push_str(&t),
                        Err(e2) => {
                            last = e2.to_string();
                            break;
                        }
                    }
                }
            }
        }
        if done.is_empty() {
            return Err(Error::Other(if last.is_empty() {
                "翻译服务都没有给结果".into()
            } else {
                last
            }));
        }
        if !out.is_empty() && !out.ends_with('\n') {
            out.push(' ');
        }
        out.push_str(&done);
    }
    Ok(out)
}

/// 从 HTML 里扒纯文本（翻译用的是文本版，标签不参与）
pub fn html_to_text(html: &str) -> String {
    let mut out = String::with_capacity(html.len() / 2);
    let mut in_tag = false;
    let mut in_style = false;
    let mut tag = String::new();
    for ch in html.chars() {
        match ch {
            '<' => {
                in_tag = true;
                tag.clear();
            }
            '>' if in_tag => {
                in_tag = false;
                let t = tag.to_lowercase();
                if t.starts_with("style") || t.starts_with("script") {
                    in_style = true;
                } else if t.starts_with("/style") || t.starts_with("/script") {
                    in_style = false;
                } else if t.starts_with("br")
                    || t.starts_with("/p")
                    || t.starts_with("/div")
                    || t.starts_with("/tr")
                    || t.starts_with("/li")
                {
                    out.push('\n');
                }
            }
            _ if in_tag => tag.push(ch),
            _ if in_style => {}
            _ => out.push(ch),
        }
    }
    // 把连续空行收一收，翻译接口不爱吃一堆换行
    let mut lines: Vec<&str> = Vec::new();
    for line in out.lines() {
        let line = line.trim();
        if line.is_empty() {
            if lines.last().map(|l| l.is_empty()).unwrap_or(true) {
                continue;
            }
            lines.push("");
        } else {
            lines.push(line);
        }
    }
    lines.join("\n").trim().to_string()
}

/// 一封邮件翻译的结果
#[derive(Debug, Clone, serde::Serialize)]
pub struct Translation {
    pub text: String,
    pub target: String,
    pub cached: bool,
}

/// 译一封邮件：命中缓存直接返回，否则取正文、翻完落库
pub fn translate_mail(conn: &Connection, id: i64, preferred: &str) -> Result<Translation> {
    let (subject, body_text, body_html): (String, String, String) = conn
        .query_row(
            "SELECT COALESCE(subject,''), COALESCE(body_text,''), COALESCE(body_html,'')
               FROM messages WHERE id=?1",
            params![id],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
        )
        .map_err(|_| Error::Other(format!("找不到这封邮件（id={id}）")))?;

    let mut source = body_text.trim().to_string();
    if source.is_empty() {
        source = html_to_text(&body_html);
    }
    let target = pick_target(&format!("{subject}\n{source}"), preferred);

    if let Some(hit) = crate::db::translation_get(conn, id, &target)? {
        return Ok(Translation { text: hit, target, cached: true });
    }
    let text = translate_text(&source, &target)?;
    crate::db::translation_put(conn, id, &target, &text)?;
    Ok(Translation { text, target, cached: false })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn 中文占比能认出来() {
        assert!(looks_chinese("你好，这是一封测试邮件，内容都是中文。"));
        assert!(!looks_chinese("Hello, this is a test mail with plain English only."));
    }

    #[test]
    fn 默认目标语言是反着来的() {
        assert_eq!(pick_target("中文正文", ""), "en");
        assert_eq!(pick_target("english body", ""), "zh-CN");
        assert_eq!(pick_target("english body", "ja"), "ja");
    }

    #[test]
    fn 长文按句切块不超上限() {
        let text = "第一句话。第二句话！第三句？".repeat(200);
        let chunks = split_chunks(&text, 100);
        assert!(chunks.len() > 1);
        assert!(chunks.iter().all(|c| c.chars().count() <= 100));
        assert_eq!(chunks.concat(), text);
    }

    #[test]
    fn html_剥成纯文本只留段落换行() {
        let html = "<div><style>p{color:red}</style><p>第一段</p><p>第二段<br>换行</p></div>";
        let text = html_to_text(html);
        assert!(text.contains("第一段"));
        assert!(text.contains("第二段"));
        assert!(!text.contains("color:red"));
    }
}
