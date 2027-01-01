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

pub mod autostart;
pub mod autoact;
pub mod backup;
pub mod codes;
pub mod darkmail;
pub mod db;
pub mod eml;
pub mod error;
pub mod folders;
pub mod idle;
pub mod imap;
pub mod mailto;
pub mod mime;
pub mod model;
pub mod notify;
pub mod oauth;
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

/// 数据目录：`KIKIMAIL_HOME` → `%APPDATA%\KikiMail`
///
/// 早期 RS 版叫 `KikiMail-RS`，目录也是 `%APPDATA%\KikiMail-RS`；转正改名后统一叫
/// `KikiMail`，第一次启动时把旧目录整个搬过来，账号 / 邮件 / 设置都不用重新配。
/// （Python 老版用的是 `%LOCALAPPDATA%\KikiMail`，跟这里不冲突。）
pub fn home_dir() -> PathBuf {
    if let Ok(v) = std::env::var("KIKIMAIL_HOME").or_else(|_| std::env::var("KIKIMAIL_RS_HOME")) {
        if !v.trim().is_empty() {
            return PathBuf::from(v);
        }
    }
    let base = std::env::var("APPDATA").unwrap_or_else(|_| ".".into());
    let new = PathBuf::from(&base).join("KikiMail");
    let old = PathBuf::from(&base).join("KikiMail-RS");
    if old.is_dir() && !new.join("mail.db").exists() {
        let _ = copy_dir(&old, &new);
    }
    new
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
    home_dir().join("mail.db")
}

/// 打开（必要时新建）本版的库
pub fn open_db() -> Result<rusqlite::Connection> {
    db::open(&db_path())
}


