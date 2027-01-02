//! 正文翻译：Google 公开端（gtx）优先，MyMemory 兜底。
//!
//! 写法和 Python 版 `kikimail/translate.py` 对齐：不依赖任何密钥，单次上限
//! Google 1800 字符 / MyMemory 450 字符，长正文按句切段逐段翻；译文按
//! （邮件 id, 目标语言）落库缓存，同一封第二次打开不再走网络。
//!
//! 代理：先看 `KIKIMAIL_PROXY` 设置，再看环境变量，最后读注册表里的
//! WinINET 系统代理——本机常挂 Clash，环境变量往往是空的、注册表里才有。

use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::time::Duration;

use rusqlite::{params, Connection};

use crate::error::{Error, Result};

const UA: &str = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) KikiMail-RS";

/// 支持的目标语言（界面上的「翻译成…」就是这几个）
pub const LANGS: [(&str, &str); 5] = [
    ("zh-CN", "中文"),
    ("en", "英文"),
    ("ja", "日文"),
    ("ko", "韩文"),
    ("ru", "俄文"),
];

/// 系统代理。返回 `http://host:port` 形式，没有就 None。
pub fn system_proxy() -> Option<String> {
    if let Ok(v) = std::env::var("KIKIMAIL_PROXY") {
        let v = v.trim().to_string();
        if !v.is_empty() {
            return Some(if v.starts_with("http") {
                v
            } else {
                format!("http://{v}")
            });
        }
    }
    for key in [
        "HTTPS_PROXY",
        "https_proxy",
        "HTTP_PROXY",
        "http_proxy",
        "ALL_PROXY",
    ] {
        if let Ok(v) = std::env::var(key) {
            let v = v.trim().to_string();
            if !v.is_empty() {
                return Some(if v.starts_with("http") {
                    v
                } else {
                    format!("http://{v}")
                });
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
    let server = if let Some((_, v)) = server.split_once('=') {
        v.to_string()
    } else {
        server
    };
    if server.trim().is_empty() {
        return None;
    }
    Some(if server.starts_with("http") {
        server
    } else {
        format!("http://{server}")
    })
}

#[cfg(not(windows))]
fn registry_proxy() -> Option<String> {
    None
}

pub fn client() -> Result<reqwest::blocking::Client> {
    build_client(system_proxy().as_deref())
}

fn build_client(proxy: Option<&str>) -> Result<reqwest::blocking::Client> {
    let mut b = reqwest::blocking::Client::builder()
        .user_agent(UA)
        .timeout(Duration::from_secs(12))
        .connect_timeout(Duration::from_secs(8));
    if let Some(p) = proxy {
        let proxy =
            reqwest::Proxy::all(p).map_err(|e| Error::Other(format!("代理地址不对：{e}")))?;
        b = b.proxy(proxy);
    }
    b.build()
        .map_err(|e| Error::Other(format!("HTTP 客户端建不起来：{e}")))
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
    chunks
        .into_iter()
        .filter(|c| !c.trim().is_empty())
        .collect()
}

/// 解析 Google 两种端点返回的形状
fn parse_google(data: &serde_json::Value) -> Option<String> {
    let mut out = String::new();
    // translate_a/single：[[["译文","原文",…],…],…]
    if let Some(segs) = data.get(0).and_then(|v| v.as_array()) {
        for seg in segs {
            if let Some(t) = seg.get(0).and_then(|v| v.as_str()) {
                out.push_str(t);
            } else if let Some(t) = seg.get("trans").and_then(|v| v.as_str()) {
                out.push_str(t);
            }
        }
    }
    // clients5 的 translate_a/t：{"sentences":[{"trans":"…"}]} 或 [{"trans":"…"}]
    if out.trim().is_empty() {
        if let Some(arr) = data.get("sentences").and_then(|v| v.as_array()) {
            for s in arr {
                if let Some(t) = s.get("trans").and_then(|v| v.as_str()) {
                    out.push_str(t);
                }
            }
        } else if let Some(arr) = data.as_array() {
            for s in arr {
                if let Some(t) = s.get("trans").and_then(|v| v.as_str()) {
                    out.push_str(t);
                } else if let Some(t) = s.as_str() {
                    out.push_str(t);
                }
            }
        }
    }
    let out = out.trim().to_string();
    if out.is_empty() {
        None
    } else {
        Some(out)
    }
}

/// 发一次 GET 并拿 JSON：状态码和正文出问题都带上片段，排查时不用猜
fn get_json(
    cli: &reqwest::blocking::Client,
    url: &str,
    q: &[(&str, &str)],
    what: &str,
) -> Result<serde_json::Value> {
    let resp = cli
        .get(url)
        .query(q)
        .send()
        .map_err(|e| Error::Other(format!("连不上{what}：{e}")))?;
    let status = resp.status();
    let body = resp
        .text()
        .map_err(|e| Error::Other(format!("{what}读不出内容：{e}")))?;
    if !status.is_success() {
        return Err(Error::Other(format!(
            "{what}返回 {}：{}",
            status.as_u16(),
            clip(&body, 100)
        )));
    }
    serde_json::from_str(&body).map_err(|e| {
        Error::Other(format!(
            "{what}返回的不是 JSON（{e}）：{}",
            clip(&body, 100)
        ))
    })
}

/// 端点一：translate.googleapis.com 的 gtx（免 key，单次约 1800 字符）
fn google_gtx(cli: &reqwest::blocking::Client, chunk: &str, target: &str) -> Result<String> {
    let data = get_json(
        cli,
        "https://translate.googleapis.com/translate_a/single",
        &[
            ("client", "gtx"),
            ("sl", "auto"),
            ("tl", ggl_lang(target)),
            ("dt", "t"),
            ("q", chunk),
        ],
        " Google ",
    )?;
    parse_google(&data).ok_or_else(|| Error::Other("Google 没有返回译文".into()))
}

/// 端点二：clients5 的 dict-chrome-ex（同样免 key，gtx 被限流时它常常还通）
fn google_dict(cli: &reqwest::blocking::Client, chunk: &str, target: &str) -> Result<String> {
    let data = get_json(
        cli,
        "https://clients5.google.com/translate_a/t",
        &[
            ("client", "dict-chrome-ex"),
            ("sl", "auto"),
            ("tl", ggl_lang(target)),
            ("q", chunk),
        ],
        " Google 备用端点",
    )?;
    parse_google(&data).ok_or_else(|| Error::Other("Google 备用端点没有返回译文".into()))
}

/// 上一次走通的通道：1 = 直连，2 = 代理。国内网络里 Google 基本只能走代理，
/// 记住它以后每段都先走能通的那条，不用每段都白等一次直连超时。
static GOOD_ROUTE: std::sync::atomic::AtomicU8 = std::sync::atomic::AtomicU8::new(0);

/// Google 的整体策略：默认代理优先、直连兜底；上次哪条通了就先走哪条。
///
/// 以前是「配了系统代理就一定走代理」，代理节点不通时整篇每段都失败，
/// 全落到 MyMemory，而它每天额度很小，翻两篇就用完 → 满屏「没翻成」。
fn google(chunk: &str, target: &str) -> Result<String> {
    use std::sync::atomic::Ordering;
    let sys = system_proxy();
    let good = GOOD_ROUTE.load(Ordering::Relaxed);
    let mut tries: Vec<(bool, Option<String>)> = Vec::new();
    let mut push = |via_proxy: bool, p: Option<String>, tries: &mut Vec<(bool, Option<String>)>| {
        if via_proxy {
            if let Some(p) = p {
                tries.push((true, Some(p)));
            }
        } else {
            tries.push((false, None));
        }
    };
    match good {
        2 => {
            push(true, sys.clone(), &mut tries);
            push(false, None, &mut tries);
        }
        1 => {
            push(false, None, &mut tries);
            push(true, sys.clone(), &mut tries);
        }
        _ => {
            push(true, sys.clone(), &mut tries);
            push(false, None, &mut tries);
        }
    }
    let mut errs: Vec<String> = Vec::new();
    for (via_proxy, proxy) in tries {
        let tag = if via_proxy { "代理" } else { "直连" };
        let cli = match build_client(proxy.as_deref()) {
            Ok(c) => c,
            Err(e) => {
                errs.push(format!("{tag}：{e}"));
                continue;
            }
        };
        match google_gtx(&cli, chunk, target) {
            Ok(t) => {
                GOOD_ROUTE.store(if via_proxy { 2 } else { 1 }, Ordering::Relaxed);
                return Ok(t);
            }
            Err(e) => errs.push(format!("{tag} gtx：{e}")),
        }
        match google_dict(&cli, chunk, target) {
            Ok(t) => {
                GOOD_ROUTE.store(if via_proxy { 2 } else { 1 }, Ordering::Relaxed);
                return Ok(t);
            }
            Err(e) => errs.push(format!("{tag} dict：{e}")),
        }
    }
    Err(Error::Other(format!(
        "Google 都没通（{}）",
        errs.join("；")
    )))
}

fn mymemory(cli: &reqwest::blocking::Client, chunk: &str, target: &str) -> Result<String> {
    let resp = cli
        .get("https://api.mymemory.translated.net/get")
        .query(&[
            ("q", chunk),
            ("langpair", &format!("autodetect|{}", mm_lang(target))),
        ])
        .send()
        .map_err(|e| Error::Other(format!("连不上 MyMemory：{e}")))?;
    let data: serde_json::Value = resp
        .json()
        .map_err(|e| Error::Other(format!("MyMemory 返回的不是 JSON：{e}")))?;
    let status = data
        .get("responseStatus")
        .and_then(|v| v.as_i64())
        .unwrap_or(0);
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

/// 微软的语种码：中文要写 zh-Hans，别写 zh-CN
fn edge_lang(target: &str) -> &'static str {
    match target {
        "en" => "en",
        "ja" => "ja",
        "ko" => "ko",
        "ru" => "ru",
        _ => "zh-Hans",
    }
}

/// 微软 Edge 的免费翻译（浏览器内置那条，无鉴权）：body 就是纯字符串数组
fn edge_translate(cli: &reqwest::blocking::Client, chunk: &str, target: &str) -> Result<String> {
    let resp = cli
        .post("https://edge.microsoft.com/translate/translatetext")
        .query(&[
            ("from", ""),
            ("to", edge_lang(target)),
            ("isEnterpriseClient", "false"),
        ])
        .json(&vec![chunk])
        .send()
        .map_err(|e| Error::Other(format!("连不上微软翻译：{e}")))?;
    let status = resp.status();
    let body = resp
        .text()
        .map_err(|e| Error::Other(format!("微软翻译没回内容：{e}")))?;
    if !status.is_success() {
        return Err(Error::Other(format!(
            "微软翻译返回 {}：{}",
            status.as_u16(),
            clip(&body, 100)
        )));
    }
    let v: serde_json::Value = serde_json::from_str(&body)
        .map_err(|e| Error::Other(format!("微软翻译返回的不是 JSON：{e}")))?;
    let mut out = String::new();
    if let Some(arr) = v.as_array() {
        for item in arr {
            if let Some(t) = item
                .get("translations")
                .and_then(|x| x.get(0))
                .and_then(|x| x.get("text"))
                .and_then(|x| x.as_str())
            {
                out.push_str(t);
            }
        }
    }
    if out.trim().is_empty() {
        return Err(Error::Other(format!(
            "微软翻译没给译文：{}",
            clip(&body, 100)
        )));
    }
    Ok(out)
}

/// 火山翻译的 crx 内部接口（无鉴权，末尾不加斜杠会被 307 到同一端点，reqwest 会跟过去）
fn volc_translate(cli: &reqwest::blocking::Client, chunk: &str, target: &str) -> Result<String> {
    let resp = cli
        .post("https://translate.volcengine.com/crx/translate/v1")
        .json(&serde_json::json!({
            "source_language": "auto",
            "target_language": self_lang(target),
            "text": chunk,
        }))
        .send()
        .map_err(|e| Error::Other(format!("连不上火山翻译：{e}")))?;
    let status = resp.status();
    let body = resp
        .text()
        .map_err(|e| Error::Other(format!("火山翻译没回内容：{e}")))?;
    if !status.is_success() {
        return Err(Error::Other(format!(
            "火山翻译返回 {}：{}",
            status.as_u16(),
            clip(&body, 100)
        )));
    }
    let v: serde_json::Value = serde_json::from_str(&body)
        .map_err(|e| Error::Other(format!("火山翻译返回的不是 JSON：{e}")))?;
    let out = v
        .get("translation")
        .and_then(|x| x.as_str())
        .unwrap_or("")
        .trim();
    if out.is_empty() {
        return Err(Error::Other(format!(
            "火山翻译没给译文：{}",
            clip(&body, 100)
        )));
    }
    Ok(out.to_string())
}

/// Yandex 要求 id 是「32 位 hex-0-0」，缺了直接 403；source_lang 也不能写 auto
fn hex32() -> String {
    use std::time::{SystemTime, UNIX_EPOCH};
    let n = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    let mut h = (n as u128) ^ 0x9e37_79b9_7f4a_7c15_u128;
    let mut s = String::new();
    for _ in 0..4 {
        h = h
            .wrapping_mul(6364136223846793005)
            .wrapping_add(1442695040888963407);
        s.push_str(&format!("{:08x}", (h >> 32) as u32));
    }
    s
}

fn yandex_translate(cli: &reqwest::blocking::Client, chunk: &str, target: &str) -> Result<String> {
    let id = format!("{}-0-0", hex32());
    let lang = self_lang(target);
    // Yandex 不收 auto：中文正文按 zh 报，其它一律按 en 报（翻错语种它会自己纠正）
    let src = if looks_chinese(chunk) { "zh" } else { "en" };
    let resp = cli
        .post("https://translate.yandex.net/api/v1/tr.json/translate")
        .query(&[
            ("id", id.as_str()),
            ("srv", "android"),
            ("source_lang", src),
            ("target_lang", lang.as_str()),
        ])
        .form(&[("text", chunk)])
        .send()
        .map_err(|e| Error::Other(format!("连不上 Yandex：{e}")))?;
    let status = resp.status();
    let body = resp
        .text()
        .map_err(|e| Error::Other(format!("Yandex 没回内容：{e}")))?;
    if !status.is_success() {
        return Err(Error::Other(format!(
            "Yandex 返回 {}：{}",
            status.as_u16(),
            clip(&body, 100)
        )));
    }
    let v: serde_json::Value = serde_json::from_str(&body)
        .map_err(|e| Error::Other(format!("Yandex 返回的不是 JSON：{e}")))?;
    let out = v
        .get("text")
        .and_then(|x| x.get(0))
        .and_then(|x| x.as_str())
        .unwrap_or("")
        .trim();
    if out.is_empty() {
        return Err(Error::Other(format!(
            "Yandex 没给译文：{}",
            clip(&body, 100)
        )));
    }
    Ok(out.to_string())
}

/// 沉浸式翻译的免费网关：先拿设备级 JWT（30 分钟），再打它家的 free/translate
static IMT_TOKEN: std::sync::Mutex<Option<(String, std::time::Instant)>> =
    std::sync::Mutex::new(None);

fn imt_token(cli: &reqwest::blocking::Client) -> Result<String> {
    if let Ok(g) = IMT_TOKEN.lock() {
        if let Some((t, at)) = g.as_ref() {
            if at.elapsed() < Duration::from_secs(25 * 60) {
                return Ok(t.clone());
            }
        }
    }
    let dev = hex32();
    let v = get_json(
        cli,
        "https://api2.immersivetranslate.com/free-model/get-token",
        &[("deviceId", dev.as_str()), ("l", "0")],
        "沉浸式翻译取 token",
    )?;
    let t = v
        .get("data")
        .and_then(|x| x.as_str())
        .unwrap_or("")
        .trim()
        .to_string();
    if t.is_empty() {
        return Err(Error::Other("沉浸式翻译没发 token".into()));
    }
    if let Ok(mut g) = IMT_TOKEN.lock() {
        *g = Some((t.clone(), std::time::Instant::now()));
    }
    Ok(t)
}

fn imt_translate(cli: &reqwest::blocking::Client, chunk: &str, target: &str) -> Result<String> {
    let mut token = imt_token(cli)?;
    let mut body = String::new();
    for attempt in 0..2 {
        let resp = cli
            .post("https://aigw1.immersivetranslate.com/v1/free/translate")
            .header("Authorization", format!("Bearer {token}"))
            .header("Accept-Language", "zh-CN")
            .json(&serde_json::json!({ "to": target, "text": chunk }))
            .send()
            .map_err(|e| Error::Other(format!("连不上沉浸式翻译：{e}")))?;
        let status = resp.status();
        body = resp
            .text()
            .map_err(|e| Error::Other(format!("沉浸式翻译没回内容：{e}")))?;
        // token 过期会 401：清掉缓存重取一次
        if status.as_u16() == 401 && attempt == 0 {
            if let Ok(mut g) = IMT_TOKEN.lock() {
                *g = None;
            }
            token = imt_token(cli)?;
            continue;
        }
        if !status.is_success() {
            return Err(Error::Other(format!(
                "沉浸式翻译返回 {}：{}",
                status.as_u16(),
                clip(&body, 100)
            )));
        }
        break;
    }
    let v: serde_json::Value = serde_json::from_str(&body)
        .map_err(|e| Error::Other(format!("沉浸式翻译返回的不是 JSON：{e}")))?;
    let out = v
        .get("result")
        .and_then(|x| x.as_str())
        .unwrap_or("")
        .trim();
    if out.is_empty() {
        return Err(Error::Other(format!(
            "沉浸式翻译没给译文：{}",
            clip(&body, 120)
        )));
    }
    Ok(out.to_string())
}

/// 翻译通道：自建服务（LibreTranslate 风格）> 豆包（火山方舟）> 免费通道
#[derive(Debug, Clone, Default)]
pub struct Route {
    pub ark_key: String,
    pub ark_model: String,
    /// 自建翻译服务地址（填到 /translate 或只填域名都行）
    pub self_url: String,
    /// 自建服务的 X-API-Key
    pub self_key: String,
    /// auto（填了就按 自建→豆包 顺序）/ self / doubao / free / fast（按上次测速从快到慢）
    pub channel: String,
    /// 上次测速结果：(通道编号, 毫秒)，只留能用的，已按从快到慢排好；fast 模式照它挑
    pub bench_ms: Vec<(String, u64)>,
}

impl Route {
    fn wants_doubao(&self) -> bool {
        !self.ark_key.trim().is_empty() && self.channel != "free" && self.channel != "self"
    }
    fn wants_self(&self) -> bool {
        !self.self_url.trim().is_empty() && self.channel != "free" && self.channel != "doubao"
    }
    fn wants_fast(&self) -> bool {
        self.channel == "fast" && !self.bench_ms.is_empty()
    }
}

/// 从设置里读翻译通道配置（doubao_ark_* / translate_self_* / translate_channel / translate_bench）
pub fn route_from_settings(conn: &Connection) -> Route {
    let get = |k: &str| {
        crate::db::get_setting(conn, k)
            .ok()
            .flatten()
            .unwrap_or_default()
    };
    let channel = get("translate_channel");
    // 测速结果存在设置表里，键 translate_bench（bench() 的 JSON 原样存）
    let mut bench_ms: Vec<(String, u64)> = Vec::new();
    if let Ok(arr) = serde_json::from_str::<serde_json::Value>(&get("translate_bench")) {
        if let Some(a) = arr.as_array() {
            for it in a {
                let ok = it.get("ok").and_then(|x| x.as_bool()).unwrap_or(false);
                let id = it.get("id").and_then(|x| x.as_str()).unwrap_or("");
                let ms = it.get("ms").and_then(|x| x.as_u64()).unwrap_or(u64::MAX);
                if ok && !id.is_empty() {
                    bench_ms.push((id.to_string(), ms));
                }
            }
        }
    }
    bench_ms.sort_by_key(|(_, ms)| *ms);
    Route {
        ark_key: get("doubao_ark_key"),
        ark_model: get("doubao_ark_model"),
        self_url: get("translate_self_url"),
        self_key: get("translate_self_key"),
        channel: if channel.is_empty() {
            "auto".to_string()
        } else {
            channel
        },
        bench_ms,
    }
}

fn lang_zh(target: &str) -> &'static str {
    match target {
        "en" => "英文",
        "ja" => "日文",
        "ko" => "韩文",
        "ru" => "俄文",
        _ => "简体中文",
    }
}

fn clip(s: &str, n: usize) -> String {
    let t: String = s.chars().take(n).collect();
    if s.chars().count() > n {
        format!("{t}…")
    } else {
        t
    }
}

/// 上次试通的模型名：账号只会开通其中一两个，试通以后就别再逐个撞了
static GOOD_MODEL: std::sync::Mutex<Option<String>> = std::sync::Mutex::new(None);

/// 明确回过「没开通」的模型：记下来，之后每封每段都别再撞（一撞就是好几秒）
static BAD_MODELS: std::sync::Mutex<Vec<String>> = std::sync::Mutex::new(Vec::new());

/// 还没开通某个模型时方舟会回 404 ModelNotOpen；这里按常用顺序备几个候选。
/// 1.6 系列已被方舟列入「往期模型 / 即将下线」，所以 2.x 排在前面。
fn model_candidates(route: &Route) -> Vec<String> {
    let want = route.ark_model.trim();
    if !want.is_empty() {
        return vec![want.to_string()];
    }
    let mut v: Vec<String> = Vec::new();
    if let Ok(g) = GOOD_MODEL.lock() {
        if let Some(m) = g.clone() {
            v.push(m);
        }
    }
    for m in [
        "doubao-seed-2-1-lite",
        "doubao-seed-2-0-mini",
        "doubao-seed-1-6-flash-250715",
        "doubao-seed-1-6-251015",
        "doubao-seed-1-6-flash-250828",
    ] {
        if !v.iter().any(|x| x == m) {
            v.push(m.to_string());
        }
    }
    // 已经确认「没开通」的模型别再一个个撞：一个模型一次请求，五个就是十几秒
    let bad = BAD_MODELS.lock().map(|g| g.clone()).unwrap_or_default();
    v.retain(|m| !bad.contains(m));
    v
}

/// 用一个指定的模型发一次请求
fn doubao_once(model: &str, key: &str, chunk: &str, target: &str) -> Result<String> {
    let sys = format!(
        "你是翻译引擎。把用户发来的文本翻译成{}，只输出译文本身：不要解释、不要加引号、保留原有分段和换行。",
        lang_zh(target)
    );
    let cli = build_client(None)?;
    let resp = cli
        .post("https://ark.cn-beijing.volces.com/api/v3/chat/completions")
        .header("Authorization", format!("Bearer {key}"))
        .json(&serde_json::json!({
            "model": model,
            "temperature": 0,
            "messages": [
                { "role": "system", "content": sys },
                { "role": "user", "content": chunk }
            ]
        }))
        .send()
        .map_err(|e| Error::Other(format!("连不上豆包：{e}")))?;
    let status = resp.status();
    let body = resp
        .text()
        .map_err(|e| Error::Other(format!("豆包没回内容：{e}")))?;
    if !status.is_success() {
        return Err(Error::Other(format!(
            "豆包接口 {}：{}",
            status.as_u16(),
            clip(&body, 180)
        )));
    }
    let v: serde_json::Value = serde_json::from_str(&body)
        .map_err(|e| Error::Other(format!("豆包返回的不是 JSON：{e}")))?;
    let out = v
        .get("choices")
        .and_then(|x| x.get(0))
        .and_then(|x| x.get("message"))
        .and_then(|x| x.get("content"))
        .and_then(|x| x.as_str())
        .unwrap_or("")
        .trim()
        .to_string();
    if out.is_empty() {
        return Err(Error::Other(format!("豆包没给译文：{}", clip(&body, 160))));
    }
    Ok(out)
}

/// 豆包翻译：走火山方舟的对话接口，直接让它翻，别塞一堆标签。
/// 账号没开通模型时自动换下一个候选，全都不行就报清楚是「没开通」而不是「Key 不对」。
fn doubao(route: &Route, chunk: &str, target: &str) -> Result<String> {
    let key = route.ark_key.trim();
    if key.is_empty() {
        return Err(Error::Other("没填豆包 API Key".into()));
    }
    let mut tried: Vec<String> = Vec::new();
    let mut last = String::new();
    let cands = model_candidates(route);
    if cands.is_empty() {
        return Err(Error::Other(
            "豆包的候选模型之前都试过，账号一个都没开通（去方舟控制台「开通管理」开通，或在设置里填接入点 ID），这次不再重试".into(),
        ));
    }
    for model in cands {
        match doubao_once(&model, key, chunk, target) {
            Ok(t) => {
                if let Ok(mut g) = GOOD_MODEL.lock() {
                    *g = Some(model.clone());
                }
                return Ok(t);
            }
            Err(e) => {
                let s = e.to_string();
                tried.push(model.clone());
                last = s.clone();
                let model_not_open = s.contains("ModelNotOpen")
                    || s.contains("not activated")
                    || s.contains("InvalidEndpointOrModel")
                    || (s.contains("404") && s.contains("model"));
                if !model_not_open {
                    // Key 不对、限流、网络问题：换模型也没用，直接报上去
                    return Err(e);
                }
                // 记进黑名单，后面的段不再撞它
                if let Ok(mut g) = BAD_MODELS.lock() {
                    if !g.iter().any(|x| x == &model) {
                        g.push(model.clone());
                    }
                }
            }
        }
    }
    Err(Error::Other(format!(
        "账号还没开通这些模型（{}），去方舟控制台「开通管理」开通一个，或在设置里填自己的接入点 ID；最后一次返回：{}",
        tried.join("、"),
        clip(&last, 120)
    )))
}

/// 自建服务用的是两字母语言码（zh / en / ja …），zh-CN 要收成 zh
fn self_lang(target: &str) -> String {
    let t = target.trim();
    if t.starts_with("zh") {
        "zh".to_string()
    } else {
        t.split(['-', '_']).next().unwrap_or("en").to_lowercase()
    }
}

/// 猜源语言：M2M100 这类服务不吃 auto，必须给真实语言码，猜错它还回 400
fn self_guess_src(text: &str) -> String {
    if looks_chinese(text) {
        return "zh".to_string();
    }
    let (mut kana, mut hangul, mut cyr, mut arab) = (0usize, 0usize, 0usize, 0usize);
    let mut total = 0usize;
    for ch in text.chars().take(2000) {
        total += 1;
        match ch as u32 {
            0x3040..=0x30FF => kana += 1,
            0xAC00..=0xD7AF => hangul += 1,
            0x0400..=0x04FF => cyr += 1,
            0x0600..=0x06FF => arab += 1,
            _ => {}
        }
    }
    let hit = kana.max(hangul).max(cyr).max(arab);
    // 有点假名/谚文/西里尔/阿拉伯字就当是那门语言，否则按英文算
    if total > 0 && hit * 50 >= total {
        if kana == hit {
            "ja".to_string()
        } else if hangul == hit {
            "ko".to_string()
        } else if cyr == hit {
            "ru".to_string()
        } else {
            "ar".to_string()
        }
    } else {
        // 拉丁字母的文：先靠高频虚词认一下德语/法语/西语/意大利语/荷兰语。
        // 猜成英文去翻德语长文时，m2m100 常把大半原文照抄回来——界面上就是「德文一半中文一半」。
        let low = text.to_lowercase();
        let words: Vec<&str> = low
            .split(|c: char| !c.is_alphabetic())
            .filter(|w| !w.is_empty())
            .collect();
        let cnt = |set: &[&str]| words.iter().filter(|w| set.contains(*w)).count();
        let marks: [(&str, usize); 5] = [
            ("de", cnt(&["der", "die", "das", "und", "ist", "nicht", "den", "dem", "wird", "sind", "wir", "bitte", "auf", "sie"])),
            ("fr", cnt(&["le", "la", "les", "et", "est", "pour", "vous", "nous", "dans", "des", "une", "du", "que", "sur"])),
            ("es", cnt(&["el", "los", "las", "que", "para", "con", "una", "por", "del", "muy", "pero"])),
            ("it", cnt(&["il", "lo", "gli", "che", "per", "con", "della", "sono", "anche", "questo"])),
            ("nl", cnt(&["het", "een", "van", "niet", "dat", "voor", "met", "zijn", "wij", "ook"])),
        ];
        let best = marks
            .into_iter()
            .max_by_key(|(_, n)| *n)
            .unwrap_or(("en", 0));
        if best.1 >= 3 {
            best.0.to_string()
        } else {
            "en".to_string()
        }
    }
}

/// 自建服务地址填 https://host 也行，填到 /translate 也行，别拼出 /translate/translate
fn self_endpoint(url: &str) -> String {
    let u = url.trim().trim_end_matches('/');
    if u.contains("/translate") {
        u.to_string()
    } else {
        format!("{u}/translate")
    }
}

/// 网络层的失败原因只给一句人话：reqwest 的 Display 会把完整 URL 带出来，
/// 那等于把用户自己填的地址（有人还带 ?key=）打到界面上，不能直接往外抛。
fn net_hint(e: &reqwest::Error) -> String {
    if e.is_timeout() {
        "超时".to_string()
    } else if e.is_connect() {
        "连不上（看地址和网络）".to_string()
    } else if e.is_request() {
        "请求发不出去".to_string()
    } else {
        "网络错误".to_string()
    }
}

enum SelfFail {
    Net(String),
    Http(u16, String),
}

/// 自建服务偶发超时的时候别每封都等二十几秒：连续失败 2 次就歇 5 分钟，
/// 期间直接走后面的通道（自建真恢复了下一次成功会自动清掉）
static SELF_DOWN: std::sync::Mutex<(u32, Option<std::time::Instant>)> =
    std::sync::Mutex::new((0, None));

fn self_cool_left() -> Option<u64> {
    let g = SELF_DOWN.lock().ok()?;
    g.1?.checked_duration_since(std::time::Instant::now())
        .map(|d| d.as_secs().max(1))
}

fn self_cool_note(ok: bool) {
    let Ok(mut g) = SELF_DOWN.lock() else { return };
    if ok {
        g.0 = 0;
        g.1 = None;
        return;
    }
    g.0 += 1;
    if g.0 >= 2 {
        g.1 = std::time::Instant::now().checked_add(Duration::from_secs(300));
    }
}

/// 打一次自建服务：POST /translate，Key 只走 X-API-Key 头（绝不拼进 URL，
/// 免得进日志、进代理记录、进截图）
fn self_once(
    endpoint: &str,
    chunk: &str,
    src: &str,
    tgt: &str,
    key: &str,
) -> std::result::Result<String, SelfFail> {
    let cli = reqwest::blocking::Client::builder()
        .user_agent(UA)
        // 自建多半是 Workers AI 那种冷启动，实测一句 7~12 秒：原来卡 10 秒，
        // 结果是一部分段刚好超时被丢掉，界面看着就是「翻了一半、剩下还是德文」。
        .timeout(Duration::from_secs(40))
        .connect_timeout(Duration::from_secs(8))
        .build()
        .map_err(|e| SelfFail::Net(format!("HTTP 客户端建不起来：{e}")))?;
    let mut req = cli.post(endpoint).json(&serde_json::json!({
        "text": chunk,
        "source_lang": src,
        "target_lang": tgt,
    }));
    if !key.is_empty() {
        req = req.header("X-API-Key", key);
    }
    let resp = req.send().map_err(|e| SelfFail::Net(net_hint(&e)))?;
    let status = resp.status();
    let body = resp.text().unwrap_or_default();
    if !status.is_success() {
        return Err(SelfFail::Http(status.as_u16(), body));
    }
    let v: serde_json::Value =
        serde_json::from_str(&body).map_err(|_| SelfFail::Net("返回的不是 JSON".to_string()))?;
    for k in ["translation", "translated", "result", "text"] {
        if let Some(t) = v.get(k).and_then(|x| x.as_str()) {
            let t = t.trim();
            if !t.is_empty() {
                return Ok(t.to_string());
            }
        }
    }
    Err(SelfFail::Http(
        status.as_u16(),
        format!("没给译文：{}", clip(&body, 120)),
    ))
}

/// 自建翻译服务（LibreTranslate / Workers AI 那类）：
/// POST {地址}  {"text","source_lang","target_lang"} + 头 X-API-Key → {"translation":"…"}
fn self_translate(route: &Route, chunk: &str, target: &str) -> Result<String> {
    let url = route.self_url.trim();
    if url.is_empty() {
        return Err(Error::Other("没填自建翻译地址".into()));
    }
    let tgt = self_lang(target);
    let mut src = self_guess_src(chunk);
    // 源和目标是同一门语言，服务器会直接回 400，本地就别白跑一趟
    if src == tgt {
        return Ok(chunk.to_string());
    }
    if let Some(sec) = self_cool_left() {
        return Err(Error::Other(format!(
            "自建服务刚才连着失败，{} 秒后再试（这封先走别的通道）",
            sec
        )));
    }
    let endpoint = self_endpoint(url);
    let key = route.self_key.trim();
    let mut tries = 0u32;
    let mut corrected = false;
    loop {
        tries += 1;
        match self_once(&endpoint, chunk, &src, &tgt, key) {
            Ok(t) => {
                self_cool_note(true);
                return Ok(t);
            }
            // 国内直连别人家边缘节点偶尔会在握手阶段卡住，短超时 + 一次重试就能过去
            Err(SelfFail::Net(msg)) => {
                if tries < 2 {
                    std::thread::sleep(Duration::from_millis(300 * u64::from(tries)));
                    continue;
                }
                self_cool_note(false);
                return Err(Error::Other(format!(
                    "自建翻译连不上（试了 {tries} 次）：{msg}"
                )));
            }
            Err(SelfFail::Http(code, body)) => {
                // 400 多半是把源语言猜错了，换一种再试；401 之类就直接认命
                if code == 400 && !corrected {
                    corrected = true;
                    src = if src == "en" {
                        "zh".to_string()
                    } else {
                        "en".to_string()
                    };
                    if src == tgt {
                        return Ok(chunk.to_string());
                    }
                    continue;
                }
                let body = body.trim();
                return Err(Error::Other(if code == 401 || code == 403 {
                    "自建翻译说 Key 不对（401），去设置 → 翻译看看 Key".to_string()
                } else if code == 404 {
                    "自建翻译没有 /translate 这个接口（404），地址可能填错".to_string()
                } else {
                    format!("自建翻译接口 {code}：{}", clip(body, 160))
                }));
            }
        }
    }
}

/* ------------------------------------------------ 新增免费通道：必应 / LibreTranslate / Mozhi */

/// 从一段文本里取 pre 之后、post 之前的内容（必应首页是压缩过的整页 HTML，不值得引正则）
fn between<'a>(s: &'a str, pre: &str, post: &str) -> Option<&'a str> {
    let i = s.find(pre)? + pre.len();
    let rest = &s[i..];
    if post.is_empty() {
        return Some(rest);
    }
    let j = rest.find(post)?;
    Some(&rest[..j])
}

