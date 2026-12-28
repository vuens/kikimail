//! 极简 WebDAV 客户端（PROPFIND / MKCOL / PUT / GET / DELETE），给「云附件」用。
//!
//! 只做同步请求，够传附件、列目录、看配额就停手；不追求把 WebDAV 协议做全。
//! 坚果云 / Nextcloud / 群晖 / 宝塔 这些常见服务都能用，报错文案直接给人看。

use reqwest::blocking::{Client, RequestBuilder};
use reqwest::Method;
use serde::Serialize;
use std::time::Duration;

const PROPFIND_BODY: &str = r#"<?xml version="1.0" encoding="utf-8"?><d:propfind xmlns:d="DAV:"><d:prop><d:resourcetype/><d:getcontentlength/><d:getlastmodified/></d:prop></d:propfind>"#;
const QUOTA_BODY: &str = r#"<?xml version="1.0" encoding="utf-8"?><d:propfind xmlns:d="DAV:"><d:prop><d:quota-available-bytes/><d:quota-used-bytes/></d:prop></d:propfind>"#;

/// 远端一个条目（文件或目录）
#[derive(Debug, Clone, Serialize)]
pub struct DavEntry {
    pub name: String,
    pub is_dir: bool,
    pub size: i64,
    pub modified: String,
}

/// 远端配额
#[derive(Debug, Clone, Serialize)]
pub struct DavQuota {
    pub used: i64,
    pub available: i64,
    pub total: i64,
}

pub struct WebDav {
    base: String,
    user: String,
    pass: String,
    timeout: u64,
}

impl WebDav {
    pub fn new(base: &str, user: &str, pass: &str) -> Result<Self, String> {
        let mut base = base.trim().to_string();
        if base.is_empty() {
            return Err("没填服务器地址".into());
        }
        if !base.to_lowercase().starts_with("http://") && !base.to_lowercase().starts_with("https://") {
            base = format!("https://{base}");
        }
        Ok(Self {
            base: base.trim_end_matches('/').to_string(),
            user: user.trim().to_string(),
            pass: pass.to_string(),
            timeout: 30,
        })
    }

    /// 拼远端地址：每段单独做百分号编码，中文名也能传
    pub fn url(&self, path: &str, trailing: bool) -> String {
        let clean = path.trim_matches('/');
        if clean.is_empty() {
            return format!("{}/", self.base);
        }
        let quoted: Vec<String> = clean.split('/').map(percent_encode).collect();
        let joined = quoted.join("/");
        if trailing {
            format!("{}/{joined}/", self.base)
        } else {
            format!("{}/{joined}", self.base)
        }
    }

    fn client(&self) -> Result<Client, String> {
        let mut b = Client::builder()
            .timeout(Duration::from_secs(self.timeout))
            .user_agent("KikiMail-WebDAV/1.0");
        // 本机/内网的 DAV（127.0.0.1:8899 这种）不能走系统代理：
        // reqwest 默认吃 HTTP_PROXY，代理再去连 127.0.0.1 就变成「一直在列目录」。
        if is_local_host(&self.base) {
            b = b.no_proxy();
        }
        b.build()
            .map_err(|e| format!("HTTP 客户端起不来：{e}"))
    }

    fn send(
        &self,
        method: Method,
        path: &str,
        body: Option<String>,
        extra: Vec<(String, String)>,
        trailing: bool,
    ) -> Result<(u16, Vec<u8>), String> {
        let client = self.client()?;
        let url = self.url(path, trailing);
        let mut rb: RequestBuilder = client.request(method.clone(), &url);
        if !self.user.is_empty() {
            rb = rb.basic_auth(&self.user, Some(&self.pass));
        }
        for (k, v) in extra {
            rb = rb.header(k, v);
        }
        if let Some(b) = body {
            rb = rb.body(b);
        }
        let resp = rb.send().map_err(|e| self.friendly(&e))?;
        let status = resp.status().as_u16();
        let bytes = resp.bytes().map(|b| b.to_vec()).unwrap_or_default();
        match status {
            401 | 403 | 404 | 405 | 409 => Err(explain(status)),
            _ => Ok((status, bytes)),
        }
    }

