//! 链接安全检测：先把正文里的链接抠出来，跑本地规则；填了 key 再查 VirusTotal / BOCE。
//!
//! 本地规则不联网、不花钱，覆盖邮件里最常见的钓鱼特征（punycode 冒充、IP 直连、
//! 「@」混淆、短链、可疑后缀、登录关键词）。云端只有填了 key 才会发出去，默认不启用。

use regex::Regex;
use serde::Serialize;

pub const SAFE: &str = "safe";
pub const WARN: &str = "warn";
pub const RISK: &str = "risk";
pub const UNKNOWN: &str = "unknown";

/// 常见短链服务：跳转目标看不见，一律按可疑处理
const SHORTENERS: [&str; 19] = [
    "bit.ly", "t.co", "tinyurl.com", "goo.gl", "ow.ly", "is.gd", "buff.ly", "rebrand.ly",
    "cutt.ly", "shorturl.at", "t.cn", "url.cn", "suo.im", "dwz.cn", "sina.lt", "ht.ly",
    "rb.gy", "short.io", "linktr.ee",
];

/// 钓鱼站爱用的后缀（正常业务也用，所以只给「可疑」）
const RISKY_TLDS: [&str; 19] = [
    "top", "xyz", "click", "link", "work", "buzz", "rest", "icu", "cam", "surf", "bar",
    "quest", "monster", "lol", "cfd", "sbs", "bond", "cyou", "zip",
];

/// 钓鱼页面常见的路径词：只在「域名不是知名站点」时才当信号
const LURE_WORDS: [&str; 20] = [
    "login", "signin", "verify", "verification", "secure", "security", "account", "update",
    "password", "passwd", "unlock", "confirm", "billing", "invoice", "payment", "wallet",
    "auth", "session", "reset", "support",
];

/// 这些域名出现时不做「关键词」判断，避免把正常邮件吓人
const KNOWN_DOMAINS: [&str; 33] = [
    "qq.com", "tencent.com", "weixin.qq.com", "alipay.com", "taobao.com", "tmall.com",
    "jd.com", "baidu.com", "163.com", "126.com", "aliyun.com", "huaweicloud.com",
    "microsoft.com", "live.com", "outlook.com", "office.com", "apple.com", "icloud.com",
    "google.com", "gmail.com", "youtube.com", "github.com", "gitee.com", "gitlab.com",
    "amazon.com", "paypal.com", "stripe.com", "cloudflare.com", "gov.cn", "gov.uk", "gov",
    "edu.cn", "ac.cn",
];

#[derive(Debug, Clone, Serialize)]
pub struct LinkVerdict {
    pub url: String,
    pub host: String,
    pub level: String,
    pub reasons: Vec<String>,
    /// 云端结论（VT 引擎数 / BOCE 被墙）拼成的一句，没查就是空
    pub cloud: String,
}

pub fn level_label(level: &str) -> &'static str {
    match level {
        RISK => "有风险",
        WARN => "可疑",
        SAFE => "未发现风险",
        _ => "未检测",
    }
}

