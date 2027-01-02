//! KikiMail 奇奇邮 · Rust 版核心层
//!
//! 分层：
//! - `model`  ：结构体（跟 Python 版 db.py 的列一一对应）
//! - `db`     ：SQLite（表结构照抄 Python 版）
//! - `mime`   ：原始邮件 → 标题/发件人/正文/附件
//! - `folders`：文件夹角色与中文显示名
//! - `imap`   ：TLS 连服务器、列文件夹、取最近 N 封
//! - `sync`   ：取 + 解析 + 落库（先取后写，Connection 不跨 await）
//! - `smtp`   ：发信（lettre）
//! - `translate` / `tts` / `render`：翻译、朗读、长截图与 PDF
//! - `rules`  ：过滤规则；`codes`：验证码提取；`urlsafe`：链接安全检测
//!
//! 后续里程碑（见仓库根 README）：SMTP 发信 → Tauri 三栏界面 → 规则/聚合 →
//! OAuth/WebDAV → 朗读/PDF/长截图/通知。

pub mod attfetch;
pub mod autostart;
pub mod autoact;
pub mod backup;
pub mod codes;
pub mod darkmail;
pub mod db;
pub mod eml;
pub mod error;
pub mod inlineimg;
pub mod folders;
pub mod idle;
pub mod imap;
pub mod mailto;
pub mod mime;
pub mod model;
pub mod notify;
pub mod oauth;
pub mod pagegrab;
pub mod pin;
pub mod proxyconn;
pub mod render;
pub mod rules;
pub mod rulepack;
pub mod secret;
pub mod smtp;
pub mod smtp_wire;
pub mod sync;
pub mod translate;
pub mod trayicon;
pub mod tts;
pub mod urlsafe;
pub mod webdav;

pub use error::{Error, Result};
/// 让上层（CLI / Tauri 命令层）不用自己再声明一遍 rusqlite
pub use rusqlite;

use std::path::PathBuf;

/// 数据目录：默认就是程序目录下的 `data`（绿色版就地存，拷走整个文件夹就走）
///
/// 优先级：`KIKIMAIL_HOME`／`KIKIMAIL_RS_HOME` → exe 同级 `data` → `%APPDATA%\KikiMail`。
/// 装到 Program Files 这类写不进去的地方时自动退回 `%APPDATA%\KikiMail`；
/// 早期 RS 版叫 `KikiMail-RS`，第一次启动时把旧目录整个搬过来。
/// （Python 老版用的是 `%LOCALAPPDATA%\KikiMail`，跟这里不冲突。）
pub fn home_dir() -> PathBuf {
    static HOME: std::sync::OnceLock<PathBuf> = std::sync::OnceLock::new();
    HOME.get_or_init(resolve_home).clone()
}

/// 真正定数据目录的那一步（只跑一次，结果进程内缓存）
fn resolve_home() -> PathBuf {
    if let Ok(v) = std::env::var("KIKIMAIL_HOME").or_else(|_| std::env::var("KIKIMAIL_RS_HOME")) {
        if !v.trim().is_empty() {
            return PathBuf::from(v);
        }
    }
    if let Some(d) = exe_data_dir() {
        return d;
    }
    let new = legacy_home();
    let old = std::env::var("APPDATA")
        .map(|b| PathBuf::from(b).join("KikiMail-RS"))
        .unwrap_or_else(|_| PathBuf::from("KikiMail-RS"));
    if old.is_dir() && !new.join("db").join("mail.db").exists() {
        let _ = copy_dir(&old, &new.join("db"));
    }
    new
}

/// 老位置：`%APPDATA%\KikiMail`（库里附件存的是绝对路径，搬家时要按这个前缀改）
fn legacy_home() -> PathBuf {
    let base = std::env::var("APPDATA").unwrap_or_else(|_| ".".into());
    PathBuf::from(base).join("KikiMail")
}

/// 便携数据目录：exe 同级的 `data`，建得出来、写得进去才算数。
/// 只认主程序（KikiMail.exe）；km-cli / examples 这类工具照旧走 `%APPDATA%`，
/// 免得命令行工具在自己目录里凭空建一个空库。
fn exe_data_dir() -> Option<PathBuf> {
    let exe = std::env::current_exe().ok()?;
    let name = exe.file_name()?.to_string_lossy().to_lowercase();
    if !name.starts_with("kikimail") {
        return None;
    }
    let dir = exe.parent()?.join("data");
    std::fs::create_dir_all(&dir).ok()?;
    let probe = dir.join(".write-test");
    std::fs::write(&probe, b"1").ok()?;
    let _ = std::fs::remove_file(&probe);
    Some(dir)
}

fn ensure_dir(p: PathBuf) -> PathBuf {
    let _ = std::fs::create_dir_all(&p);
    p
}

/// 数据根下按用途分类：db（库）、attachments（附件）、logs（日志）、
/// backups（本地备份）、todo（待办导出）、cache（临时抓取），不再一股脑堆在根上
pub fn db_dir() -> PathBuf {
    ensure_dir(home_dir().join("db"))
}
pub fn attachments_dir() -> PathBuf {
    ensure_dir(home_dir().join("attachments"))
}
pub fn logs_dir() -> PathBuf {
    ensure_dir(home_dir().join("logs"))
}
pub fn backups_dir() -> PathBuf {
    ensure_dir(home_dir().join("backups"))
}
pub fn todo_dir() -> PathBuf {
    ensure_dir(home_dir().join("todo"))
}
pub fn cache_dir() -> PathBuf {
    ensure_dir(home_dir().join("cache"))
}