    /// 把 reqwest 的错误翻成人话
    fn friendly(&self, e: &reqwest::Error) -> String {
        if e.is_timeout() {
            return "连接超时：服务器没在 30 秒内回应，检查地址和端口".into();
        }
        if e.is_connect() {
            return format!("连不上服务器：{e}\n检查地址、端口、是否 https、以及代理设置");
        }
        format!("网络错误：{e}")
    }

    /// 连得上就回一句人话
    pub fn test(&self) -> Result<String, String> {
        let (status, _) = self.send(
            Method::from_bytes(b"PROPFIND").unwrap(),
            "",
            Some(PROPFIND_BODY.to_string()),
            vec![("Depth".into(), "0".into()), ("Content-Type".into(), "application/xml".into())],
            true,
        )?;
        if status == 200 || status == 207 {
            Ok("连接正常".into())
        } else {
            Err(format!("服务器返回 {status}"))
        }
    }

    /// 建多级目录；已存在也算成功
    pub fn mkcol(&self, path: &str) -> Result<(), String> {
        let clean = path.trim_matches('/');
        if clean.is_empty() {
            return Ok(());
        }
        let parts: Vec<&str> = clean.split('/').collect();
        for i in 0..parts.len() {
            let sub = parts[..=i].join("/");
            match self.send(Method::from_bytes(b"MKCOL").unwrap(), &sub, None, vec![], true) {
                Ok((s, _)) => {
                    if !(s == 200 || s == 201 || s == 204 || s == 405) {
                        return Err(format!("新建目录失败：{s}"));
                    }
                }
                // 405/409 等于「这个目录已经有了」，对建目录来说就是成功
                Err(e) if e.contains("冲突") || e.contains("405") => continue,
                Err(e) => return Err(e),
            }
        }
        Ok(())
    }

    /// 上传（自动建目录）
    pub fn put_bytes(&self, path: &str, data: Vec<u8>, content_type: &str) -> Result<(), String> {
        if let Some((dir, _)) = path.rsplit_once('/') {
            if !dir.is_empty() {
                self.mkcol(dir)?;
            }
        }
        let client = self.client()?;
        let url = self.url(path, false);
        let mut rb = client.put(&url);
        if !self.user.is_empty() {
            rb = rb.basic_auth(&self.user, Some(&self.pass));
        }
        let resp = rb
            .header("Content-Type", content_type)
            .body(data)
            .send()
            .map_err(|e| self.friendly(&e))?;
        let status = resp.status().as_u16();
        if status == 200 || status == 201 || status == 204 {
            Ok(())
        } else {
            Err(explain(status))
        }
    }

    pub fn get(&self, path: &str) -> Result<Vec<u8>, String> {
        let (status, bytes) = self.send(Method::GET, path, None, vec![], false)?;
        if status != 200 {
            return Err(format!("下载失败：{status}"));
        }
        Ok(bytes)
    }

