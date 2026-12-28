//! 正文导出：长截图（PNG）和 PDF。
//!
//! 不自己排版，借系统的 Edge/Chrome 无头模式渲染——正文本来就是 HTML，
//! 用浏览器排出来的样子和读信区看到的一致，还省得为表格/图片自己写布局。
//! 长截图的高度先按正文字数估、宁高不低，渲染完再把底部空白按像素裁掉。

use std::path::{Path, PathBuf};
use std::process::Command;

use crate::error::{Error, Result};
use crate::translate::html_to_text;

/// 找一个能用的 Chromium 内核浏览器
pub fn browser() -> Option<PathBuf> {
    if let Ok(p) = std::env::var("KIKIMAIL_BROWSER") {
        let p = PathBuf::from(p);
        if p.exists() {
            return Some(p);
        }
    }
    let mut cands: Vec<PathBuf> = Vec::new();
    for base in ["PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"] {
        if let Ok(dir) = std::env::var(base) {
            for sub in [
                r"Microsoft\Edge\Application\msedge.exe",
                r"Google\Chrome\Application\chrome.exe",
                r"Chromium\Application\chrome.exe",
            ] {
                cands.push(PathBuf::from(&dir).join(sub));
            }
        }
    }
    cands.push(PathBuf::from(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"));
    cands.push(PathBuf::from(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"));
    cands.into_iter().find(|p| p.exists())
}

fn wrap_html(html: &str, dark: bool) -> String {
    let (bg, fg) = if dark { ("#1b1f27", "#e6eaf2") } else { ("#ffffff", "#222222") };
    let body = if html.trim().is_empty() {
        format!("<pre style=\"white-space:pre-wrap\">{}</pre>", escape(html))
    } else if dark {
        // 暗色导出：跟阅读区一样先去掉邮件自带的浅色底，否则白底白字
        format!(
            r#"<style>
  .km-body, .km-body *:not(a):not(a *){{color:{fg} !important}}
  .km-body a, .km-body a *{{color:#6aa9ff !important}}
</style>{}"#,
            crate::darkmail::darken_html(html, "#3b4352")
        )
    } else {
        html.to_string()
    };
    format!(
        r#"<!doctype html><html><head><meta charset="utf-8">
<style>
  /* 邮件正文里常带 <body style="background:white">，内联样式会盖掉页面背景，
     所以这两个必须 !important（正文自己的 body 已被改成 transparent） */
  html, body{{margin:0;padding:0;background:{bg} !important;color:{fg}}}
  body{{font:14px/1.75 "Microsoft YaHei UI","Segoe UI",sans-serif;padding:28px 32px}}
  .km-wrap{{max-width:880px;margin:0 auto}}
  img{{max-width:100%}}
  table{{max-width:100%}}
  a{{color:#3b82f6}}
</style></head><body><div class="km-wrap">{body}</div></body></html>"#
    )
}

fn escape(s: &str) -> String {
    s.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;")
}

fn file_url(p: &Path) -> String {
    let s = p.to_string_lossy().replace('\\', "/");
    format!("file:///{}", s.trim_start_matches('/'))
}

/// 正文按字数估一个够高的画布（1200 宽时中文一行约 52 字、行高 26）
///
/// 宁可估高：高出来的部分是底色，最后会被裁掉；估低了正文会被窗口切掉，
/// 所以图片每张再额外补 260px，整体再留 40% 余量。
fn estimate_height(html: &str) -> u32 {
    let text = html_to_text(html);
    let chars = text.chars().count() as u32;
    let imgs = html.matches("<img").count() as u32;
    let lines = chars / 52 + text.lines().count() as u32 + 4;
    let raw = 160 + lines * 26 + imgs * 260;
    (raw + raw * 2 / 5).clamp(700, 30_000)
}

/// 长截图：渲染成整页 PNG，再把底部空白裁掉
pub fn long_image(markup: &str, dark: bool, out: &Path) -> Result<PathBuf> {
    let exe = browser().ok_or_else(|| {
        Error::Other("没找到 Edge/Chrome，长截图需要系统里有一个 Chromium 内核浏览器".into())
    })?;
    let tmp_html = std::env::temp_dir().join(format!("km-shot-{}.html", std::process::id()));
    std::fs::write(&tmp_html, wrap_html(markup, dark))?;

    let height = estimate_height(markup);
    let mut child = Command::new(&exe);
    child
        .arg("--headless=new")
        .arg("--disable-gpu")
        .arg("--hide-scrollbars")
        .arg("--no-first-run")
        .arg("--no-default-browser-check")
        .arg("--virtual-time-budget=5000")
        .arg(format!("--window-size=1200,{height}"))
        .arg(format!("--screenshot={}", out.to_string_lossy()))
        .arg(file_url(&tmp_html))
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::null());
    let status = child.status()?;
    let _ = std::fs::remove_file(&tmp_html);
    if !out.exists() {
        return Err(Error::Other(format!("浏览器没截出图（退出码 {}）", status.code().unwrap_or(-1))));
    }
    if !status.success() {
        // 图有了就先用，退出码不必卡死（Edge 常带一堆无关退出码）
        if !out.exists() {
            return Err(Error::Other("长截图失败".into()));
        }
    }
    let cropped = trim_bottom(out)?;
    Ok(cropped)
}

/// 把底部纯色空白裁掉，留 40px 余量
fn trim_bottom(path: &Path) -> Result<PathBuf> {
    let img = image::open(path).map_err(|e| Error::Other(format!("读不了截图：{e}")))?;
    let rgba = img.to_rgba8();
    let (w, h) = rgba.dimensions();
    let bg = *rgba.get_pixel(4, 4);
    let close = |p: &image::Rgba<u8>| -> bool {
        let d = |a: u8, b: u8| (a as i32 - b as i32).abs();
        d(p[0], bg[0]) + d(p[1], bg[1]) + d(p[2], bg[2]) < 18
    };
    let mut last = 0u32;
    let mut y = h;
    while y > 0 {
        y -= 1;
        let mut diff = 0;
        for x in (0..w).step_by(3) {
            if !close(rgba.get_pixel(x, y)) {
                diff += 1;
                if diff >= 3 {
                    break;
                }
            }
        }
        if diff >= 3 {
            last = y;
            break;
        }
    }
    let keep = (last + 40).min(h);
    if keep < 20 || keep >= h {
        return Ok(path.to_path_buf());
    }
    let cut = image::imageops::crop_imm(&rgba, 0, 0, w, keep).to_image();
    cut.save(path).map_err(|e| Error::Other(format!("裁图存不下：{e}")))?;
    Ok(path.to_path_buf())
}

/// 导出 PDF：正文原样排版，不要页眉页脚
pub fn pdf(markup: &str, dark: bool, out: &Path) -> Result<PathBuf> {
    let exe = browser().ok_or_else(|| {
        Error::Other("没找到 Edge/Chrome，导出 PDF 需要系统里有一个 Chromium 内核浏览器".into())
    })?;
    let tmp_html = std::env::temp_dir().join(format!("km-pdf-{}.html", std::process::id()));
    std::fs::write(&tmp_html, wrap_html(markup, dark))?;

    let status = Command::new(&exe)
        .arg("--headless=new")
        .arg("--disable-gpu")
        .arg("--no-first-run")
        .arg("--no-default-browser-check")
        .arg("--no-pdf-header-footer")
        .arg("--virtual-time-budget=5000")
        .arg(format!("--print-to-pdf={}", out.to_string_lossy()))
        .arg(file_url(&tmp_html))
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::null())
        .status()?;
    let _ = std::fs::remove_file(&tmp_html);
    if !out.exists() {
        return Err(Error::Other(format!("浏览器没生成 PDF（退出码 {}）", status.code().unwrap_or(-1))));
    }
    Ok(out.to_path_buf())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn 高度估算随字数长() {
        let small = estimate_height("<p>短</p>");
        let big = estimate_height(&format!("<p>{}</p>", "字".repeat(4000)));
        assert!(big > small);
        assert!(big <= 30_000);
    }

    #[test]
    fn 包装html带上主题底色() {
        assert!(wrap_html("<p>x</p>", true).contains("#1b1f27"));
        assert!(wrap_html("<p>x</p>", false).contains("#ffffff"));
    }

    #[test]
    fn file_url_是三斜杠() {
        let u = file_url(Path::new(r"C:\tmp\a.html"));
        assert_eq!(u, "file:///C:/tmp/a.html");
    }
}
