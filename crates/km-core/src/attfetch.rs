//! 「从正文里抓文件」：京东、美团、保险那类邮件正文里给的是下载链接
//! （`发票PDF文件下载` / `发票XML文件下载`），在客户端里点开会弹浏览器再另存，
//! 很别扭。这里直接把正文里的下载链接抓下来，落成本地文件并登记进这封邮件的附件，
//! 之后打开 / 另存 / 传云 / 拖出全都跟 IMAP 里的附件一个用法。
//!
//! 有些邮件给的不是文件地址，而是「点这里打开页面，页面里再点下载」（云票那类单页应用）：
//! 这种情况先在网页里再抽一层直链，抽不到就交给 [`crate::pagegrab`] 用无头浏览器点下载。

use rusqlite::Connection;

use crate::model::AttachmentRow;
use crate::{Error, Result};

/// 抓下来的结果：新加进附件的那些文件 + 一句给人看的说明
pub struct FetchOutcome {
    pub added: Vec<AttachmentRow>,
    /// 正文里的下载链接里有多少个其实是网页（得进页面里拿）
    pub skipped_html: usize,
    pub note: String,
}

/// 一次最多抓这么多个，避免一封营销邮件里几十个链接全去请求
const MAX_LINKS: usize = 8;
/// 单个文件上限，超过就不抓（发票类一般几 MB）
const MAX_BYTES: u64 = 40 * 1024 * 1024;

/// 后缀像文件的直接要；没后缀的就看链接里有没有 download/file 这类词，或锚文本写着"下载"
const FILE_EXTS: [&str; 19] = [
    ".pdf", ".xml", ".ofd", ".zip", ".rar", ".7z", ".doc", ".docx", ".xls", ".xlsx", ".csv", ".txt",
    ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".eml", ".apk",
];

fn unentity(s: &str) -> String {
    s.replace("&amp;", "&")
        .replace("&#38;", "&")
        .replace("&quot;", "\"")
        .replace("&#39;", "'")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
}

/// 从 HTML 里按 `<a ...>锚文本</a>` 把链接和锚文本一起摘出来
fn links_from_html(html: &str) -> Vec<(String, String)> {
    let mut out = Vec::new();
    let b = html.as_bytes();
    let mut i = 0usize;
    while i + 3 < b.len() {
        if b[i] == b'<' && (b[i + 1] | 0x20) == b'a' && (b[i + 2] == b' ' || b[i + 2] == b'\t' || b[i + 2] == b'\n') {
            let tag_end = match html[i..].find('>') {
                Some(e) => i + e,
                None => break,
            };
            // 只对这段 ASCII 标签做大小写归一（to_ascii_lowercase 不改字节长度，偏移可以直接用回原串）
            let tag = html[i..tag_end].to_ascii_lowercase();
            if let Some(hp) = tag.find("href") {
                let rest = &html[i + hp + 4..tag_end];
                let rest_trim = rest.trim_start_matches(|c: char| c == '=' || c == ' ' || c == '\t' || c == '\n');
                let quote = rest_trim.chars().next().unwrap_or(' ');
                let url_raw = if quote == '"' || quote == '\'' {
                    let r = &rest_trim[1..];
                    match r.find(quote) {
                        Some(e) => r[..e].to_string(),
                        None => String::new(),
                    }
                } else {
                    rest_trim.split_whitespace().next().unwrap_or("").to_string()
                };
                // 锚文本：到下一个 </a>
                let anchor = match html[tag_end..].to_ascii_lowercase().find("</a>") {
                    Some(e) => html[tag_end + 1..tag_end + e].to_string(),
                    None => String::new(),
                };
                if url_raw.starts_with("http") || url_raw.starts_with('/') {
                    out.push((unentity(&url_raw), unentity(anchor.trim())));
                }
            }
            i = tag_end + 1;
            continue;
        }
        i += 1;
    }
    out
}