/// percent-encode：Mozhi 的 GET 要把译文整段塞进路径
fn urlenc(s: &str) -> String {
    let mut out = String::with_capacity(s.len() * 3);
    for b in s.as_bytes() {
        match *b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' => {
                out.push(*b as char)
            }
            _ => out.push_str(&format!("%{:02X}", b)),
        }
    }
    out
}

fn bing_lang(target: &str) -> &'static str {
    match target {
        "en" => "en",
        "ja" => "ja",
        "ko" => "ko",
        "ru" => "ru",
        "zh-TW" => "zh-Hant",
        _ => "zh-Hans",
    }
}

/// 只认两位语言码的那几家（LibreTranslate / Mozhi）
fn plain_lang(target: &str) -> &'static str {
    match target {
        "zh-CN" | "zh" => "zh",
        "zh-TW" => "zt",
        "en" => "en",
        "ja" => "ja",
        "ko" => "ko",
        "ru" => "ru",
        _ => "zh",
    }
}

struct BingTok {
    ig: String,
    key: String,
    token: String,
    at: std::time::Instant,
}
static BING_TOK: std::sync::Mutex<Option<BingTok>> = std::sync::Mutex::new(None);

/// 必应网页版翻译要先从首页摸到 IG 与防滥用 token，token 能用一小时，抓一次复用
fn bing_token(cli: &reqwest::blocking::Client) -> Result<(String, String, String)> {
    if let Ok(g) = BING_TOK.lock() {
        if let Some(t) = g.as_ref() {
            if t.at.elapsed().as_secs() < 2400 {
                return Ok((t.ig.clone(), t.key.clone(), t.token.clone()));
            }
        }
    }
    let html = cli
        .get("https://cn.bing.com/translator")
        .header("Accept-Language", "zh-CN,zh;q=0.9")
        .send()
        .map_err(|e| Error::Other(format!("必应首页：{e}")))?
        .text()
        .unwrap_or_default();
    let ig = between(&html, "IG:\"", "\"")
        .ok_or_else(|| Error::Other("必应首页里没找到 IG".to_string()))?
        .to_string();
    let arr = between(&html, "params_AbusePreventionHelper", "]")
        .ok_or_else(|| Error::Other("必应首页里没找到防滥用参数".to_string()))?;
    let body = arr.split('[').last().unwrap_or("");
    let mut it = body.split(',');
    let key = it.next().unwrap_or("").trim().trim_matches('"').to_string();
    let token = it.next().unwrap_or("").trim().trim_matches('"').to_string();
    if key.is_empty() || token.is_empty() {
        return Err(Error::Other("必应的防滥用参数是空的".to_string()));
    }
    if let Ok(mut g) = BING_TOK.lock() {
        *g = Some(BingTok {
            ig: ig.clone(),
            key: key.clone(),
            token: token.clone(),
            at: std::time::Instant::now(),
        });
    }
    Ok((ig, key, token))
}

