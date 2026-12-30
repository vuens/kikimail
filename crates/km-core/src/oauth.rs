//! OAuth 登录：微软（live.com / outlook / hotmail）走设备码流程，授权回来的 refresh_token 存进账号的 secret 字段。
//!
//! 为什么只做微软的设备码：
//! - 微软官方支持 device code，IMAP/SMTP 的 delegated scope 也能拿到，用户只需要在浏览器里输一串 8 位码；
//! - Google 的 device flow 对 `https://mail.google.com/` 这类受限 scope 不开放，只能走「应用专用密码」，界面上照旧提示。
//!
//! secret 字段的约定：账号表的 `oauth` 列填 `ms` 表示这是微软 OAuth 账号，
//! 这时 refresh_token 存在 `oauth_secret` 列里，`secret` 留空。
//! 真正连服务器前用 `token_from_refresh()` 换一张短时 access token，XOAUTH2 用它认证。

use std::collections::HashMap;
use std::time::Duration;

use serde::{Deserialize, Serialize};

/// 微软公共客户端 ID（与普通版保持一致，桌面端用公共客户端不需要 secret）
pub const MS_CLIENT_ID: &str = "6c1b339b-55e2-47a2-89ec-81450d59bda9";
const MS_DEVICE_URL: &str = "https://login.microsoftonline.com/common/oauth2/v2.0/devicecode";
const MS_TOKEN_URL: &str = "https://login.microsoftonline.com/common/oauth2/v2.0/token";
const MS_SCOPE: &str = "offline_access openid email profile https://outlook.office.com/IMAP.AccessAsUser.All https://outlook.office.com/SMTP.Send";

/// 用户自己在设置里填的微软客户端 ID（留空就用内置那个）。
/// 界面不把内置值明文显示出来，留空＝内置，填了就整份生效。
static MS_OVERRIDE: std::sync::Mutex<Option<String>> = std::sync::Mutex::new(None);

pub fn set_ms_client_id(id: &str) {
    let v = id.trim();
    if let Ok(mut g) = MS_OVERRIDE.lock() {
        *g = if v.is_empty() { None } else { Some(v.to_string()) };
    }
}

pub fn ms_client_id() -> String {
    MS_OVERRIDE
        .lock()
        .ok()
        .and_then(|g| g.clone())
        .unwrap_or_else(|| MS_CLIENT_ID.to_string())
}

#[derive(Debug, Clone, Serialize)]
pub struct DeviceCode {
    pub device_code: String,
    pub user_code: String,
    pub verify_url: String,
    pub expires_in: i64,
    pub interval: i64,
}

#[derive(Debug, Clone, Serialize, Default)]
pub struct TokenSet {
    pub access_token: String,
    pub refresh_token: String,
    pub expires_in: i64,
    pub email: String,
}

/// 轮询结果：还在等、要慢点、拿到了、失败
#[derive(Debug, Clone)]
pub enum Poll {
    Pending,
    Slow(i64),
    Done(TokenSet),
    Failed(String),
}

fn client(use_proxy: bool) -> Result<reqwest::blocking::Client, String> {
    let mut b = reqwest::blocking::Client::builder()
        .timeout(Duration::from_secs(30))
        .user_agent("KikiMail-RS/0.1");
    // 微软登录服务在国内被拦，跟收信、翻译一样走系统代理；代理没开时回退直连
    if use_proxy {
        if let Some(px) = crate::translate::system_proxy() {
            if let Ok(p) = reqwest::Proxy::all(&px) {
                b = b.proxy(p);
            }
        }
    } else {
        b = b.no_proxy();
    }
    b.build().map_err(|e| format!("HTTP 客户端起不来：{e}"))
}

fn send_once(url: &str, form: &[(String, String)], use_proxy: bool) -> Result<(u16, String), String> {
    let c = client(use_proxy)?;
    let resp = c.post(url).form(form).send().map_err(|e| {
        if e.is_timeout() {
            "连接微软登录服务超时，检查一下网络/代理".to_string()
        } else {
            format!("连不上微软登录服务：{e}")
        }
    })?;
    let status = resp.status().as_u16();
    let body = resp.text().unwrap_or_default();
    Ok((status, body))
}

fn post_form(url: &str, form: Vec<(String, String)>) -> Result<(u16, String), String> {
    // 先按系统代理走；代理没开/连不上时再直连一次，两条路都堵才报错
    match send_once(url, &form, true) {
        Ok(v) => Ok(v),
        Err(e1) => match send_once(url, &form, false) {
            Ok(v) => Ok(v),
            Err(_) => Err(e1),
        },
    }
}