/// 老版本把库、附件、日志全堆在数据目录根上。第一次以新结构启动时自动搬一次：
/// 复制（源目录原样留着，不删，出问题还能退回去），再把库里附件的绝对路径前缀换成新目录。
pub fn migrate_layout() -> Option<String> {
    let home = home_dir();
    if home.join("db").join("mail.db").exists() {
        return None;
    }
    let old = legacy_home();
    if old == home || !old.join("mail.db").is_file() {
        return None;
    }
    let to = home.join("db");
    if std::fs::create_dir_all(&to).is_err() {
        return None;
    }
    let mut moved = 0usize;
    for n in ["mail.db", "mail.db-wal", "mail.db-shm"] {
        let s = old.join(n);
        if s.is_file() && std::fs::copy(&s, to.join(n)).is_ok() {
            moved += 1;
        }
    }
    for d in ["attachments", "todo"] {
        let s = old.join(d);
        if s.is_dir() && copy_dir(&s, &home.join(d)).is_ok() {
            moved += 1;
        }
    }
    let logs = ensure_dir(home.join("logs"));
    for n in ["idle_debug.log", "push_seen.log"] {
        let s = old.join(n);
        if s.is_file() && std::fs::copy(&s, logs.join(n)).is_ok() {
            moved += 1;
        }
    }
    // 库里附件存的是绝对路径：把老前缀整体换成新前缀。
    // 老的两种前缀都要认：早期 RS 版目录(`KikiMail-RS`)和转正后的目录(`KikiMail`)，
    // 长的先匹配——否则 `KikiMail\` 会误吃 `KikiMail-RS\` 开头的路径。
    let newp = home.to_string_lossy().to_string();
    let mut fixed = 0usize;
    if let Ok(conn) = db::open(&to.join("mail.db")) {
        let mut prefs: Vec<String> = vec![
            old.to_string_lossy().to_string(),
            old.with_file_name("KikiMail-RS").to_string_lossy().to_string(),
        ];
        prefs.sort_by_key(|p| std::cmp::Reverse(p.chars().count()));
        prefs.dedup();
        for pref in prefs {
            let pat = format!("{pref}\\");
            fixed += conn
                .execute(
                    "UPDATE attachments SET path = ?1 || substr(path, ?2) WHERE path LIKE ?3",
                    rusqlite::params![newp, pat.chars().count() as i64 + 1, format!("{pat}%")],
                )
                .unwrap_or(0);
        }
    }
    ensure_dir(home.join("backups"));
    ensure_dir(home.join("cache"));
    let msg = format!(
        "数据搬家 {} -> {}（复制 {moved} 项，改写 {fixed} 条附件路径）",
        old.to_string_lossy(),
        home.to_string_lossy()
    );
    let _ = std::fs::write(logs.join("migrate.log"), format!("{msg}\n"));
    Some(msg)
}

/// 递归复制目录（已存在的同名文件不覆盖）。只用来做旧数据目录的一次性搬家。
fn copy_dir(src: &std::path::Path, dst: &std::path::Path) -> std::io::Result<()> {
    std::fs::create_dir_all(dst)?;
    for e in std::fs::read_dir(src)? {
        let e = e?;
        let p = e.path();
        let t = dst.join(e.file_name());
        if p.is_dir() {
            copy_dir(&p, &t)?;
        } else if !t.exists() {
            let _ = std::fs::copy(&p, &t);
        }
    }
    Ok(())
}

pub fn db_path() -> PathBuf {
    db_dir().join("mail.db")
}

/// 附件存的是绝对路径，程序目录一旦被整体挪走/改名就对不上了。
/// 启动时扫一遍：路径不见了、但按 `attachments\<账号>\<uid>\<文件>` 在当前数据目录下找得到，就把路径改过来。
/// 全表 stat 一次，几千行也就几十毫秒。
pub fn heal_attachment_paths(conn: &rusqlite::Connection) -> usize {
    let home = home_dir();
    let rows: Vec<(i64, String)> = match conn.prepare("SELECT id, path FROM attachments") {
        Ok(mut st) => st
            .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))
            .and_then(|it| it.collect()),
        Err(_) => return 0,
    }
    .unwrap_or_default();
    let mut fixed = 0usize;
    for (id, p) in rows {
        if std::path::Path::new(&p).exists() {
            continue;
        }
        let tail = p.split(r"\attachments\").last().unwrap_or_default();
        if tail.is_empty() || tail == p {
            continue;
        }
        let cand = home
            .join("attachments")
            .join(tail.replace('\\', std::path::MAIN_SEPARATOR_STR));
        if cand.is_file()
            && conn
                .execute(
                    "UPDATE attachments SET path = ?1 WHERE id = ?2",
                    rusqlite::params![cand.to_string_lossy().to_string(), id],
                )
                .is_ok()
        {
            fixed += 1;
        }
    }
    fixed
}

/// 打开（必要时新建）本版的库
pub fn open_db() -> Result<rusqlite::Connection> {
    db::open(&db_path())
}


