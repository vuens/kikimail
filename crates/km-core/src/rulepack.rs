//! 规则包：规则内容不写死在程序里，放在仓库 `rules/*.json`，客户端定期拉取，
//! 装进本地 `rules` 表并把 source 记成 `pack:<id>`，可以整体停用、可以随时更新。
//!
//! 拉取失败时沿用上一次成功的缓存和已装规则，绝不影响收发信。

use rusqlite::{params, Connection};
use serde_json::Value;

use crate::db::{self, RuleRow};
use crate::error::{Error, Result};
use crate::rules::{ACTIONS, FIELDS, OPS};

pub const AUTO_KEY: &str = "rulepacks_auto";
pub const LAST_KEY: &str = "rulepack_last";
pub const META_KEY: &str = "rulepack_meta";
pub const ERR_KEY: &str = "rulepack_errors";
pub const AUTO_INTERVAL_DAYS: i64 = 3;

/// 三个源按顺序试：jsdelivr（国内直连稳）→ GitHub raw → Gitee API（base64）
pub const SOURCES: [(&str, &str, &str); 3] = [
    ("jsdelivr", "raw", "https://cdn.jsdelivr.net/gh/vuens/kikimail@main/rules/"),
    ("github", "raw", "https://raw.githubusercontent.com/vuens/kikimail/main/rules/"),
    ("gitee", "gitee", "https://gitee.com/api/v5/repos/vuens/kikimail/contents/rules/"),
];

fn base_priority(pack_id: &str) -> i64 {
    match pack_id {
        "spam-cn" => 10,
        "promo" => 30,
        "bills" => 40,
        "digest" => 50,
        _ => 80,
    }
}

/// 一条规则（包里的一条，字段跟 rules 表对得上）
#[derive(Debug, Clone)]
pub struct PackRule {
    pub name: String,
    pub match_all: bool,
    pub conditions: String,
    pub actions: String,
}

#[derive(Debug, Clone)]
pub struct Pack {
    pub id: String,
    pub name: String,
    pub version: String,
    pub rules: Vec<PackRule>,
}

/// 索引里的一个包 + 这次拉取的结果
#[derive(Debug, Clone, Default, serde::Serialize)]
pub struct PackState {
    pub id: String,
    pub name: String,
    pub version: String,
    pub desc: String,
    pub count: i64,
    pub enabled: i64,
    pub error: String,
    pub installed: bool,
}

#[derive(Debug, Default, serde::Serialize)]
pub struct SyncResult {
    pub ok: bool,
    pub error: String,
    pub source: String,
    pub packs: Vec<PackState>,
    pub total_rules: i64,
}

#[derive(Debug, Clone, Default)]
struct IndexItem {
    id: String,
    name: String,
    version: String,
    file: String,
    desc: String,
}

fn http() -> Result<reqwest::blocking::Client> {
    crate::translate::client()
}

/// 取一个文本文件；gitee 走 contents 接口，内容在 base64 里
fn fetch_text(kind: &str, dir: &str, file: &str) -> Result<String> {
    let cli = http()?;
    let url = format!("{dir}{file}");
    let resp = cli
        .get(&url)
        .header("User-Agent", "KikiMail-RS")
        .timeout(std::time::Duration::from_secs(15))
        .send()
        .map_err(|e| Error::Other(format!("{url}：{e}")))?;
    if !resp.status().is_success() {
        return Err(Error::Other(format!("{url}：HTTP {}", resp.status())));
    }
    let body = resp.text().map_err(|e| Error::Other(e.to_string()))?;
    if kind == "gitee" {
        let v: Value = serde_json::from_str(&body)
            .map_err(|e| Error::Other(format!("Gitee 返回的不是 JSON：{e}")))?;
        let b64 = v.get("content").and_then(|c| c.as_str()).unwrap_or("");
        let raw = base64::Engine::decode(&base64::engine::general_purpose::STANDARD, b64)
            .map_err(|e| Error::Other(format!("Gitee 内容解码失败：{e}")))?;
        return String::from_utf8(raw).map_err(|e| Error::Other(e.to_string()));
    }
    Ok(body.trim_start_matches('\u{feff}').to_string())
}