/// 从正文（HTML 或纯文本）里抠出 http(s) 链接，去重保序
pub fn extract_links(text: &str, limit: usize) -> Vec<String> {
    if text.is_empty() {
        return Vec::new();
    }
    // 先取 href，否则去标签时会把地址一起删掉
    let href = Regex::new(r#"(?i)href\s*=\s*["']?(https?://[^"'\s>]+)"#).unwrap();
    let tag = Regex::new(r"<[^>]+>").unwrap();
    let bare = Regex::new(r#"(?i)https?://[^\s<>"'）】》，。；、]+"#).unwrap();

    let mut found: Vec<String> = href
        .captures_iter(text)
        .filter_map(|c| c.get(1).map(|m| m.as_str().to_string()))
        .collect();
    let plain = tag.replace_all(text, " ").replace("&amp;", "&").replace("&nbsp;", " ");
    found.extend(bare.find_iter(&plain).map(|m| m.as_str().to_string()));

    let mut out = Vec::new();
    for raw in found {
        let url = raw
            .replace("&amp;", "&")
            .trim_end_matches(|c: char| ".,;:!?)]}\"'".contains(c))
            .to_string();
        if url.is_empty() || out.contains(&url) {
            continue;
        }
        out.push(url);
        if out.len() >= limit {
            break;
        }
    }
    out
}

fn host_of(url: &str) -> String {
    match reqwest::Url::parse(url) {
        Ok(u) => u.host_str().unwrap_or("").trim_end_matches('.').to_lowercase(),
        Err(_) => String::new(),
    }
}

fn is_ip(host: &str) -> bool {
    if host.is_empty() {
        return false;
    }
    let v4 = Regex::new(r"^\d{1,3}(\.\d{1,3}){3}$").unwrap();
    v4.is_match(host) || (host.contains(':') && host.chars().all(|c| c.is_ascii_hexdigit() || c == ':' || c == '.'))
}

fn is_known(host: &str) -> bool {
    KNOWN_DOMAINS
        .iter()
        .any(|k| host == *k || host.ends_with(&format!(".{k}")))
}

/// 只看 URL 本身，不联网
pub fn check_local(url: &str) -> LinkVerdict {
    let host = host_of(url);
    let mut reasons: Vec<String> = Vec::new();
    let mut level = SAFE;

    let bump = |cur: &mut &str, want: &'static str| {
        if *cur != RISK {
            *cur = want;
        }
    };

    if host.is_empty() {
        return LinkVerdict {
            url: url.to_string(),
            host,
            level: WARN.into(),
            reasons: vec!["链接里解析不出域名".into()],
            cloud: String::new(),
        };
    }
    if is_ip(&host) {
        bump(&mut level, WARN);
        reasons.push("直接用 IP 地址访问，没有域名".into());
    }
    if url.contains('。') || url.contains('\u{3002}') {
        bump(&mut level, WARN);
        reasons.push("域名里混了中文句号，是常见的仿冒写法".into());
    }
    let after_scheme = url.split("://").nth(1).unwrap_or("");
    let authority = after_scheme.split('/').next().unwrap_or("");
    if authority.contains('@') {
        bump(&mut level, RISK);
        reasons.push("地址里带「@」，真实域名会被藏在后面".into());
    }
    if host.starts_with("xn--") || host.contains(".xn--") {
        bump(&mut level, RISK);
        reasons.push("punycode 域名（形近字仿冒，看着像正规站其实不是）".into());
    }
    if host.matches('-').count() >= 3 {
        bump(&mut level, WARN);
        reasons.push("域名里连字符过多，常见的随机生成站".into());
    }
    if host.chars().count() > 40 {
        bump(&mut level, WARN);
        reasons.push("域名超长".into());
    }
    let tld = host.rsplit('.').next().unwrap_or("").to_string();
    if RISKY_TLDS.contains(&tld.as_str()) {
        bump(&mut level, WARN);
        reasons.push(format!(".{tld} 是钓鱼站高发后缀"));
    }
    if SHORTENERS.iter().any(|s| host == *s || host.ends_with(&format!(".{s}"))) {
        bump(&mut level, WARN);
        reasons.push("短链接，点开前看不到真实目标".into());
    }
    let path = reqwest::Url::parse(url).map(|u| u.path().to_lowercase()).unwrap_or_default();
    if !is_known(&host) {
        let lower = url.to_lowercase();
        let hit: Vec<&str> = LURE_WORDS.iter().copied().filter(|w| path.contains(w) || lower.contains(w)).collect();
        if !hit.is_empty() {
            bump(&mut level, WARN);
            reasons.push(format!("域名不熟悉，路径却在要你「{}」", hit[..hit.len().min(3)].join("、")));
        }
    }
    if url.to_lowercase().starts_with("http://") && level == SAFE {
        bump(&mut level, WARN);
        reasons.push("不是 https，内容可能被中途看到".into());
    }

    LinkVerdict { url: url.to_string(), host, level: level.into(), reasons, cloud: String::new() }
}

/// VirusTotal：查域名的恶意引擎数（不填 key 不查）
fn vt_lookup(cli: &reqwest::blocking::Client, host: &str, key: &str) -> Result<String, String> {
    let resp = cli
        .get(format!("https://www.virustotal.com/api/v3/domains/{host}"))
        .header("x-apikey", key)
        .timeout(std::time::Duration::from_secs(12))
        .send()
        .map_err(|e| format!("连不上 VirusTotal：{e}"))?;
    if !resp.status().is_success() {
        return Err(format!("VirusTotal 返回 {}", resp.status().as_u16()));
    }
    let data: serde_json::Value = resp.json().map_err(|e| format!("VirusTotal 返回不是 JSON：{e}"))?;
    let stats = data
        .get("data")
        .and_then(|d| d.get("attributes"))
        .and_then(|a| a.get("last_analysis_stats"));
    let Some(stats) = stats else { return Ok(String::new()) };
    let bad = stats.get("malicious").and_then(|v| v.as_i64()).unwrap_or(0)
        + stats.get("suspicious").and_then(|v| v.as_i64()).unwrap_or(0);
    let total = bad
        + stats.get("harmless").and_then(|v| v.as_i64()).unwrap_or(0)
        + stats.get("undetected").and_then(|v| v.as_i64()).unwrap_or(0);
    if bad > 0 {
        Ok(format!("VirusTotal：{bad}/{total} 个引擎判为恶意"))
    } else {
        Ok(format!("VirusTotal：{total} 个引擎无告警"))
    }
}

/// BOCE：查是否被墙 / 是否在备案黑名单（不填 key 不查）
fn boce_lookup(cli: &reqwest::blocking::Client, host: &str, key: &str) -> Result<String, String> {
    let mut notes = Vec::new();
    for (kind, label) in [("wall", "是否被墙"), ("blacklist", "备案黑名单")] {
        let resp = cli
            .get(format!("https://api.boce.com/v3/task/create/{kind}"))
            .query(&[("key", key), ("host", host)])
            .header("Accept", "application/json")
            .timeout(std::time::Duration::from_secs(15))
            .send();
        let Ok(resp) = resp else { continue };
        if !resp.status().is_success() {
            continue;
        }
        let Ok(data) = resp.json::<serde_json::Value>() else { continue };
        if data.get("error_code").and_then(|v| v.as_i64()).unwrap_or(0) != 0 {
            continue;
        }
        let Some(map) = data.get("data").and_then(|d| d.get(host)) else { continue };
        // wall 0=正常 1=被墙；blacklist 1=正常 2=黑名单
        if let Some(v) = map.get(kind).and_then(|v| v.as_i64()) {
            let bad = (kind == "wall" && v == 1) || (kind == "blacklist" && v == 2);
            notes.push(format!("BOCE {label}：{}", if bad { "异常" } else { "正常" }));
        }
    }
    Ok(notes.join("；"))
}

/// 扫一段正文里的所有链接；云端失败只在 cloud 里留一句说明，不影响本地结论
pub fn scan(text: &str, vt_key: &str, boce_key: &str) -> Vec<LinkVerdict> {
    let links = extract_links(text, 80);
    let mut out: Vec<LinkVerdict> = links.iter().map(|u| check_local(u)).collect();
    let vt_key = vt_key.trim();
    let boce_key = boce_key.trim();
    if vt_key.is_empty() && boce_key.is_empty() {
        return out;
    }
    let Ok(cli) = crate::translate::client() else { return out };

    let mut done: Vec<String> = Vec::new();
    for v in out.iter_mut() {
        if v.host.is_empty() || done.contains(&v.host) {
            continue;
        }
        done.push(v.host.clone());
        let mut notes: Vec<String> = Vec::new();
        if !vt_key.is_empty() {
            match vt_lookup(&cli, &v.host, vt_key) {
                Ok(n) if !n.is_empty() => {
                    if n.contains("判为恶意") {
                        v.level = RISK.into();
                        v.reasons.push(n.clone());
                    }
                    notes.push(n);
                }
                Ok(_) => {}
                Err(e) => notes.push(e),
            }
        }
        if !boce_key.is_empty() {
            match boce_lookup(&cli, &v.host, boce_key) {
                Ok(n) if !n.is_empty() => {
                    if n.contains("异常") {
                        if v.level != RISK {
                            v.level = WARN.into();
                        }
                    }
                    notes.push(n);
                }
                Ok(_) => {}
                Err(e) => notes.push(e),
            }
        }
        v.cloud = notes.join("；");
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn 链接能从html和纯文本里抠出来() {
        let html = r#"<p>点击 <a href="https://aliyun.com/login">这里</a> 或 https://bit.ly/x2 看看</p>"#;
        let links = extract_links(html, 10);
        assert!(links.iter().any(|u| u.contains("aliyun.com")));
        assert!(links.iter().any(|u| u.contains("bit.ly")));
        assert_eq!(links.len(), 2);
    }

    #[test]
    fn 短链和可疑后缀按可疑报() {
        let v = check_local("https://bit.ly/abc");
        assert_eq!(v.level, WARN);
        assert!(v.reasons.iter().any(|r| r.contains("短链")));

        let v = check_local("https://pay-check.xyz/top");
        assert!(v.reasons.iter().any(|r| r.contains("后缀")));
    }

    #[test]
    fn ip直连和_at混淆分得清轻重() {
        assert_eq!(check_local("https://192.168.1.10/login").level, WARN);
        let v = check_local("https://aliyun.com@evil.example/a");
        assert_eq!(v.level, RISK);
        assert!(v.reasons.iter().any(|r| r.contains("真实域名")));
    }

    #[test]
    fn 正常https站点不报可疑() {
        let v = check_local("https://www.aliyun.com/notice/123");
        assert_eq!(v.level, SAFE);
    }
}