fn parse_error(body: &str) -> String {
    #[derive(Deserialize)]
    struct ErrBody {
        error: Option<String>,
        error_description: Option<String>,
    }
    if let Ok(e) = serde_json::from_str::<ErrBody>(body) {
        let code = e.error.unwrap_or_default();
        let desc = e.error_description.unwrap_or_default();
        // 微软的 description 很长还带 trace id，只留第一句
        let short = desc.split('\n').next().unwrap_or("").split("Trace ID").next().unwrap_or("").trim().to_string();
        if code == "authorization_pending" {
            return "authorization_pending".into();
        }
        if code == "slow_down" {
            return "slow_down".into();
        }
        if !code.is_empty() && !short.is_empty() {
            return format!("{code}：{short}");
        }
        if !code.is_empty() {
            return code;
        }
    }
    body.chars().take(200).collect()
}

/// 第 1 步：要一个 8 位码
pub fn device_start() -> Result<DeviceCode, String> {
    #[derive(Deserialize)]
    struct R {
        device_code: String,
        user_code: String,
        #[serde(alias = "verification_uri")]
        verification_uri: Option<String>,
        expires_in: i64,
        interval: Option<i64>,
    }
    let (status, body) = post_form(
        MS_DEVICE_URL,
        vec![("client_id".into(), ms_client_id()), ("scope".into(), MS_SCOPE.into())],
    )?;
    if status != 200 {
        return Err(format!("申请设备码失败：{}", parse_error(&body)));
    }
    let r: R = serde_json::from_str(&body).map_err(|e| format!("微软返回的不是 JSON：{e}"))?;
    Ok(DeviceCode {
        device_code: r.device_code,
        user_code: r.user_code,
        verify_url: r.verification_uri.unwrap_or_else(|| "https://microsoft.com/devicelogin".into()),
        expires_in: r.expires_in,
        interval: r.interval.unwrap_or(5),
    })
}

/// 第 2 步：每 interval 秒问一次「用户点完了吗」
pub fn device_poll(device_code: &str) -> Poll {
    #[derive(Deserialize)]
    struct R {
        access_token: String,
        refresh_token: Option<String>,
        expires_in: Option<i64>,
        id_token: Option<String>,
    }
    let res = post_form(
        MS_TOKEN_URL,
        vec![
            ("client_id".into(), ms_client_id()),
            ("grant_type".into(), "urn:ietf:params:oauth:grant-type:device_code".into()),
            ("device_code".into(), device_code.into()),
        ],
    );
    let (status, body) = match res {
        Ok(v) => v,
        Err(e) => return Poll::Failed(e),
    };
    if status == 200 {
        let Ok(r) = serde_json::from_str::<R>(&body) else {
            return Poll::Failed("微软返回的 token 解析不了".into());
        };
        return Poll::Done(TokenSet {
            access_token: r.access_token,
            refresh_token: r.refresh_token.unwrap_or_default(),
            expires_in: r.expires_in.unwrap_or(3600),
            email: r.id_token.as_deref().and_then(jwt_email).unwrap_or_default(),
        });
    }
    let msg = parse_error(&body);
    match msg.as_str() {
        "authorization_pending" => Poll::Pending,
        "slow_down" => Poll::Slow(10),
        _ => Poll::Failed(msg),
    }
}

/// 用 refresh_token 换新的 access_token（每次连服务器前调）
pub fn token_from_refresh(refresh_token: &str) -> Result<TokenSet, String> {
    #[derive(Deserialize)]
    struct R {
        access_token: String,
        refresh_token: Option<String>,
        expires_in: Option<i64>,
    }
    let (status, body) = post_form(
        MS_TOKEN_URL,
        vec![
            ("client_id".into(), ms_client_id()),
            ("grant_type".into(), "refresh_token".into()),
            ("refresh_token".into(), refresh_token.into()),
            ("scope".into(), MS_SCOPE.into()),
        ],
    )?;
    if status != 200 {
        return Err(format!("刷新授权失败：{}", parse_error(&body)));
    }
    let r: R = serde_json::from_str(&body).map_err(|e| format!("微软返回的不是 JSON：{e}"))?;
    Ok(TokenSet {
        access_token: r.access_token,
        refresh_token: r.refresh_token.unwrap_or_else(|| refresh_token.to_string()),
        expires_in: r.expires_in.unwrap_or(3600),
        email: String::new(),
    })
}

/// 账号是不是 OAuth 账号：是就返回 refresh_token
pub fn refresh_of(oauth: &str, oauth_secret: &str) -> Option<String> {
    if oauth.trim().eq_ignore_ascii_case("ms") && !oauth_secret.trim().is_empty() {
        Some(oauth_secret.trim().to_string())
    } else {
        None
    }
}