fn bing_translate(cli: &reqwest::blocking::Client, chunk: &str, target: &str) -> Result<String> {
    let (ig, key, token) = bing_token(cli)?;
    let url = format!("https://cn.bing.com/ttranslatev3?isVertical=1&&IG={ig}&IID=translator.5028.1");
    let resp = cli
        .post(&url)
        .header("Referer", "https://cn.bing.com/translator")
        .form(&[
            ("fromLang", "auto-detect"),
            ("to", bing_lang(target)),
            ("text", chunk),
            ("token", token.as_str()),
            ("key", key.as_str()),
        ])
        .send()
        .map_err(|e| Error::Other(format!("必应：{e}")))?;
    let code = resp.status().as_u16();
    let body = resp.text().unwrap_or_default();
    if code != 200 {
        // token 过期 / 被限流：清掉缓存，下次重新抓
        if let Ok(mut g) = BING_TOK.lock() {
            *g = None;
        }
        return Err(Error::Other(format!("必应 {code}：{}", clip(&body, 120))));
    }
    let v: serde_json::Value = serde_json::from_str(&body)
        .map_err(|_| Error::Other(format!("必应回的不是 JSON：{}", clip(&body, 120))))?;
    let t = v
        .get(0)
        .and_then(|x| x.get("translations"))
        .and_then(|a| a.get(0))
        .and_then(|x| x.get("text"))
        .and_then(|x| x.as_str())
        .unwrap_or("");
    if t.trim().is_empty() {
        if let Ok(mut g) = BING_TOK.lock() {
            *g = None;
        }
        return Err(Error::Other(format!("必应没给译文：{}", clip(&body, 120))));
    }
    Ok(t.to_string())
}