/// 索引：packs.json → 包列表
fn parse_index(text: &str) -> Result<Vec<IndexItem>> {
    let v: Value = serde_json::from_str(text.trim_start_matches('\u{feff}'))
        .map_err(|e| Error::Other(format!("索引不是 JSON：{e}")))?;
    let arr = v
        .get("packs")
        .and_then(|p| p.as_array())
        .ok_or_else(|| Error::Other("索引格式不对：缺 packs".into()))?;
    let mut out = Vec::new();
    for it in arr {
        let id = it.get("id").and_then(|x| x.as_str()).unwrap_or("").trim();
        let file = it.get("file").and_then(|x| x.as_str()).unwrap_or("").trim();
        if id.is_empty() || file.is_empty() {
            continue;
        }
        out.push(IndexItem {
            id: id.to_string(),
            name: it
                .get("name")
                .and_then(|x| x.as_str())
                .unwrap_or(id)
                .to_string(),
            version: it
                .get("version")
                .and_then(|x| x.as_str())
                .unwrap_or("")
                .to_string(),
            file: file.to_string(),
            desc: it.get("desc").and_then(|x| x.as_str()).unwrap_or("").to_string(),
        });
    }
    if out.is_empty() {
        return Err(Error::Other("索引里没有规则包".into()));
    }
    Ok(out)
}

/// 一个包文件 → 校验过的规则
fn parse_pack(text: &str, fallback_id: &str) -> Result<Pack> {
    let v: Value = serde_json::from_str(text.trim_start_matches('\u{feff}'))
        .map_err(|e| Error::Other(format!("规则包不是 JSON：{e}")))?;
    let id = v
        .get("id")
        .and_then(|x| x.as_str())
        .unwrap_or(fallback_id)
        .trim()
        .to_string();
    if id.is_empty() {
        return Err(Error::Other("规则包缺 id".into()));
    }
    let mut rules = Vec::new();
    for raw in v.get("rules").and_then(|r| r.as_array()).cloned().unwrap_or_default() {
        let name = raw.get("name").and_then(|x| x.as_str()).unwrap_or("").trim().to_string();
        if name.is_empty() {
            return Err(Error::Other("规则缺名字".into()));
        }
        let conds = raw.get("conditions").and_then(|c| c.as_array()).cloned().unwrap_or_default();
        if conds.is_empty() {
            return Err(Error::Other(format!("「{name}」没有条件")));
        }
        for c in &conds {
            let field = c.get("field").and_then(|x| x.as_str()).unwrap_or("");
            let op = c.get("op").and_then(|x| x.as_str()).unwrap_or("");
            let value = c.get("value").map(|x| x.to_string()).unwrap_or_default();
            if !FIELDS.iter().any(|(k, _)| *k == field) {
                return Err(Error::Other(format!("「{name}」字段 {field} 不支持")));
            }
            if !OPS.iter().any(|(k, _)| *k == op) {
                return Err(Error::Other(format!("「{name}」操作 {op} 不支持")));
            }
            if field != "has_attachment" && c.get("value").map(|x| x.is_null()).unwrap_or(true) {
                return Err(Error::Other(format!("「{name}」条件缺值")));
            }
            if op == "regex" {
                let pat = c.get("value").and_then(|x| x.as_str()).unwrap_or(&value);
                if regex::Regex::new(pat).is_err() {
                    return Err(Error::Other(format!("「{name}」正则写错了")));
                }
            }
        }
        let acts = raw.get("actions").and_then(|a| a.as_array()).cloned().unwrap_or_default();
        if acts.is_empty() {
            return Err(Error::Other(format!("「{name}」没有动作")));
        }
        for a in &acts {
            let ty = a.get("type").and_then(|x| x.as_str()).unwrap_or("");
            if !ACTIONS.iter().any(|(k, _)| *k == ty) {
                return Err(Error::Other(format!("「{name}」动作 {ty} 不支持")));
            }
            if (ty == "label" || ty == "move")
                && a.get("value").and_then(|x| x.as_str()).unwrap_or("").trim().is_empty()
            {
                return Err(Error::Other(format!("「{name}」动作缺值")));
            }
        }
        rules.push(PackRule {
            name,
            match_all: raw.get("match_all").map(|x| x.as_i64().unwrap_or(1) != 0).unwrap_or(true),
            conditions: serde_json::to_string(&conds).unwrap_or_else(|_| "[]".into()),
            actions: serde_json::to_string(&acts).unwrap_or_else(|_| "[]".into()),
        });
    }
    if rules.is_empty() {
        return Err(Error::Other("规则包里没有规则".into()));
    }
    Ok(Pack {
        id,
        name: v.get("name").and_then(|x| x.as_str()).unwrap_or("").to_string(),
        version: v.get("version").and_then(|x| x.as_str()).unwrap_or("").to_string(),
        rules,
    })
}