/// 纯文本里裸奔的链接（有些邮件把下载地址直接写在文本里）
fn links_from_text(text: &str) -> Vec<(String, String)> {
    let mut out = Vec::new();
    for tok in text.split(|c: char| c.is_whitespace() || c == '<' || c == '>' || c == '"' || c == ')') {
        let t = tok.trim();
        if t.len() > 12 && (t.starts_with("http://") || t.starts_with("https://")) {
            out.push((unentity(t), String::new()));
        }
    }
    out
}

fn url_path(u: &str) -> String {
    let no_frag = u.split('#').next().unwrap_or("");
    let no_query = no_frag.split('?').next().unwrap_or("");
    no_query.to_ascii_lowercase()
}

/// 这个链接像不像「能直接下下来一个文件」
fn looks_like_file_link(url: &str, anchor: &str) -> bool {
    let path = url_path(url);
    if FILE_EXTS.iter().any(|e| path.ends_with(e)) {
        return true;
    }
    // 路径尾巴上带扩展名（有些在 query 里：?file=xx.pdf）
    let low = url.to_ascii_lowercase();
    if FILE_EXTS.iter().any(|e| low.contains(&format!("{e}&")) || low.ends_with(e)) {
        return true;
    }
    if low.contains("download") || low.contains("/attach") || low.contains("invoice") || low.contains("fapiao") {
        return true;
    }
    let a = anchor.to_ascii_lowercase();
    anchor.contains("下载") || a.contains("download")
}

/// Content-Type → 给个能双击打开的扩展名
/// 服务器只给 application/octet-stream 的时候（发票平台的 OFD 常见），按链接文字兜一个后缀
fn ext_from_anchor(a: &str) -> Option<&'static str> {
    let u = a.to_ascii_lowercase();
    if u.contains("ofd") {
        Some(".ofd")
    } else if u.contains("pdf") {
        Some(".pdf")
    } else if u.contains("xml") {
        Some(".xml")
    } else if u.contains("excel") || u.contains("xls") {
        Some(".xlsx")
    } else if u.contains("word") || u.contains("doc") {
        Some(".docx")
    } else {
        None
    }
}

fn ext_of_ctype(ct: &str) -> &'static str {
    if ct.contains("pdf") {
        ".pdf"
    } else if ct.contains("xml") {
        ".xml"
    } else if ct.contains("zip") {
        ".zip"
    } else if ct.contains("jpeg") {
        ".jpg"
    } else if ct.contains("png") {
        ".png"
    } else if ct.contains("gif") {
        ".gif"
    } else if ct.contains("spreadsheet") || ct.contains("excel") {
        ".xlsx"
    } else if ct.contains("word") {
        ".docx"
    } else if ct.contains("text/plain") {
        ".txt"
    } else if ct.contains("ofd") {
        ".ofd"
    } else {
        ".bin"
    }
}

fn contains_bytes(hay: &[u8], needle: &[u8]) -> bool {
    if needle.is_empty() || hay.len() < needle.len() {
        return false;
    }
    hay.windows(needle.len()).any(|w| w == needle)
}

/// 按文件内容的头几个字节认类型。发票平台经常把 Content-Type 给成
/// application/octet-stream、文件名又完全没有后缀，最后落成 49 字节的「x.bin」，
/// 那种打开一看全是乱码。有魔数就按魔数来。
fn sniff_ext(b: &[u8]) -> Option<&'static str> {
    if b.starts_with(b"%PDF") {
        return Some(".pdf");
    }
    if b.starts_with(b"PK\x03\x04") {
        // OFD / docx / xlsx / 普通 zip 都用这个头，翻一下里面装的是什么
        if contains_bytes(b, b"OFD.xml") {
            return Some(".ofd");
        }
        if contains_bytes(b, b"word/document.xml") {
            return Some(".docx");
        }
        if contains_bytes(b, b"xl/workbook.xml") {
            return Some(".xlsx");
        }
        if contains_bytes(b, b"ppt/presentation.xml") {
            return Some(".pptx");
        }
        return Some(".zip");
    }
    if b.starts_with(b"\x89PNG") {
        return Some(".png");
    }
    if b.starts_with(b"\xff\xd8") {
        return Some(".jpg");
    }
    if b.starts_with(b"GIF8") {
        return Some(".gif");
    }
    if b.starts_with(b"RIFF") && b.len() > 11 && &b[8..12] == b"WEBP" {
        return Some(".webp");
    }
    if b.starts_with(b"\xd0\xcf\x11\xe0") {
        // 老版 Office 的复合文档，doc / xls 分不出来，给个 .docx 反而打不开，留空
        return None;
    }
    if b.starts_with(b"<?xml") {
        return Some(".xml");
    }
    None
}

