//! 正文里 `cid:xxx` 内嵌图片（附件里的图）→ 可以塞进 iframe 的 data URL。
//!
//! 营销邮件几乎都这么写：正文 `<img src="cid:image6b37...">`，真图放在 MIME 的
//! 图片 part 里（存成本程序的附件）。iframe 里没法直接读 `cid:`，于是整封邮件
//! 只剩几个裂图。这里把图片附件的字节读出来编成 `data:image/png;base64,...`，
//! 前端按 cid 出现顺序替换即可。

use anyhow::Result;
use base64::Engine as _;
use rusqlite::{params, Connection};
use serde::Serialize;

/// 一张内嵌图片：附件 id + 名字 + 可直接当 src 的 data URL
#[derive(Debug, Clone, Serialize)]
pub struct InlineImage {
    pub id: i64,
    pub name: String,
    pub data_url: String,
}

/// 单张图最大读这么多字节，再大的（几 MB 的照片）也不塞进正文，
/// 否则一封邮件几 MB base64 会让 iframe 卡住
const MAX_IMG_BYTES: u64 = 12 * 1024 * 1024;

/// 按扩展名认图片类型（附件表里 ctype 常写错，比如 png 记成 image/jpeg）
fn mime_of_name(name: &str) -> Option<&'static str> {
    let low = name.to_ascii_lowercase();
    let ext = low.rsplit('.').next().unwrap_or("");
    Some(match ext {
        "png" => "image/png",
        "jpg" | "jpeg" => "image/jpeg",
        "gif" => "image/gif",
        "webp" => "image/webp",
        "bmp" => "image/bmp",
        "svg" => "image/svg+xml",
        "ico" => "image/x-icon",
        "avif" => "image/avif",
        _ => return None,
    })
}

fn is_image(name: &str, ctype: &str) -> bool {
    mime_of_name(name).is_some() || ctype.to_ascii_lowercase().starts_with("image/")
}

/// 这封邮件里能当内嵌图的附件，按附件顺序返回（正文 <img> 的出现顺序基本一致）
pub fn inline_images(conn: &Connection, message_id: i64) -> Result<Vec<InlineImage>> {
    let mut stmt = conn.prepare(
        "SELECT id, name, ctype, path FROM attachments WHERE message_id=?1 ORDER BY id",
    )?;
    let rows = stmt.query_map(params![message_id], |r| {
        Ok((
            r.get::<_, i64>(0)?,
            r.get::<_, String>(1)?,
            r.get::<_, String>(2)?,
            r.get::<_, String>(3)?,
        ))
    })?;
    let mut out = Vec::new();
    for row in rows {
        let (id, name, ctype, path) = row?;
        if path.trim().is_empty() || !is_image(&name, &ctype) {
            continue;
        }
        // 按扩展名给类型；扩展名认不出时才用附件表里的 ctype
        let mime = match mime_of_name(&name) {
            Some(m) => m.to_string(),
            None => {
                let c = ctype.to_ascii_lowercase();
                if c.is_empty() { "image/png".to_string() } else { c }
            }
        };
        let meta = match std::fs::metadata(&path) {
            Ok(m) => m,
            Err(_) => continue, // 文件被删了 / 路径没了：跳过，别让整封邮件打不开
        };
        if meta.len() == 0 || meta.len() > MAX_IMG_BYTES {
            continue;
        }
        let bytes = match std::fs::read(&path) {
            Ok(b) => b,
            Err(_) => continue,
        };
        let b64 = base64::engine::general_purpose::STANDARD.encode(&bytes);
        out.push(InlineImage {
            id,
            name,
            data_url: format!("data:{mime};base64,{b64}"),
        });
    }
    Ok(out)
}