/// 这个包在本地已装的规则
fn installed(conn: &Connection, pack_id: &str) -> Vec<RuleRow> {
    let src = format!("pack:{pack_id}");
    db::rules(conn)
        .unwrap_or_default()
        .into_iter()
        .filter(|r| r.source == src)
        .collect()
}

/// 装进 rules 表：同名的保留用户改过的启用状态，包里已经删掉的规则一起清掉
pub fn install(conn: &Connection, pack: &Pack) -> Result<i64> {
    let src = format!("pack:{}", pack.id);
    let old = installed(conn, &pack.id);
    let base = base_priority(&pack.id);
    let now = chrono::Utc::now().to_rfc3339();
    for (i, rule) in pack.rules.iter().enumerate() {
        let priority = base + i as i64;
        match old.iter().find(|r| r.name == rule.name) {
            Some(prev) => {
                conn.execute(
                    "UPDATE rules SET priority=?2, match_all=?3, conditions=?4, actions=?5, source=?6
                      WHERE id=?1",
                    params![
                        prev.id,
                        priority,
                        if rule.match_all { 1 } else { 0 },
                        rule.conditions,
                        rule.actions,
                        src
                    ],
                )?;
            }
            None => {
                conn.execute(
                    "INSERT INTO rules(name, enabled, priority, match_all, account_id, conditions, actions, source, created_at)
                     VALUES(?1, 1, ?2, ?3, NULL, ?4, ?5, ?6, ?7)",
                    params![
                        rule.name,
                        priority,
                        if rule.match_all { 1 } else { 0 },
                        rule.conditions,
                        rule.actions,
                        src,
                        now
                    ],
                )?;
            }
        }
    }
    for prev in &old {
        if !pack.rules.iter().any(|r| r.name == prev.name) {
            db::delete_rule(conn, prev.id)?;
        }
    }
    Ok(pack.rules.len() as i64)
}

/// 整包启停
pub fn set_enabled(conn: &Connection, pack_id: &str, on: bool) -> Result<usize> {
    let src = format!("pack:{pack_id}");
    let n = conn.execute(
        "UPDATE rules SET enabled=?2 WHERE source=?1",
        params![src, if on { 1 } else { 0 }],
    )?;
    Ok(n)
}

pub fn auto_enabled(conn: &Connection) -> bool {
    db::get_setting(conn, AUTO_KEY)
        .ok()
        .flatten()
        .as_deref()
        != Some("0")
}

fn last_check(conn: &Connection) -> i64 {
    db::get_setting(conn, LAST_KEY)
        .ok()
        .flatten()
        .and_then(|v| v.parse::<i64>().ok())
        .unwrap_or(0)
}