/// 公共 LibreTranslate 实例：都是自建友好但常挂，挨个试
const LIBRE_HOSTS: [&str; 3] = [
    "https://lt.vern.cc",
    "https://libretranslate.de",
    "https://translate.argosopentech.com",
];

fn libre_translate(cli: &reqwest::blocking::Client, chunk: &str, target: &str) -> Result<String> {
    let mut last = String::from("没试成");
    for host in LIBRE_HOSTS {
        let url = format!("{host}/translate");
        let resp = match cli
            .post(&url)
            .form(&[
                ("q", chunk),
                ("source", "auto"),
                ("target", plain_lang(target)),
                ("format", "text"),
            ])
            .send()
        {
            Ok(r) => r,
            Err(e) => {
                last = format!("{} {}", host.trim_start_matches("https://"), e);
                continue;
            }
        };
        let code = resp.status().as_u16();
        let body = resp.text().unwrap_or_default();
        if code == 200 {
            if let Ok(v) = serde_json::from_str::<serde_json::Value>(&body) {
                if let Some(t) = v.get("translatedText").and_then(|x| x.as_str()) {
                    if !t.trim().is_empty() {
                        return Ok(t.to_string());
                    }
                }
            }
        }
        last = format!("{} {code}", host.trim_start_matches("https://"));
    }
    Err(Error::Other(format!("LibreTranslate 实例都不通（{last}）")))
}