    /// 目录里有什么（Depth:1，不含目录自己）
    pub fn list_dir(&self, path: &str) -> Result<Vec<DavEntry>, String> {
        let (status, raw) = self.send(
            Method::from_bytes(b"PROPFIND").unwrap(),
            path,
            Some(PROPFIND_BODY.to_string()),
            vec![("Depth".into(), "1".into()), ("Content-Type".into(), "application/xml".into())],
            true,
        )?;
        if !(status == 200 || status == 207) {
            return Err(format!("列目录失败：{status}"));
        }
        let xml = String::from_utf8_lossy(&raw).to_string();
        let base_path = self.url_path(path);
        let mut out = Vec::new();
        for block in split_responses(&xml) {
            let href = tag_text(&block, "href").unwrap_or_default();
            if href.is_empty() {
                continue;
            }
            let target = url_path_of(&href);
            if target.trim_end_matches('/') == base_path.trim_end_matches('/') {
                continue; // 目录自己
            }
            let name = percent_decode(target.rsplit('/').next().unwrap_or(""));
            if name.is_empty() {
                continue;
            }
            let is_dir = block.contains("collection");
            let size = tag_text(&block, "getcontentlength")
                .and_then(|v| v.trim().parse::<i64>().ok())
                .unwrap_or(0);
            let modified = tag_text(&block, "getlastmodified").unwrap_or_default();
            out.push(DavEntry { name, is_dir, size, modified });
        }
        out.sort_by(|a, b| a.name.to_lowercase().cmp(&b.name.to_lowercase()));
        out.dedup_by(|a, b| a.name == b.name);
        Ok(out)
    }

    /// 查配额；服务器不报配额就如实说
    pub fn quota(&self, path: &str) -> Result<DavQuota, String> {
        let (status, raw) = self.send(
            Method::from_bytes(b"PROPFIND").unwrap(),
            path,
            Some(QUOTA_BODY.to_string()),
            vec![("Depth".into(), "0".into()), ("Content-Type".into(), "application/xml".into())],
            true,
        )?;
        if !(status == 200 || status == 207) {
            return Err(format!("查空间失败：{status}"));
        }
        let xml = String::from_utf8_lossy(&raw).to_string();
        let used = tag_text(&xml, "quota-used-bytes").and_then(|v| v.trim().parse::<i64>().ok());
        let avail = tag_text(&xml, "quota-available-bytes").and_then(|v| v.trim().parse::<i64>().ok());
        match (used, avail) {
            (Some(u), Some(a)) => Ok(DavQuota { used: u, available: a, total: u + a }),
            (Some(u), None) => Ok(DavQuota { used: u, available: 0, total: u }),
            (None, Some(a)) => Ok(DavQuota { used: 0, available: a, total: a }),
            (None, None) => Err("这台 WebDAV 没返回空间配额（坚果云/群晖一般支持，部分自建不支持）".into()),
        }
    }

    pub fn delete(&self, path: &str) -> Result<(), String> {
        match self.send(Method::DELETE, path, None, vec![], false) {
            Ok((s, _)) if s == 200 || s == 204 || s == 404 => Ok(()),
            Ok((s, _)) => Err(format!("删除失败：{s}")),
            Err(e) => {
                // 目录不带尾斜杠时 nginx 会回 409/301，补一次带斜杠的
                if e.contains("409") || e.contains("冲突") {
                    let (s, _) = self.send(Method::DELETE, path, None, vec![], true)?;
                    if s == 200 || s == 204 || s == 404 {
                        Ok(())
                    } else {
                        Err(format!("删除失败：{s}"))
                    }
                } else {
                    Err(e)
                }
            }
        }
    }

    pub fn exists(&self, path: &str) -> bool {
        for trailing in [false, true] {
            if let Ok((s, _)) = self.send(
                Method::from_bytes(b"PROPFIND").unwrap(),
                path,
                Some(PROPFIND_BODY.to_string()),
                vec![("Depth".into(), "0".into()), ("Content-Type".into(), "application/xml".into())],
                trailing,
            ) {
                if s == 200 || s == 207 {
                    return true;
                }
            }
        }
        false
    }

    /// 给外人的分享链接：填了公开前缀就用它拼，否则退回 WebDAV 地址本身
    pub fn share_url(&self, path: &str, public_base: &str) -> String {
        let base = public_base.trim().trim_end_matches('/');
        let quoted: Vec<String> = path.trim_matches('/').split('/').filter(|s| !s.is_empty()).map(percent_encode).collect();
        let joined = quoted.join("/");
        if base.is_empty() {
            return self.url(path, false);
        }
        if joined.is_empty() { base.to_string() } else { format!("{base}/{joined}") }
    }