/// 服务器返的是接口回话而不是文件（链接过期、要登录、无权限）时的特征：
/// 一小段 JSON 或 HTML，存下来就是个打不开的 49 字节 .bin
fn looks_like_api_reply(ct: &str, bytes: &[u8]) -> bool {
    if ct.contains("json") || ct.contains("javascript") {
        return true;
    }
    if bytes.len() >= 2048 || ct.contains("xml") || ct.contains("pdf") {
        return false;
    }
    let head = String::from_utf8_lossy(&bytes[..bytes.len().min(80)]);
    let h = head.trim_start().to_ascii_lowercase();
    h.starts_with('{') || h.starts_with('[') || h.starts_with("<!doctype") || h.starts_with("<html")
}

/// 补出来这个后缀之后，Content-Type 也跟着改，否则双击打开还是按 octet-stream 走
fn ctype_for_ext(e: &str) -> &'static str {
    match e {
        ".pdf" => "application/pdf",
        ".ofd" => "application/ofd",
        ".zip" => "application/zip",
        ".docx" => "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".xlsx" => "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".pttx" => "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ".pptx" => "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ".png" => "image/png",
        ".jpg" => "image/jpeg",
        ".gif" => "image/gif",
        ".webp" => "image/webp",
        ".xml" => "text/xml",
        _ => "application/octet-stream",
    }
}
fn name_from_disposition(disp: &str) -> Option<String> {
    let low = disp.to_ascii_lowercase();
    if let Some(p) = low.find("filename*=") {
        let rest = &disp[p + 10..];
        let v = rest.split(';').next().unwrap_or("").trim().trim_matches('"');
        let v = match v.find("''") {
            Some(e) => &v[e + 2..],
            None => v,
        };
        let dec = percent_decode(v);
        if !dec.trim().is_empty() {
            return Some(dec);
        }
    }
    if let Some(p) = low.find("filename=") {
        let rest = &disp[p + 9..];
        let v = rest.split(';').next().unwrap_or("").trim().trim_matches('"');
        if !v.trim().is_empty() {
            return Some(unentity(v));
        }
    }
    None
}

fn percent_decode(s: &str) -> String {
    let b = s.as_bytes();
    let mut out: Vec<u8> = Vec::with_capacity(b.len());
    let mut i = 0usize;
    while i < b.len() {
        if b[i] == b'%' && i + 2 < b.len() {
            let hex = std::str::from_utf8(&b[i + 1..i + 3]).unwrap_or("");
            if let Ok(v) = u8::from_str_radix(hex, 16) {
                out.push(v);
                i += 3;
                continue;
            }
        }
        out.push(b[i]);
        i += 1;
    }
    String::from_utf8_lossy(&out).to_string()
}

fn sanitize(name: &str, idx: usize) -> String {
    let cleaned: String = name
        .chars()
        .map(|c| match c {
            '\\' | '/' | ':' | '*' | '?' | '"' | '<' | '>' | '|' => '_',
            c if c.is_control() => '_',
            c => c,
        })
        .collect();
    let trimmed = cleaned.trim().trim_matches('.').trim();
    if trimmed.is_empty() {
        format!("下载文件-{}", idx + 1)
    } else {
        trimmed.chars().take(80).collect()
    }
}