/// Mozhi 是「把别人的接口套一层」的聚合器，一家家一家引擎地试
const MOZHI_HOSTS: [&str; 2] = ["https://mozhi.aryak.me", "https://nyc.mozhi.moe"];

fn mozhi_translate(cli: &reqwest::blocking::Client, chunk: &str, target: &str) -> Result<String> {
    let text = urlenc(chunk);
    let to = plain_lang(target);
    let mut last = String::from("没试成");
    for host in MOZHI_HOSTS {
        for engine in ["google", "bing", "duckduckgo"] {
            let url = format!("{host}/api/engine/{engine}/auto/{to}/{text}");
            let short = host.trim_start_matches("https://");
            match cli.get(&url).send() {
                Ok(resp) => {
                    let code = resp.status().as_u16();
                    let body = resp.text().unwrap_or_default();
                    if code == 200 && !body.trim().is_empty() && !body.trim_start().starts_with('<') {
                        return Ok(body.trim().to_string());
                    }
                    last = format!("{short} {engine} {code}");
                }
                Err(e) => last = format!("{short} {e}"),
            }
        }
    }
    Err(Error::Other(format!("Mozhi 都不通（{last}）")))
}

/* ---------------------------------------------------------------- 免费通道调度 */

/// 免费通道编号，顺序就是国内直连可用性顺序；MyMemory 额度最小压最后
const FREE_N: usize = 9;
const FREE_NAMES: [&str; FREE_N] = [
    "微软",
    "火山",
    "Yandex",
    "沉浸式",
    "必应",
    "谷歌",
    "LibreTranslate",
    "Mozhi",
    "MyMemory",
];

/// 上一次试通的免费通道：长邮件切十几段时，别每段都从微软重新撞一遍
static FREE_OK: AtomicUsize = AtomicUsize::new(usize::MAX);

/// 免费通道冷却：这些免费接口都有分钟级限流，连着撞会直接掐连接或回 429。
/// 连续失败 2 次记 3 分钟；429 / 额度用完记半小时（MyMemory 明说 24 小时就记一天）。
struct CoolState {
    fail: [u32; FREE_N],
    until: [Option<std::time::Instant>; FREE_N],
}
static COOL: std::sync::Mutex<Option<CoolState>> = std::sync::Mutex::new(None);