    fn url_path(&self, path: &str) -> String {
        let full = self.url(path, true);
        url_path_of(&full)
    }
}

/* ------------------------------------------------------------ 小工具 */

/// 把常见状态码翻成能看懂的话
fn explain(status: u16) -> String {
    match status {
        401 => "账号或密码不对（401）。坚果云要用「应用密码」，不是登录密码；Nextcloud/群晖也是单独的访问密码".into(),
        403 => "没有权限（403），这个账号对目标目录不可写".into(),
        404 => "路径不存在（404）：服务器在，但这个目录没有。先确认地址末尾的路径对不对（比如 /dav/、/remote.php/dav/files/用户名/）".into(),
        405 => "这个地址不接受 WebDAV（405）：常见原因是填成了网站首页，真正的 WebDAV 一般在 /dav、/webdav、/remote.php/dav 这类子路径；也可能是面板没开 WebDAV 模块".into(),
        409 => "冲突（409）：多半是目录不存在或末尾少了斜杠".into(),
        s => format!("服务器返回 {s}"),
    }
}

/// 这个 DAV 地址是不是本机 / 内网（这类不该走系统代理）
fn is_local_host(base: &str) -> bool {
    let host = base
        .split("://")
        .nth(1)
        .unwrap_or(base)
        .split(['/', '?', '#'])
        .next()
        .unwrap_or("")
        .rsplit('@')
        .next()
        .unwrap_or("")
        .split(':')
        .next()
        .unwrap_or("")
        .to_ascii_lowercase();
    if host.is_empty() {
        return false;
    }
    matches!(host.as_str(), "localhost" | "127.0.0.1" | "[::1]" | "::1")
        || host.starts_with("127.")
        || host.starts_with("10.")
        || host.starts_with("192.168.")
        || host.starts_with("169.254.")
        || host
            .strip_prefix("172.")
            .and_then(|r| r.split('.').next())
            .and_then(|o| o.parse::<u8>().ok())
            .map(|o| (16..=31).contains(&o))
            .unwrap_or(false)
}

fn percent_encode(seg: &str) -> String {
    let mut out = String::new();
    for b in seg.as_bytes() {
        match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' => out.push(*b as char),
            _ => out.push_str(&format!("%{b:02X}")),
        }
    }
    out
}

fn percent_decode(s: &str) -> String {
    let bytes = s.as_bytes();
    let mut out: Vec<u8> = Vec::new();
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'%' && i + 2 < bytes.len() {
            let hex = std::str::from_utf8(&bytes[i + 1..i + 3]).unwrap_or("");
            if let Ok(v) = u8::from_str_radix(hex, 16) {
                out.push(v);
                i += 3;
                continue;
            }
        }
        out.push(bytes[i]);
        i += 1;
    }
    String::from_utf8_lossy(&out).to_string()
}

/// 取 URL 里 path 部分（不带域名、不带 query）
fn url_path_of(url: &str) -> String {
    let no_scheme = match url.find("://") {
        Some(i) => &url[i + 3..],
        None => url,
    };
    let path = match no_scheme.find('/') {
        Some(i) => &no_scheme[i..],
        None => "/",
    };
    match path.find(['?', '#']) {
        Some(i) => path[..i].to_string(),
        None => path.to_string(),
    }
}

/// 按 <response> 切块（命名空间前缀随意）
fn split_responses(xml: &str) -> Vec<String> {
    let lower = xml.to_lowercase();
    let mut out = Vec::new();
    let mut from = 0;
    while let Some(start) = lower[from..].find("<d:response") {
        let s = from + start;
        let Some(end_rel) = lower[s..].find("</d:response>") else { break };
        let e = s + end_rel + "</d:response>".len();
        out.push(xml[s..e].to_string());
        from = e;
    }
    if out.is_empty() {
        // 有些服务器用别的命名空间前缀，退一步按 :response 宽匹配
        let mut from = 0;
        while let Some(start) = lower[from..].find(":response") {
            let s = from + start;
            let Some(end_rel) = lower[s..].find("</") .and_then(|i| {
                lower[s + i..].find(":response>").map(|j| s + i + j + ":response>".len())
            }) else { break };
            out.push(xml[s..end_rel].to_string());
            from = end_rel;
        }
    }
    out
}