/// 相对地址（`/a.pdf`、`//cdn/a.pdf`）补成绝对地址。邮件正文里的相对地址没有可信的
/// 基准就返回 None 丢掉；网页里抽出来的用那个网页自己的网址当基准。
fn resolve_url(base: Option<&str>, href: &str) -> Option<String> {
    let h = href.trim();
    if h.is_empty() {
        return None;
    }
    if h.starts_with("http://") || h.starts_with("https://") {
        return Some(h.to_string());
    }
    let b = base?;
    let scheme_end = b.find("://")?;
    let scheme = &b[..scheme_end];
    if let Some(rest) = h.strip_prefix("//") {
        return Some(format!("{scheme}://{rest}"));
    }
    let after = &b[scheme_end + 3..];
    let host_end = after.find('/').unwrap_or(after.len());
    let host = &after[..host_end];
    if h.starts_with('/') {
        return Some(format!("{scheme}://{host}{h}"));
    }
    let dir_end = b.rfind('/').unwrap_or(b.len());
    Some(format!("{}{}", &b[..dir_end + 1], h))
}

pub(crate) fn client(proxy: Option<&str>) -> Result<reqwest::blocking::Client> {
    let mut b = reqwest::blocking::Client::builder()
        .timeout(std::time::Duration::from_secs(25))
        .redirect(reqwest::redirect::Policy::limited(6))
        .user_agent("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36");
    if let Some(px) = proxy.filter(|p| !p.trim().is_empty()) {
        let u = if px.contains("://") { px.to_string() } else { format!("http://{px}") };
        if let Ok(p) = reqwest::Proxy::all(&u) {
            b = b.proxy(p);
        }
    }
    b.build().map_err(|e| Error::Other(format!("网络客户端没建起来：{e}")))
}

/// 一个链接抓下来的结果
enum Take {
    /// 存成附件了
    Saved(AttachmentRow),
    /// 返回的是网页，里面有文件（或者是个单页应用，得靠浏览器点）
    Html(String),
    /// 这个文件名已经在这封邮件里了
    Dup,
    /// 连不上 / 不是文件
    Fail,
}

/// 落盘 + 入库；同名附件已经在这封邮件里就不重复塞（点第二次「获取」不会翻倍）
fn save_one(
    conn: &Connection,
    message_id: i64,
    dir: &std::path::Path,
    seq: usize,
    fname: &str,
    ctype: &str,
    bytes: &[u8],
) -> Result<Option<AttachmentRow>> {
    let exists: i64 = conn
        .query_row(
            "SELECT COUNT(*) FROM attachments WHERE message_id=?1 AND name=?2",
            rusqlite::params![message_id, fname],
            |r| r.get(0),
        )
        .unwrap_or(0);
    if exists > 0 {
        return Ok(None);
    }
    std::fs::create_dir_all(dir)?;
    let path = dir.join(format!("{}-{}", seq, fname));
    std::fs::write(&path, bytes)?;
    let size = bytes.len() as i64;
    conn.execute(
        "INSERT INTO attachments(message_id, name, ctype, size, path) VALUES(?1,?2,?3,?4,?5)",
        rusqlite::params![message_id, fname, ctype, size, path.to_string_lossy().to_string()],
    )?;
    let id = conn.last_insert_rowid();
    Ok(Some(AttachmentRow {
        id,
        message_id,
        name: fname.to_string(),
        ctype: ctype.to_string(),
        size,
        path: path.to_string_lossy().to_string(),
    }))
}