/// 还在冷却就回剩余秒数
fn cool_left(i: usize) -> Option<u64> {
    let g = COOL.lock().ok()?;
    let until = g.as_ref()?.until[i]?;
    until
        .checked_duration_since(std::time::Instant::now())
        .map(|d| d.as_secs().max(1))
}

fn cool_note(i: usize, ok: bool, note: &str) {
    if i >= FREE_N {
        return;
    }
    let Ok(mut g) = COOL.lock() else { return };
    if g.is_none() {
        *g = Some(CoolState {
            fail: [0; FREE_N],
            until: [None; FREE_N],
        });
    }
    let st = g.as_mut().unwrap();
    if ok {
        st.fail[i] = 0;
        st.until[i] = None;
        return;
    }
    st.fail[i] += 1;
    let n = note.to_lowercase();
    let secs = if n.contains("all available free translations") {
        24 * 3600
    } else if n.contains("429") || n.contains("too many") || n.contains("rate limit") {
        1800
    } else if st.fail[i] >= 2 {
        180
    } else {
        0
    };
    if secs > 0 {
        st.until[i] = std::time::Instant::now().checked_add(Duration::from_secs(secs));
    }
}

fn free_call(i: usize, cli: &reqwest::blocking::Client, chunk: &str, target: &str) -> Result<String> {
    match i {
        0 => edge_translate(cli, chunk, target),
        1 => volc_translate(cli, chunk, target),
        2 => yandex_translate(cli, chunk, target),
        3 => imt_translate(cli, chunk, target),
        4 => bing_translate(cli, chunk, target),
        5 => google(chunk, target),
        6 => libre_translate(cli, chunk, target),
        7 => mozhi_translate(cli, chunk, target),
        _ => {
            // MyMemory 单次只吃 450 字符，长段切开再拼
            let mut acc = String::new();
            for small in split_chunks(chunk, 440) {
                let t = mymemory(cli, &small, target)?;
                if !acc.is_empty() && !acc.ends_with('\n') {
                    acc.push(' ');
                }
                acc.push_str(&t);
            }
            if acc.trim().is_empty() {
                Err(Error::Other("MyMemory 没给结果".to_string()))
            } else {
                Ok(acc)
            }
        }
    }
}

/// 试免费通道：上次成功的排第一，然后按默认顺序；最多只试 MAX_TRIES 个，
/// 否则九家各等十几秒，一封信能卡一分钟。
fn free_chain(cli: &reqwest::blocking::Client, chunk: &str, target: &str, why: &mut Vec<String>) -> Option<String> {
    const MAX_TRIES: usize = 5;
    let last = FREE_OK.load(Ordering::Relaxed);
    let mut order: Vec<usize> = Vec::with_capacity(FREE_N);
    if last < FREE_N {
        order.push(last);
    }
    for i in 0..FREE_N {
        if i != last {
            order.push(i);
        }
    }
    let mut tried = 0usize;
    let mut skipped = 0usize;
    for i in order {
        if tried >= MAX_TRIES {
            break;
        }
        // 冷却中的别撞：免费接口被撞狠了会十分钟不理人，越急越慢
        if let Some(sec) = cool_left(i) {
            if skipped < 3 {
                why.push(format!("{}：冷却中，{} 秒后可再试", FREE_NAMES[i], sec));
            }
            skipped += 1;
            continue;
        }
        tried += 1;
        match free_call(i, cli, chunk, target) {
            Ok(t) if !t.trim().is_empty() => {
                // 有的接口会「成功」但把原文原样吐回来，这种不算翻成，换下一家
                if badly_untranslated(chunk, &t, target) {
                    why.push(format!("{}：原样返回，没翻", FREE_NAMES[i]));
                    continue;
                }
                FREE_OK.store(i, Ordering::Relaxed);
                cool_note(i, true, "");
                return Some(t);
            }
            Ok(_) => {
                why.push(format!("{}：空译文", FREE_NAMES[i]));
                cool_note(i, false, "空译文");
            }
            Err(e) => {
                let s = e.to_string();
                cool_note(i, false, &s);
                why.push(format!("{}：{}", FREE_NAMES[i], clip(&s, 90)));
            }
        }
    }
    None
}

/// 翻一段：自建 → 豆包 → 免费。
/// `self_dead` / `doubao_dead` 是整封共享的熔断标记：某段试不通，剩下的段就别再挨个等超时了。
/// fast 模式：上次测速谁快就先试谁，整封记住试通的通道，后面几段直接沿用
static FAST_LAST: std::sync::Mutex<Option<String>> = std::sync::Mutex::new(None);

fn fast_translate(
    cli: &reqwest::blocking::Client,
    chunk: &str,
    target: &str,
    route: &Route,
) -> Result<String> {
    const FAST_TRIES: usize = 4;
    let mut order: Vec<(String, u64)> = route.bench_ms.clone();
    if let Ok(g) = FAST_LAST.lock() {
        if let Some(id) = g.as_ref() {
            if let Some(pos) = order.iter().position(|(i, _)| i == id) {
                let hit = order.remove(pos);
                order.insert(0, hit);
            }
        }
    }
    let mut why: Vec<String> = Vec::new();
    let n_chars = chunk.chars().count();
    for (id, _) in order.into_iter().take(FAST_TRIES) {
        let r = match id.as_str() {
            "self" => self_translate(route, chunk, target),
            "doubao" => doubao(route, chunk, target),
            other => {
                let i = other
                    .trim_start_matches("free:")
                    .parse::<usize>()
                    .unwrap_or(99);
                free_call(i, cli, chunk, target)
            }
        };
        match r {
            Ok(t) if !t.trim().is_empty() => {
                // 「成功」但其实是原文原样返回的，记下来换下一个通道
                if badly_untranslated(chunk, &t, target) {
                    tlog(&format!("fast {n_chars} 字 {id}：原样返回 {} 字，换下一家", t.chars().count()));
                    why.push(format!("{id}：原样返回，没翻"));
                    continue;
                }
                if let Ok(mut g) = FAST_LAST.lock() {
                    *g = Some(id.clone());
                }
                return Ok(t);
            }
            Ok(_) => why.push(format!("{id}：空译文")),
            Err(e) => {
                tlog(&format!("fast {n_chars} 字 {id} 报错：{}", clip(&e.to_string(), 160)));
                why.push(format!("{id}：{}", clip(&e.to_string(), 100)));
            }
        }
    }
    tlog(&format!("fast {n_chars} 字 → 全没翻成：{}", clip(&why.join("；"), 300)));
    Err(Error::Other(format!(
        "按上次测速的顺序都没翻成（去「翻译」页点一次「测一下各通道速度」）：{}",
        why.join("；")
    )))
}

/// 翻一段：自建 → 豆包 → 免费。
/// `self_dead` / `doubao_dead` 是整封共享的熔断标记：某段试不通，剩下的段就别再挨个等超时了。
fn translate_one(
    cli: &reqwest::blocking::Client,
    chunk: &str,
    target: &str,
    route: &Route,
    self_dead: &AtomicBool,
    doubao_dead: &AtomicBool,
) -> Result<String> {
    // 「最快通道」模式不做固定顺序，直接按上次测速结果挑
    if route.wants_fast() {
        return fast_translate(cli, chunk, target, route);
    }
    let mut why: Vec<String> = Vec::new();
    let mut done = String::new();
    if route.wants_self() {
        if self_dead.load(Ordering::Relaxed) {
            why.push("自建：本封前面的段已失败，跳过".to_string());
        } else {
            match self_translate(route, chunk, target) {
                Ok(t) if !badly_untranslated(chunk, &t, target) => done = t,
                Ok(_) => why.push("自建：原样返回，没翻".to_string()),
                Err(e) => {
                    self_dead.store(true, Ordering::Relaxed);
                    why.push(format!("自建：{}", clip(&e.to_string(), 160)));
                }
            }
        }
    }
    if done.is_empty() && route.wants_doubao() {
        if doubao_dead.load(Ordering::Relaxed) {
            why.push("豆包：本封前面的段已报错，跳过".to_string());
        } else {
            match doubao(route, chunk, target) {
                Ok(t) if !badly_untranslated(chunk, &t, target) => done = t,
                Ok(_) => why.push("豆包：原样返回，没翻".to_string()),
                Err(e) => {
                    let s = e.to_string();
                    // Key 不对、模型没开通这类配置问题，后面的段也不用再撞，直接全靠免费通道
                    let dead = s.contains("ModelNotOpen")
                        || s.contains("not activated")
                        || s.contains("AuthenticationError")
                        || s.contains("401")
                        || s.contains("403")
                        || s.contains("没填豆包");
                    if dead {
                        doubao_dead.store(true, Ordering::Relaxed);
                    }
                    why.push(format!("豆包：{}", clip(&s, 160)));
                }
            }
        }
    }
    if done.is_empty() {
        if let Some(t) = free_chain(cli, chunk, target, &mut why) {
            done = t;
        }
    }
    if done.is_empty() {
        tlog(&format!(
            "seg {} 字 → 没翻成：{}",
            chunk.chars().count(),
            clip(&why.join("；"), 400)
        ));
        let mut last = if why.is_empty() {
            "翻译服务都没有给结果".to_string()
        } else {
            why.join("；")
        };
        if route.self_url.trim().is_empty() && route.ark_key.trim().is_empty() {
            last = format!("没填自建地址和豆包 Key；免费通道：{last}");
        }
        return Err(Error::Other(last));
    }
    Ok(done)
}