/// 拉索引 → 逐包下载 → 安装。任何一包失败都不影响其它包。
pub fn sync(conn: &Connection) -> SyncResult {
    let mut out = SyncResult::default();
    let mut index: Option<(Vec<IndexItem>, String, String, String)> = None; // (包, 源名, 源目录, 源类型)
    let mut last_err = String::new();
    for (name, kind, dir) in SOURCES {
        match fetch_text(kind, dir, "packs.json").and_then(|t| parse_index(&t)) {
            Ok(items) => {
                index = Some((items, name.to_string(), dir.to_string(), kind.to_string()));
                break;
            }
            Err(e) => last_err = format!("{name}: {e}"),
        }
    }
    let Some((items, source, dir, src_kind)) = index else {
        out.ok = false;
        out.error = if last_err.is_empty() {
            "网络不可用".to_string()
        } else {
            last_err
        };
        out.packs = state(conn);
        return out;
    };

    let mut meta = Vec::new();
    let mut errs = Vec::new();
    let mut total = 0;    for it in &items {
        // 单个包：先用索引所在的源，失败就换其余源再试
        let mut ok_pack: Option<Pack> = None;
        let mut err = String::new();
        let mut tries: Vec<(String, String)> = vec![(src_kind.clone(), dir.clone())];
        for (_, kind, d) in SOURCES {
            if d != dir {
                tries.push((kind.to_string(), d.to_string()));
            }
        }
        for (kind, d) in tries {
            match fetch_text(&kind, &d, &it.file) {
                Ok(text) => match parse_pack(&text, &it.id) {
                    Ok(p) => {
                        ok_pack = Some(p);
                        break;
                    }
                    Err(e) => err = e.to_string(),
                },
                Err(e) => err = e.to_string(),
            }
        }
        match ok_pack {
            Some(pack) => {
                let count = install(conn, &pack).unwrap_or(0);
                let version = if pack.version.is_empty() { it.version.clone() } else { pack.version.clone() };
                total += count;
                meta.push(serde_json::json!({
                    "id": it.id,
                    "name": it.name,
                    "desc": it.desc,
                    "version": version,
                    "count": count,
                    "file": it.file,
                }));
                out.packs.push(PackState {
                    id: it.id.clone(),
                    name: it.name.clone(),
                    version,
                    desc: it.desc.clone(),
                    count,
                    enabled: count,
                    error: String::new(),
                    installed: true,
                });
            }
            None => {
                errs.push((it.id.clone(), err.clone()));
                out.packs.push(PackState {
                    id: it.id.clone(),
                    name: it.name.clone(),
                    version: it.version.clone(),
                    desc: it.desc.clone(),
                    count: 0,
                    enabled: 0,
                    error: err,
                    installed: false,
                });
            }
        }
    }
    let now = chrono::Utc::now().timestamp();
    let _ = db::set_setting(conn, LAST_KEY, &now.to_string());
    let _ = db::set_setting(
        conn,
        META_KEY,
        &serde_json::to_string(&meta).unwrap_or_else(|_| "[]".into()),
    );
    let _ = db::set_setting(
        conn,
        ERR_KEY,
        &serde_json::to_string(&errs.iter().map(|(id, e)| {
            serde_json::json!({"id": id, "error": e})
        }).collect::<Vec<_>>()).unwrap_or_else(|_| "[]".into()),
    );
    out.ok = true;
    out.source = source;
    out.total_rules = total;
    out
}

/// 当前装了什么：包里记录的版本 + 本地实际条数与启用条数
pub fn state(conn: &Connection) -> Vec<PackState> {
    let meta: Vec<Value> = db::get_setting(conn, META_KEY)
        .ok()
        .flatten()
        .and_then(|s| serde_json::from_str::<Vec<Value>>(&s).ok())
        .unwrap_or_default();
    let errs: Vec<Value> = db::get_setting(conn, ERR_KEY)
        .ok()
        .flatten()
        .and_then(|s| serde_json::from_str::<Vec<Value>>(&s).ok())
        .unwrap_or_default();
    let err_of = |id: &str| -> String {
        errs.iter()
            .find(|v| v.get("id").and_then(|x| x.as_str()) == Some(id))
            .and_then(|v| v.get("error").and_then(|x| x.as_str()))
            .unwrap_or("")
            .to_string()
    };
    let mut out = Vec::new();
    for v in meta {
        let id = v.get("id").and_then(|x| x.as_str()).unwrap_or("").to_string();
        if id.is_empty() {
            continue;
        }
        let rows = installed(conn, &id);
        let name = v
            .get("name")
            .and_then(|x| x.as_str())
            .filter(|s| !s.is_empty())
            .unwrap_or(&id)
            .to_string();
        out.push(PackState {
            id: id.clone(),
            name,
            version: v.get("version").and_then(|x| x.as_str()).unwrap_or("").to_string(),
            desc: v.get("desc").and_then(|x| x.as_str()).unwrap_or("").to_string(),
            count: rows.len() as i64,
            enabled: rows.iter().filter(|r| r.enabled).count() as i64,
            error: err_of(&id),
            installed: !rows.is_empty(),
        });
    }
    out
}

/// 到点才自动更新；返回是否真的跑了
pub fn auto_sync(conn: &Connection) -> bool {
    if !auto_enabled(conn) {
        return false;
    }
    let now = chrono::Utc::now().timestamp();
    if now - last_check(conn) < AUTO_INTERVAL_DAYS * 86_400 {
        return false;
    }
    sync(conn).ok
}
