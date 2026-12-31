//! 备份与恢复：一个 zip 里装「库 + 附件 + 设置」，可以本地存一份、也可以丢到 WebDAV。
//!
//! 只备份**数据**，不备份账号密码（密码是 DPAPI 密文，换机器没用还敏感）。
//! 恢复时会先把现有库改名留底，出问题还能手动退回去。

use std::io::{Read, Write};
use std::path::{Path, PathBuf};

use crate::error::{Error, Result};

/// 备份里一定有的成员
const DB_NAME: &str = "mail.db";
const INFO_NAME: &str = "backup.json";

#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
pub struct BackupInfo {
    pub app: String,
    pub version: String,
    pub created: i64,
    pub schema: i64,
    pub messages: i64,
    pub accounts: i64,
    pub attachments: i64,
}

fn auto_name(ts: i64) -> String {
    let dt = chrono::DateTime::from_timestamp(ts, 0)
        .unwrap_or_else(|| chrono::DateTime::from_timestamp(0, 0).unwrap())
        .with_timezone(&chrono::Local);
    format!("KikiMail-{}.zip", dt.format("%Y%m%d-%H%M%S"))
}

/// 统计一下库里有多少东西，写进 backup.json 方便恢复前确认
fn count_of(conn: &rusqlite::Connection, sql: &str) -> i64 {
    conn.query_row(sql, [], |r| r.get(0)).unwrap_or(0)
}

/// 往 zip 里塞一个磁盘文件（分块读，大附件不吃内存）
fn add_file<W: Write + std::io::Seek>(
    zip: &mut zip::ZipWriter<W>,
    name: &str,
    path: &Path,
    opts: zip::write::SimpleFileOptions,
) -> Result<()> {
    let mut f = std::fs::File::open(path).map_err(|e| Error::Other(format!("读 {name} 失败：{e}")))?;
    zip.start_file(name.to_string(), opts)
        .map_err(|e| Error::Other(format!("写 {name} 失败：{e}")))?;
    let mut buf = vec![0u8; 256 * 1024];
    loop {
        let n = f.read(&mut buf).map_err(|e| Error::Other(e.to_string()))?;
        if n == 0 {
            break;
        }
        zip.write_all(&buf[..n]).map_err(|e| Error::Other(e.to_string()))?;
    }
    Ok(())
}

/// 打一个备份到 `dest`。`home` 是附件所在的家目录。
pub fn export(
    conn: &rusqlite::Connection,
    home: &Path,
    dest: &Path,
    version: &str,
) -> Result<PathBuf> {
    let now = chrono::Utc::now().timestamp();
    let tmp_db = home.join(format!(".backup-{now}.db"));
    // 用 SQLite 自己的 VACUUM INTO：拷出来的是干净的、完整的一份，不怕写一半
    conn.execute(
        "VACUUM INTO ?1",
        rusqlite::params![tmp_db.to_string_lossy().to_string()],
    )
    .map_err(|e| Error::Other(format!("导出数据库失败：{e}")))?;

    let info = BackupInfo {
        app: "KikiMail".into(),
        version: version.to_string(),
        created: now,
        schema: crate::db::SCHEMA_VERSION,
        messages: count_of(conn, "SELECT COUNT(1) FROM messages"),
        accounts: count_of(conn, "SELECT COUNT(1) FROM accounts"),
        attachments: count_of(conn, "SELECT COUNT(1) FROM attachments"),
    };

    let file = std::fs::File::create(dest).map_err(|e| Error::Other(format!("建备份文件失败：{e}")))?;
    let mut zip = zip::ZipWriter::new(file);
    let opts = zip::write::SimpleFileOptions::default()
        .compression_method(zip::CompressionMethod::Deflated);

    add_file(&mut zip, DB_NAME, &tmp_db, opts)?;
    let info_json = serde_json::to_string_pretty(&info).unwrap_or_else(|_| "{}".into());
    zip.start_file(INFO_NAME, opts).map_err(|e| Error::Other(e.to_string()))?;
    zip.write_all(info_json.as_bytes()).map_err(|e| Error::Other(e.to_string()))?;

    // 附件目录整棵树塞进去；文件多但都是小文件，Deflated 之后能压不少
    let att_root = home.join("attachments");
    if att_root.is_dir() {
        let mut stack = vec![att_root.clone()];
        while let Some(dir) = stack.pop() {
            let Ok(rd) = std::fs::read_dir(&dir) else { continue };
            for ent in rd.flatten() {
                let p = ent.path();
                if p.is_dir() {
                    stack.push(p);
                } else if let Ok(rel) = p.strip_prefix(home) {
                    let name = format!("attachments/{}", rel.to_string_lossy().replace('\\', "/"));
                    add_file(&mut zip, &name, &p, opts)?;
                }
            }
        }
    }

    zip.finish().map_err(|e| Error::Other(format!("收尾失败：{e}")))?;
    let _ = std::fs::remove_file(&tmp_db);
    Ok(dest.to_path_buf())
}