/// 翻译链路的诊断日志：出问题时要能看出「这段是自建翻的、还是免费翻的、为什么没翻成」。
/// 不记正文，只记长度和原因，免得把邮件内容落到日志里。
fn tlog(msg: &str) {
    use std::io::Write;
    let p = crate::logs_dir().join("translate.log");
    let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(&p) else {
        return;
    };
    let ts = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    let _ = writeln!(f, "[{ts}] {msg}");
}

/// 判译文完整性前先把噪声剔掉：URL、邮箱，还有引号里的东西。
/// 引号里多半是界面按钮名、命令、型号（“ACPI Herunterfahren”“Powercycle”），
/// 译文把它们原样留着才对，拿它们算「没翻」会白重试、最后把好译文判成失败。
fn strip_noise(s: &str) -> String {
    let mut kept = String::with_capacity(s.len());
    let mut in_q = false;
    for c in s.chars() {
        match c {
            '"' | '„' | '“' | '”' | '«' | '»' | '「' | '」' => {
                in_q = !in_q;
                kept.push(' ');
            }
            _ if in_q => kept.push(' '),
            _ => kept.push(c),
        }
    }
    kept.split_whitespace()
        .filter(|w| !w.contains("://") && !w.contains('@') && w.chars().any(|c| c.is_alphabetic()))
        .collect::<Vec<_>>()
        .join(" ")
}

/// 目标语言的脚本字符占了多少：(字母类字符总数, 属于目标脚本的个数)
/// 中文按汉字/假名/谚文、俄文按西里尔、阿拉伯按阿拉伯字母，其余按拉丁字母。
fn script_hit(s: &str, target: &str) -> (usize, usize) {
    let mut all = 0usize;
    let mut ok = 0usize;
    for c in s.chars() {
        if !c.is_alphabetic() {
            continue;
        }
        all += 1;
        let in_script = match target {
            t if t.starts_with("zh") || t.starts_with("ja") => {
                ('\u{4e00}'..='\u{9fff}').contains(&c)
                    || ('\u{3040}'..='\u{30ff}').contains(&c)
                    || ('\u{ac00}'..='\u{d7af}').contains(&c)
            }
            t if t.starts_with("ko") => {
                ('\u{ac00}'..='\u{d7af}').contains(&c) || ('\u{4e00}'..='\u{9fff}').contains(&c)
            }
            t if t.starts_with("ru") || t.starts_with("uk") || t.starts_with("bg") => {
                ('\u{0400}'..='\u{04ff}').contains(&c)
            }
            t if t.starts_with("ar") || t.starts_with("fa") => ('\u{0600}'..='\u{06ff}').contains(&c),
            _ => c.is_ascii_alphabetic() || ('\u{00c0}'..='\u{024f}').contains(&c),
        };
        if in_script {
            ok += 1;
        }
    }
    (all, ok)
}

/// 只抓「几乎整段原样返回」这种硬坏：目标语言的字不到一成半，或者七成半以上还是原文的字母。
/// 通道层用它决定「这家算失败、换下一家」，判得松一点免得把正常译文（夹英文术语）误杀。
fn badly_untranslated(orig: &str, trans: &str, target: &str) -> bool {
    let orig_clean = strip_noise(orig);
    let orig = orig_clean.as_str();
    if orig.chars().count() < 40 {
        return false;
    }
    let trans_clean = strip_noise(trans);
    let t = trans_clean.trim();
    if t.is_empty() {
        return true;
    }
    let (oa, oh) = script_hit(orig, target);
    let or = if oa == 0 { 1.0 } else { oh as f32 / oa as f32 };
    // 原文本来就是这个语言：不用翻
    if or >= 0.6 {
        return false;
    }
    let (ta, th) = script_hit(t, target);
    if ta == 0 {
        return t.chars().count() > 3;
    }
    let tr = th as f32 / ta as f32;
    let other = (ta - th) as f32 / ta as f32;
    tr < 0.15 || other > 0.75
}

/// 这段译文像不像「压根没翻」或者「只翻了前半截」。
/// 起因：m2m100 这类模型的输出有 token 上限，一段太长时它会把后半截丢掉，
/// 界面看起来就是德文和中文一半一半，用户以为「分段翻译不完全」。
fn looks_incomplete(orig: &str, trans: &str, target: &str) -> bool {
    let orig_clean = strip_noise(orig);
    let orig = orig_clean.as_str();
    // 一小段（标题、按钮字、一行编号）判也判不准，别折腾
    if orig.chars().count() < 40 {
        return false;
    }
    // 不到 300 字的短段只抓「整段原样返回」这种硬坏：这类段落里常夹着按钮名、命令名，
    // 严格判据会把它当「只翻了一半」，结果是明明翻好了却报错
    if orig.chars().count() < 300 {
        return badly_untranslated(orig, trans, target);
    }
    let trans_clean = strip_noise(trans);
    let trans = trans_clean.trim();
    if trans.is_empty() {
        return true;
    }
    let (ta, th) = script_hit(trans, target);
    if ta == 0 {
        // 译文里一个字母都没有（只剩标点/符号）：肯定不对
        return trans.chars().count() > 3;
    }
    let tr = th as f32 / ta as f32;
    let (oa, oh) = script_hit(orig, target);
    let or = if oa == 0 { 1.0 } else { oh as f32 / oa as f32 };
    // 原文本来就是这个语言：不用翻，也就谈不上没翻全
    if or >= 0.6 {
        return false;
    }
    // 译文里几乎没有目标语言的字：等于原样返回
    if tr < 0.10 {
        return true;
    }
    // 译文里还残留着大段原文的字母（三分之一以上的字母不是目标语言）：只翻了一半
    let other_ratio = (ta - th) as f32 / ta as f32;
    if other_ratio > 0.35 && tr < 0.7 {
        return true;
    }
    let ol = orig.chars().count() as f32;
    let tl = trans.chars().count() as f32;
    if target.starts_with("zh") || target.starts_with("ja") || target.starts_with("ko") {
        // 中文译文正常比原文短不少（0.3~0.7）。长度几乎没变、中文占比又低，就是只翻了前半
        if tl / ol > 0.95 && tr < 0.55 {
            return true;
        }
        // 短得离谱：被砍得只剩几个字
        if tl / ol < 0.10 && ol > 200.0 {
            return true;
        }
    } else if tr < 0.45 {
        return true;
    }
    false
}

/// 翻一段并验完整性：看着只翻了一半就拦腰切成两半分别翻，递归到翻全或到最小粒度。
fn translate_seg(
    cli: &reqwest::blocking::Client,
    seg: &str,
    target: &str,
    route: &Route,
    self_dead: &AtomicBool,
    doubao_dead: &AtomicBool,
    depth: u8,
) -> Result<String> {
    let t = translate_one(cli, seg, target, route, self_dead, doubao_dead)?;
    let n = seg.chars().count();
    if !looks_incomplete(seg, &t, target) {
        return Ok(t);
    }
    // 已经切到最小粒度还这样：别把「半截译文」当译文交上去，让界面老实说这段没翻成
    if depth >= 4 || n <= 300 {
        return Err(Error::Other(format!(
            "只翻了前半截（{} 字），几家通道都这样",
            n
        )));
    }
    let parts = split_chunks(seg, n / 2 + 1);
    let mut out = String::new();
    for p in parts {
        let one = translate_seg(cli, &p, target, route, self_dead, doubao_dead, depth + 1)?;
        if !out.is_empty() && !out.ends_with('\n') {
            out.push(' ');
        }
        out.push_str(&one);
    }
    Ok(out)
}

/// 把整段文字译成 target
pub fn translate_text(text: &str, target: &str) -> Result<String> {
    translate_text_ex(text, target, &Route::default())
}