/// 抓一个链接：是文件就存成附件，是网页就把网页内容交回去（给上层决定要不要上浏览器）
fn take_url(
    conn: &Connection,
    cli: &reqwest::blocking::Client,
    message_id: i64,
    dir: &std::path::Path,
    seq: usize,
    url: &str,
    anchor: &str,
) -> Result<Take> {
    let resp = match cli.get(url).send() {
        Ok(r) => r,
        Err(_) => return Ok(Take::Fail),
    };
    if !resp.status().is_success() {
        return Ok(Take::Fail);
    }
    let ct = resp
        .headers()
        .get(reqwest::header::CONTENT_TYPE)
        .and_then(|v| v.to_str().ok())
        .unwrap_or("")
        .to_ascii_lowercase();
    let disp = resp
        .headers()
        .get(reqwest::header::CONTENT_DISPOSITION)
        .and_then(|v| v.to_str().ok())
        .unwrap_or("")
        .to_string();
    let clen = resp.content_length().unwrap_or(0);
    if clen > MAX_BYTES {
        return Ok(Take::Fail);
    }
    // 返回网页：不是文件。正文里的"点击下载"链接多半是这种，把页面交回去继续想办法
    if ct.contains("text/html") {
        let html = resp.text().unwrap_or_default();
        return if html.trim().is_empty() { Ok(Take::Fail) } else { Ok(Take::Html(html)) };
    }
    let bytes = match resp.bytes() {
        Ok(b) => b,
        Err(_) => return Ok(Take::Fail),
    };
    if bytes.is_empty() || bytes.len() as u64 > MAX_BYTES {
        return Ok(Take::Fail);
    }
    // 接口回话（链接过期 / 要登录 / 无权限）别当附件存：以前会落成 49 字节的 .bin
    if looks_like_api_reply(&ct, &bytes) {
        return Ok(Take::Fail);
    }
    // 文件名：Content-Disposition → URL 最后一段 → 锚文本 → 内容类型 / 魔数兜底
    let mut name = name_from_disposition(&disp);
    if name.is_none() {
        let seg = url.split('?').next().unwrap_or("").rsplit('/').next().unwrap_or("");
        let seg = percent_decode(seg);
        if !seg.is_empty() && seg.contains('.') && seg.len() <= 80 {
            name = Some(seg);
        }
    }
    let ctype = if ct.is_empty() { "application/octet-stream".to_string() } else { ct.clone() };
    let mut fname = sanitize(&name.unwrap_or_else(|| format!("附件-{}", seq)), seq);
    let lower = fname.to_ascii_lowercase();
    // 没后缀、或者给了个 .bin（说明服务器只回了 octet-stream）：按内容认一遍
    if std::path::Path::new(&fname).extension().is_none() || lower.ends_with(".bin") {
        if lower.ends_with(".bin") {
            fname.truncate(fname.len() - 4);
        }
        let by_type = ext_of_ctype(&ctype);
        let ext = sniff_ext(&bytes)
            .or(if by_type != ".bin" { Some(by_type) } else { None })
            .or_else(|| ext_from_anchor(&anchor));
        if let Some(e) = ext {
            fname.push_str(e);
        }
    }
    Ok(match save_one(conn, message_id, dir, seq, &fname, &ctype, &bytes)? {
        Some(a) => Take::Saved(a),
        None => Take::Dup,
    })
}