/// 备份文件里到底有什么（恢复前给用户看一句）
pub fn peek(src: &Path) -> Result<BackupInfo> {
    let file = std::fs::File::open(src).map_err(|e| Error::Other(format!("打不开备份：{e}")))?;
    let mut zip = zip::ZipArchive::new(file).map_err(|e| Error::Other(format!("不是 zip：{e}")))?;
    let mut s = String::new();
    zip.by_name(INFO_NAME)
        .map_err(|_| Error::Other("这不是奇奇邮的备份（缺 backup.json）".into()))?
        .read_to_string(&mut s)
        .map_err(|e| Error::Other(e.to_string()))?;
    serde_json::from_str(&s).map_err(|e| Error::Other(format!("backup.json 坏了：{e}")))
}

/// 恢复：先把现有库改名留底，再把备份里的库和附件铺回来。
/// 调用方要保证这之前已经关掉数据库连接。
pub fn restore(src: &Path, home: &Path) -> Result<String> {
    let info = peek(src)?;
    if info.app != "KikiMail" && info.app != "KikiMail-RS" {   // 旧备份也认
        return Err(Error::Config("这个备份不是 RS 版打的".into()));
    }
    let file = std::fs::File::open(src).map_err(|e| Error::Other(format!("打不开备份：{e}")))?;
    let mut zip = zip::ZipArchive::new(file).map_err(|e| Error::Other(format!("不是 zip：{e}")))?;

    let stamp = chrono::Local::now().format("%Y%m%d-%H%M%S").to_string();
    let live = home.join(DB_NAME);
    if live.exists() {
        let keep = home.join(format!("mail.before-restore-{stamp}.db"));
        std::fs::rename(&live, &keep).map_err(|e| Error::Other(format!("旧库改名失败：{e}")))?;
    }

    // 解压：数据库铺到 home，附件按原路径铺回
    for i in 0..zip.len() {
        let mut f = zip.by_index(i).map_err(|e| Error::Other(e.to_string()))?;
        let name = f.name().to_string();
        if name.ends_with('/') {
            continue;
        }
        let target = if name == DB_NAME {
            home.join(DB_NAME)
        } else if name.starts_with("attachments/") {
            home.join(name.replace('/', std::path::MAIN_SEPARATOR_STR))
        } else {
            continue; // backup.json 之类不落盘
        };
        if let Some(parent) = target.parent() {
            let _ = std::fs::create_dir_all(parent);
        }
        let mut out = std::fs::File::create(&target).map_err(|e| Error::Other(format!("写 {target:?} 失败：{e}")))?;
        std::io::copy(&mut f, &mut out).map_err(|e| Error::Other(e.to_string()))?;
    }
    Ok(format!(
        "已恢复 {} 封邮件、{} 个附件（备份打于 {}）",
        info.messages,
        info.attachments,
        chrono::DateTime::from_timestamp(info.created, 0)
            .map(|d| d.with_timezone(&chrono::Local).format("%Y-%m-%d %H:%M").to_string())
            .unwrap_or_default()
    ))
}

/// 自动备份：目录里只留最近 `keep` 个 `KikiMail-*.zip`（改名前的 `KikiMail-RS-*.zip` 也算在内）
pub fn prune_dir(dir: &Path, keep: usize) -> Result<Vec<String>> {
    let Ok(rd) = std::fs::read_dir(dir) else { return Ok(Vec::new()) };
    let mut found: Vec<(std::time::SystemTime, PathBuf)> = Vec::new();
    for ent in rd.flatten() {
        let p = ent.path();
        let name = p.file_name().map(|s| s.to_string_lossy().to_string()).unwrap_or_default();
        if (name.starts_with("KikiMail-") || name.starts_with("KikiMail-RS-")) && name.ends_with(".zip") {
            let t = ent.metadata().and_then(|m| m.modified()).unwrap_or(std::time::UNIX_EPOCH);
            found.push((t, p));
        }
    }
    found.sort_by(|a, b| b.0.cmp(&a.0));
    let mut removed = Vec::new();
    for (_, p) in found.into_iter().skip(keep) {
        if std::fs::remove_file(&p).is_ok() {
            removed.push(p.file_name().unwrap_or_default().to_string_lossy().to_string());
        }
    }
    Ok(removed)
}

/// 打备份常用的名字：KikiMail-20260101-120000.zip
pub fn default_name(ts: i64) -> String {
    auto_name(ts)
}