/// 长文切段后并发翻：同时跑 4 段，谁先空谁接下一段，结果按原顺序拼回去。
/// 一封要翻十几段的长邮件，比原来一段段干等快 3~4 倍。
pub fn translate_text_ex(text: &str, target: &str, route: &Route) -> Result<String> {
    let text = text.trim();
    if text.is_empty() {
        return Ok(String::new());
    }
    if target.starts_with("zh") && looks_chinese(text) {
        return Ok(text.to_string());
    }
    let cli = client()?;
    // 段子别切太长：自建的 m2m100 输出有上限，一段 1700 字符经常只翻回前半截
    let chunks: Vec<String> = split_chunks(text, 900);
    // 整封共享的两个熔断开关：某段试不通，剩下的段就别再挨个等超时
    let self_dead = AtomicBool::new(false);
    let doubao_dead = AtomicBool::new(false);
    if chunks.len() <= 1 {
        return translate_seg(&cli, &chunks[0], target, route, &self_dead, &doubao_dead, 0);
    }
    // 并发度：免费接口都有限流，4 是稳妥值；自建（Workers AI）那边一句要好几秒、
    // 一挤就排队更久，反而更容易超时，所以降到 2。
    let conc_base: usize = if route.wants_self() { 2 } else { 4 };
    let n = chunks.len();
    let conc = std::cmp::min(n, conc_base);
    let mut slots: Vec<Option<Result<String>>> = (0..n).map(|_| None).collect();
    let next = AtomicUsize::new(0);
    let (tx, rx) = std::sync::mpsc::channel::<(usize, Result<String>)>();
    std::thread::scope(|s| {
        for _ in 0..conc {
            let tx = tx.clone();
            let cli = &cli;
            let chunks = &chunks;
            let next = &next;
            let self_dead = &self_dead;
            let doubao_dead = &doubao_dead;
            s.spawn(move || loop {
                let i = next.fetch_add(1, Ordering::Relaxed);
                if i >= n {
                    break;
                }
                let r = translate_seg(cli, chunks[i].as_str(), target, route, self_dead, doubao_dead, 0);
                if tx.send((i, r)).is_err() {
                    break;
                }
            });
        }
        drop(tx);
        while let Ok((i, r)) = rx.recv() {
            slots[i] = Some(r);
        }
    });
    let mut out = String::new();
    let mut bad: Option<String> = None;
    for (i, slot) in slots.into_iter().enumerate() {
        match slot {
            Some(Ok(t)) => {
                if !out.is_empty() && !out.ends_with('\n') {
                    out.push(' ');
                }
                out.push_str(&t);
            }
            Some(Err(e)) => {
                if bad.is_none() {
                    bad = Some(format!("第 {} 段：{}", i + 1, e));
                }
            }
            None => {
                if bad.is_none() {
                    bad = Some(format!("第 {} 段：没有结果", i + 1));
                }
            }
        }
    }
    match bad {
        Some(e) => Err(Error::Other(e)),
        None => Ok(out),
    }
}

/* ---------------------------------------------------------------- 通道测速 */

/// 一个通道的测速结果
#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
pub struct BenchRow {
    pub name: String,
    pub kind: String,
    /// 通道编号：self / doubao / free:0..8（fast 模式按这个挑）
    pub id: String,
    pub ok: bool,
    pub ms: u64,
    pub note: String,
}

/// 每个通道各试一句，回可用性与耗时（界面上按快慢排）。
/// kind：self=自建 / doubao=豆包 / free=免费。
pub fn bench(route: &Route, target: &str) -> Vec<BenchRow> {
    let text = "Good morning. This is a translation speed test.";
    let target = if target.trim().is_empty() {
        "zh-CN"
    } else {
        target.trim()
    };
    let cli = match client() {
        Ok(c) => c,
        Err(e) => {
            return vec![BenchRow {
                name: "HTTP 客户端".to_string(),
                kind: "env".to_string(),
                id: "env".to_string(),
                ok: false,
                ms: 0,
                note: e.to_string(),
            }]
        }
    };
    // (显示名, 种类, 通道编号, 编号：100=自建 101=豆包 0..8=免费通道)
    let jobs: [(&str, &str, &str, usize); 11] = [
        ("自建服务", "self", "self", 100),
        ("豆包", "doubao", "doubao", 101),
        ("微软", "free", "free:0", 0),
        ("火山", "free", "free:1", 1),
        ("Yandex", "free", "free:2", 2),
        ("沉浸式", "free", "free:3", 3),
        ("必应", "free", "free:4", 4),
        ("谷歌", "free", "free:5", 5),
        ("LibreTranslate", "free", "free:6", 6),
        ("Mozhi", "free", "free:7", 7),
        ("MyMemory", "free", "free:8", 8),
    ];
    let mut rows: Vec<BenchRow> = Vec::with_capacity(jobs.len());
    // 每批最多 3 个：这些免费接口经不起十几路并发，一起打只会把自己打进冷却
    for batch in jobs.chunks(3) {
        let (tx, rx) = std::sync::mpsc::channel::<BenchRow>();
        std::thread::scope(|s| {
            for (name, kind, id, idx) in batch.iter() {
                let tx = tx.clone();
                let name = *name;
                let kind = *kind;
                let id = *id;
                let idx = *idx;
                let cli = &cli;
                s.spawn(move || {
                    let t0 = std::time::Instant::now();
                    let r = match idx {
                        100 => self_translate(route, text, target),
                        101 => doubao(route, text, target),
                        i => free_call(i, cli, text, target),
                    };
                    let ms = t0.elapsed().as_millis() as u64;
                    let (ok, note) = match &r {
                        Ok(t) => (true, clip(t, 60)),
                        Err(e) => (false, clip(&e.to_string(), 140)),
                    };
                    // 测速也算真实请求：成功的清掉冷却，失败的记上，别让翻译链接着又撞
                    if idx < 100 {
                        cool_note(idx, ok, &note);
                    }
                    let _ = tx.send(BenchRow {
                        name: name.to_string(),
                        kind: kind.to_string(),
                        id: id.to_string(),
                        ok,
                        ms,
                        note,
                    });
                });
            }
            drop(tx);
            while let Ok(row) = rx.recv() {
                rows.push(row);
            }
        });
    }
    // 能用的排前面，再按耗时从快到慢
    rows.sort_by(|a, b| match (a.ok, b.ok) {
        (true, false) => std::cmp::Ordering::Less,
        (false, true) => std::cmp::Ordering::Greater,
        _ => a.ms.cmp(&b.ms),
    });
    rows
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
    translate_mail_ex(conn, id, preferred, &Route::default())
}

pub fn translate_mail_ex(
    conn: &Connection,
    id: i64,
    preferred: &str,
    route: &Route,
) -> Result<Translation> {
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
        // 旧版本会把「只翻了前半截」的残缺译文存进缓存：这种缓存不认，重翻一遍覆盖掉，
        // 否则修好了逻辑也还是显示老样子。
        if !hit.trim().is_empty() && !looks_incomplete(&source, &hit, &target) {
            return Ok(Translation {
                text: hit,
                target,
                cached: true,
            });
        }
    }
    let text = translate_text_ex(&source, &target, route)?;
    crate::db::translation_put(conn, id, &target, &text)?;
    Ok(Translation {
        text,
        target,
        cached: false,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn 中文占比能认出来() {
        assert!(looks_chinese("你好，这是一封测试邮件，内容都是中文。"));
        assert!(!looks_chinese(
            "Hello, this is a test mail with plain English only."
        ));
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

    #[test]
    fn 原样返回的译文算没翻() {
        let orig = "Im Rahmen der automatischen Lüftung prüfen wir die Messwerte täglich und \
                    dokumentieren alle Abweichungen im Anlagenbuch.";
        assert!(badly_untranslated(orig, orig, "zh-CN"));
        assert!(!badly_untranslated(orig, "在自动通风范围内，我们每天检查测量值，并把所有偏差记录在设备簿里。", "zh-CN"));
    }

    #[test]
    fn 只翻了前半截的译文能被认出来() {
        let orig = "Bitte schalten Sie den Server aus und wieder ein, um von den neuesten \
                    Verbesserungen zu profitieren. Wir haben Ihnen daher empfohlen, den Neustart \
                    moeglichst bald selbst durchzufuehren, weil die Frist kurz ist.";
        // 正常的中文译文：认「翻全了」
        let good = "请关闭并重新开启服务器，以便享受最新的改进。我们建议您尽快自行重启，因为期限很短。";
        assert!(!looks_incomplete(orig, good, "zh-CN"));
        // 只翻了前半截：长度没怎么变、中文占比又低
        let half = "请关闭并重新开启服务器，以便享受最新的改进。 Wir haben Ihnen daher empfohlen, \
                    den Neustart moeglichst bald selbst durchzufuehren, weil die Frist kurz ist.";
        assert!(looks_incomplete(orig, half, "zh-CN"));
        // 原样返回
        assert!(looks_incomplete(orig, orig, "zh-CN"));
        // 原文本来就说目标语言：不当成没翻
        assert!(!looks_incomplete(good, good, "zh-CN"));
    }
}