/// 第一步（要数据库，但很快）：把正文里的直链抓下来入库；再把"得进页面才有"的网址交回去
pub fn fetch_static(conn: &Connection, message_id: i64) -> Result<(FetchOutcome, Vec<String>)> {
    let (body_html, body_text, account_id): (String, String, i64) = conn
        .query_row(
            "SELECT COALESCE(body_html,''), COALESCE(body_text,''), account_id
               FROM messages WHERE id=?1",
            [message_id],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
        )
        .map_err(|e| Error::Other(format!("找不到这封邮件：{e}")))?;

    let mut cands: Vec<(String, String)> = Vec::new();
    cands.extend(links_from_html(&body_html));
    cands.extend(links_from_text(&body_text));
    // 去重（同一链接常出现好几遍），只留像文件的
    let mut seen = std::collections::HashSet::new();
    let mut picks: Vec<(String, String)> = Vec::new();
    for (u, a) in cands {
        // 正文里的相对地址没有可信基准，直接当没有
        let Some(abs) = resolve_url(None, &u) else { continue };
        if !looks_like_file_link(&abs, &a) {
            continue;
        }
        if !seen.insert(abs.clone()) {
            continue;
        }
        picks.push((abs, a));
        if picks.len() >= MAX_LINKS {
            break;
        }
    }
    if picks.is_empty() {
        return Ok((
            FetchOutcome {
                added: Vec::new(),
                skipped_html: 0,
                note: "正文里没写着能直接下载的文件地址".into(),
            },
            Vec::new(),
        ));
    }

    // 账号上配了代理就带上（跟收信同一条链）
    let proxy: String = conn
        .query_row("SELECT COALESCE(proxy,'') FROM accounts WHERE id=?1", [account_id], |r| r.get(0))
        .unwrap_or_default();
    let cli = client(if proxy.trim().is_empty() { None } else { Some(proxy.as_str()) })?;

    let dir = crate::home_dir()
        .join("attachments")
        .join("fetched")
        .join(message_id.to_string());
    std::fs::create_dir_all(&dir)?;

    let mut added: Vec<AttachmentRow> = Vec::new();
    let mut skipped_html = 0usize;
    let mut skipped_exist = 0usize;
    let mut failed = 0usize;
    let mut seq = 0usize;
    // 返回网页的那些，留给无头浏览器兜底
    let mut html_pages: Vec<String> = Vec::new();
    for (url, anchor) in picks.iter() {
        seq += 1;
        match take_url(conn, &cli, message_id, &dir, seq, url, anchor)? {
            Take::Saved(a) => added.push(a),
            Take::Dup => skipped_exist += 1,
            Take::Fail => failed += 1,
            Take::Html(html) => {
                // ① 网页里再抽一层：不少发票平台在页面里又直接给了 .pdf/.ofd 的地址
                let mut got_nested = false;
                let mut k = 0usize;
                for (nu, na) in links_from_html(&html) {
                    let Some(abs) = resolve_url(Some(url), &nu) else { continue };
                    if !looks_like_file_link(&abs, &na) {
                        continue;
                    }
                    k += 1;
                    if k > 4 {
                        break;
                    }
                    match take_url(conn, &cli, message_id, &dir, seq * 10 + k, &abs, &na)? {
                        Take::Saved(a) => {
                            added.push(a);
                            got_nested = true;
                        }
                        Take::Dup => skipped_exist += 1,
                        _ => {}
                    }
                }
                if got_nested {
                    continue;
                }
                // ② 静态层拿不到（云票那类单页应用，按钮是 JS 画的）：交给无头浏览器点下载
                if html_pages.len() < 3 {
                    html_pages.push(url.clone());
                }
                skipped_html += 1;
            }
        }
    }

    let mut bits: Vec<String> = Vec::new();
    if skipped_exist > 0 {
        bits.push(format!("{skipped_exist} 个已经在附件里了"));
    }
    if skipped_html > 0 {
        bits.push(format!("{skipped_html} 个链接打开是网页，要在页面里点下载"));
    }
    if failed > 0 {
        bits.push(format!("{failed} 个连不上"));
    }
    // 收尾：把「有附件」和附件名标回邮件本身（抓到的、以前就在的都算）
    mark_attached(conn, message_id)?;
    Ok((
        FetchOutcome {
            added,
            skipped_html,
            note: bits.join("，"),
        },
        html_pages,
    ))
}