/// 组装 XOAUTH2 的初始响应：`user=xx@xx\x01auth=Bearer <token>\x01\x01`
pub fn xoauth2_string(user: &str, access_token: &str) -> String {
    format!("user={user}\x01auth=Bearer {access_token}\x01\x01")
}

/// access token 短时缓存（同一个账号在收信+发信里连着用，不必每次都刷）
/// key 用 refresh_token 的尾部，避免把整串 token 当键dump到内存快照里不好看
pub struct TokenCache {
    items: HashMap<String, (String, i64)>,
}

impl TokenCache {
    pub fn new() -> Self {
        Self { items: HashMap::new() }
    }

    fn key(refresh: &str) -> String {
        let tail: String = refresh.chars().rev().take(12).collect();
        format!("rt:{tail}")
    }

    /// 拿一张可用的 access token：缓存没过期就用缓存，否则刷新并回填
    pub fn get(&mut self, refresh: &str) -> Result<String, String> {
        let now = chrono::Utc::now().timestamp();
        let key = Self::key(refresh);
        if let Some((tok, exp)) = self.items.get(&key) {
            if *exp > now + 60 {
                return Ok(tok.clone());
            }
        }
        let set = token_from_refresh(refresh)?;
        // 提前 5 分钟过期，免得卡在边界上
        self.items.insert(key, (set.access_token.clone(), now + set.expires_in - 300));
        Ok(set.access_token)
    }

    pub fn put(&mut self, refresh: &str, token: &str, expires_in: i64) {
        let now = chrono::Utc::now().timestamp();
        self.items.insert(Self::key(refresh), (token.to_string(), now + expires_in - 300));
    }
}

impl Default for TokenCache {
    fn default() -> Self {
        Self::new()
    }
}

/// 从 id_token（JWT）的 payload 里取登录邮箱；解析不出来就返回 None
pub fn jwt_email(id_token: &str) -> Option<String> {
    let payload = id_token.split('.').nth(1)?;
    let json = String::from_utf8(base64url_decode(payload)?).ok()?;
    let v: serde_json::Value = serde_json::from_str(&json).ok()?;
    for key in ["preferred_username", "email", "upn", "unique_name"] {
        if let Some(s) = v.get(key).and_then(|x| x.as_str()) {
            if s.contains('@') {
                return Some(s.to_string());
            }
        }
    }
    None
}

fn base64url_decode(s: &str) -> Option<Vec<u8>> {
    const TABLE: &[u8] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
    let mut out: Vec<u8> = Vec::new();
    let mut buf: u32 = 0;
    let mut bits = 0;
    for ch in s.bytes() {
        if ch == b'=' {
            break;
        }
        let v = TABLE.iter().position(|&c| c == ch)? as u32;
        buf = (buf << 6) | v;
        bits += 6;
        if bits >= 8 {
            bits -= 8;
            out.push((buf >> bits) as u8);
        }
    }
    Some(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn 从_id_token_里解邮箱() {
        // {"preferred_username":"demo@example.com"} 的 base64url（无签名段）
        let payload = "eyJwcmVmZXJyZWRfdXNlcm5hbWUiOiJkZW1vQGV4YW1wbGUuY29tIn0";
        let jwt = format!("header.{payload}.sig");
        assert_eq!(jwt_email(&jwt).as_deref(), Some("demo@example.com"));
        assert!(jwt_email("坏掉的字符串").is_none());
    }

    #[test]
    fn 认得_oauth_标记() {
        assert_eq!(refresh_of("ms", "abc.def").as_deref(), Some("abc.def"));
        assert!(refresh_of("", "abc").is_none());
        assert!(refresh_of("ms", "  ").is_none());
    }

    #[test]
    fn xoauth2_串格式对() {
        let s = xoauth2_string("a@b.com", "TOKEN");
        assert_eq!(s, "user=a@b.com\u{1}auth=Bearer TOKEN\u{1}\u{1}");
    }

    #[test]
    fn 待授权状态认得出来() {
        assert_eq!(parse_error(r#"{"error":"authorization_pending"}"#), "authorization_pending");
        assert_eq!(parse_error(r#"{"error":"slow_down"}"#), "slow_down");
    }

    #[test]
    fn 真人能看懂的报错() {
        let body = r#"{"error":"invalid_grant","error_description":"AADSTS70000: bad code\nTrace ID: 123"}"#;
        let msg = parse_error(body);
        assert!(msg.starts_with("invalid_grant：AADSTS70000"));
        assert!(!msg.contains("Trace ID"));
    }
}