/// 取某个标签里的文字（忽略命名空间前缀与大小写）
fn tag_text(xml: &str, tag: &str) -> Option<String> {
    let lower = xml.to_lowercase();
    let needle = format!(":{tag}");
    let Some(pos) = lower.find(&needle) else { return None };
    let after = &xml[pos + needle.len()..];
    let gt = after.find('>')?;
    let rest = &after[gt + 1..];
    let end = rest.to_lowercase().find(&format!("</"))?;
    let text = rest[..end].trim().to_string();
    if text.is_empty() { None } else { Some(text) }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn local_host_skips_proxy() {
        // 本机/内网不能走系统代理，外网正常走
        assert!(is_local_host("http://127.0.0.1:8899/dav"));
        assert!(is_local_host("http://localhost/dav"));
        assert!(is_local_host("https://192.168.3.10:5006/dav"));
        assert!(is_local_host("http://172.16.0.5/dav"));
        assert!(!is_local_host("https://dav.jianguoyun.com/dav"));
        assert!(!is_local_host("http://172.32.0.5/dav"));
        assert!(!is_local_host(""));
    }

    #[test]
    fn 中文路径按段编码() {
        let d = WebDav::new("dav.jianguoyun.com/dav", "a@b.c", "x").unwrap();
        assert_eq!(d.url("KikiMail/割接.txt", false), "https://dav.jianguoyun.com/dav/KikiMail/%E5%89%B2%E6%8E%A5.txt");
    }

    #[test]
    fn 编码能还原() {
        assert_eq!(percent_decode("%E5%89%B2%E6%8E%A5.txt"), "割接.txt");
    }

    #[test]
    fn 解析目录列表() {
        let xml = r#"<?xml version="1.0"?><d:multistatus xmlns:d="DAV:">
          <d:response><d:href>/dav/KikiMail/</d:href><d:propstat><d:prop><d:resourcetype><d:collection/></d:resourcetype></d:prop></d:propstat></d:response>
          <d:response><d:href>/dav/KikiMail/%E5%89%B2%E6%8E%A5.txt</d:href><d:propstat><d:prop><d:resourcetype/>
            <d:getcontentlength>116</d:getcontentlength><d:getlastmodified>Sun, 28 Dec 2026 02:00:00 GMT</d:getlastmodified></d:prop></d:propstat></d:response>
        </d:multistatus>"#;
        let blocks = split_responses(xml);
        assert_eq!(blocks.len(), 2);
        assert_eq!(tag_text(&blocks[1], "getcontentlength").as_deref(), Some("116"));
        assert_eq!(percent_decode("割接.txt"), "割接.txt");
        assert!(blocks[1].contains("割接") || blocks[1].contains("%E5%89%B2"));
    }

    #[test]
    fn 解析配额() {
        let xml = r#"<d:multistatus xmlns:d="DAV:"><d:response><d:propstat><d:prop>
            <d:quota-used-bytes>1073741824</d:quota-used-bytes>
            <d:quota-available-bytes>3221225472</d:quota-available-bytes></d:prop></d:propstat></d:response></d:multistatus>"#;
        assert_eq!(tag_text(xml, "quota-used-bytes").as_deref(), Some("1073741824"));
        assert_eq!(tag_text(xml, "quota-available-bytes").as_deref(), Some("3221225472"));
    }

    #[test]
    fn 没填地址就报错() {
        assert!(WebDav::new("  ", "", "").is_err());
    }
}