/// 抓完收尾：只要这封邮件的附件表里有东西，就把列表上的「有附件」标出来，并把附件名写回
/// attach_names。以前只在新抓到文件时才标，于是「正文里直接下链接」这条路抓成功了、文件也
/// 入库了，邮件本身却还是 has_attachment=0，再打开就只显示「没抓到附件本体」。
pub fn mark_attached(conn: &Connection, message_id: i64) -> Result<()> {
    let names: Vec<String> = {
        let mut st = conn.prepare("SELECT name FROM attachments WHERE message_id=?1 ORDER BY id")?;
        let it = st.query_map([message_id], |r| r.get::<_, String>(0))?;
        it.filter_map(|x| x.ok()).collect()
    };
    if names.is_empty() {
        return Ok(());
    }
    conn.execute(
        "UPDATE messages SET has_attachment=1, attach_names=?2 WHERE id=?1",
        rusqlite::params![message_id, names.join("|")],
    )?;
    Ok(())
}

/// 这封邮件抓下来的文件放哪
pub fn fetch_dir(message_id: i64) -> std::path::PathBuf {
    crate::home_dir()
        .join("attachments")
        .join("fetched")
        .join(message_id.to_string())
}

/// 第二步：拿无头浏览器把这些网页里的「下载」按钮点掉，把文件读回来。
/// 一步可能要十几秒到一分钟，**不碰数据库**，调用方记得别攥着数据库锁。
/// 多个页面并行抓（每页各自一个浏览器实例 + 各自下载区），别一页一页排队等。
pub fn grab_pages(message_id: i64, pages: &[String]) -> Vec<crate::pagegrab::PageFile> {
    let base = fetch_dir(message_id);
    let mut handles = Vec::new();
    for (i, u) in pages.iter().take(3).enumerate() {
        let url = u.clone();
        let dir = base.join(format!("page-{i}"));
        handles.push(std::thread::spawn(move || {
            crate::pagegrab::grab_page_files(&url, &dir).unwrap_or_default()
        }));
    }
    let mut all = Vec::new();
    for h in handles {
        if let Ok(mut f) = h.join() {
            all.append(&mut f);
        }
    }
    all.truncate(12);
    all
}

/// 第三步：把浏览器抓下来的文件登记成这封邮件的附件
pub fn save_pages(
    conn: &Connection,
    message_id: i64,
    files: Vec<crate::pagegrab::PageFile>,
) -> Result<Vec<AttachmentRow>> {
    let dir = fetch_dir(message_id);
    let mut added: Vec<AttachmentRow> = Vec::new();
    for (i, f) in files.into_iter().enumerate() {
        let mut fname = sanitize(&f.name, 8000 + i);
        let mut ctype = f.ctype.clone();
        let lower = fname.to_ascii_lowercase();
        // 浏览器给的名字也可能是 download / 无后缀，按内容认一遍再入库
        if std::path::Path::new(&fname).extension().is_none() || lower.ends_with(".bin") {
            if lower.ends_with(".bin") {
                fname.truncate(fname.len() - 4);
            }
            let by_ct = ext_of_ctype(&ctype);
            let ext = sniff_ext(&f.bytes).or(if by_ct != ".bin" { Some(by_ct) } else { None });
            if let Some(e) = ext {
                fname.push_str(e);
                ctype = ctype_for_ext(e).to_string();
            }
        }
        match save_one(conn, message_id, &dir, 8000 + i, &fname, &ctype, &f.bytes)? {
            Some(a) => added.push(a),
            None => {}
        }
    }
    if !added.is_empty() {
        mark_attached(conn, message_id)?;
    }
    Ok(added)
}

/// 一把抓完（内部会在抓页面那段时间里一直握着借用，界面线程别直接用，走 main.rs 的分段调用）
pub fn fetch_links(conn: &Connection, message_id: i64) -> Result<FetchOutcome> {
    let (mut out, pages) = fetch_static(conn, message_id)?;
    if !pages.is_empty() {
        let files = grab_pages(message_id, &pages);
        let got = save_pages(conn, message_id, files)?;
        if !got.is_empty() {
            out.note = if out.note.is_empty() {
                format!("{} 个是从网页里点下载拿到的", got.len())
            } else {
                format!("{}，{} 个是从网页里点下载拿到的", out.note, got.len())
            };
            out.added.extend(got);
        }
    }
    Ok(out)
}
