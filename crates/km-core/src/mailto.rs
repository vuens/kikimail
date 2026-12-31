//! 默认邮箱客户端（`mailto:` 协议）登记。
//!
//! Windows 上「默认邮件客户端」= 谁接管 `mailto:` 链接。这里全部写 HKCU
//! （普通用户权限就够，不用管理员）：
//!
//! 1. 注册协议程序 `KikiMail.mailto`，open 命令是 `"<exe>" --mailto "%1"`；
//! 2. 在 `Capabilities` 里声明能处理 mailto，并挂到 `RegisteredApplications`，
//!    这样「设置 → 应用 → 默认应用」里能看见本程序；
//! 3. 把自己的 open 命令写进 `mailto` 协议本身，写之前把系统原来的命令备份一份，
//!    取消时原样还回去。
//!
//! 早期 RS 版用的是 `KikiMailRS.mailto` / `Software\KikiMailRS`，转正后统一成
//! `KikiMail`；登记和撤销时都顺手清掉老键，注册表里不留重复的一份。
//!
//! 默认不登记：只有用户在设置里勾了才动注册表。

use anyhow::{Context, Result};
use percent_encoding::percent_decode_str;

pub const PROG_ID: &str = "KikiMail.mailto";
const PROG_KEY: &str = r"Software\Classes\KikiMail.mailto";
const MAILTO_KEY: &str = r"Software\Classes\mailto\shell\open\command";
const CAP_KEY: &str = r"Software\KikiMail\Capabilities";
const CAP_URL_KEY: &str = r"Software\KikiMail\Capabilities\UrlAssociations";
const BACKUP_KEY: &str = r"Software\KikiMail";
const BACKUP_VALUE: &str = "mailto_prev_command";
const REG_APPS: &str = r"Software\RegisteredApplications";
const REG_VALUE: &str = "KikiMail";
const APP_NAME: &str = "KikiMail 奇奇邮";

/// 改名前的旧 ProgId / 旧键，登记与撤销时清掉
const LEGACY_PROG_ID: &str = "KikiMailRS.mailto";
const LEGACY_PROG_KEY: &str = r"Software\Classes\KikiMailRS.mailto";
const LEGACY_ROOT: &str = r"Software\KikiMailRS";
const LEGACY_REG_VALUE: &str = "KikiMailRS";

/// 写进注册表的命令行。
pub fn command_line(exe: &str) -> String {
    format!("\"{exe}\" --mailto \"%1\"")
}

fn exe_name(exe: &str) -> String {
    std::path::Path::new(exe)
        .file_name()
        .map(|s| s.to_string_lossy().to_string())
        .unwrap_or_else(|| exe.to_string())
}

fn read_value(path: &str, name: &str) -> Option<String> {
    use winreg::enums::HKEY_CURRENT_USER;
    use winreg::RegKey;

    let key = RegKey::predef(HKEY_CURRENT_USER).open_subkey(path).ok()?;
    key.get_value::<String, _>(name).ok()
}

fn write_value(path: &str, name: &str, value: &str) -> Result<()> {
    use winreg::enums::HKEY_CURRENT_USER;
    use winreg::RegKey;

    let hk = RegKey::predef(HKEY_CURRENT_USER);
    let (key, _) = hk
        .create_subkey(path)
        .with_context(|| format!("建注册表项失败：{path}"))?;
    key.set_value(name, &value.to_string())
        .with_context(|| format!("写注册表值失败：{path}\\{name}"))?;
    Ok(())
}

fn drop_value(path: &str, name: &str) -> Result<()> {
    use winreg::enums::HKEY_CURRENT_USER;
    use winreg::RegKey;

    let hk = RegKey::predef(HKEY_CURRENT_USER);
    if let Ok(key) = hk.open_subkey_with_flags(path, winreg::enums::KEY_ALL_ACCESS) {
        let _ = key.delete_value(name);
    }
    Ok(())
}

fn drop_tree(path: &str) -> Result<()> {
    use winreg::enums::HKEY_CURRENT_USER;
    use winreg::RegKey;

    let hk = RegKey::predef(HKEY_CURRENT_USER);
    let _ = hk.delete_subkey_all(path);
    Ok(())
}

/// 现在是不是本程序在接管 mailto。
pub fn enabled(exe: &str) -> bool {
    match read_value(MAILTO_KEY, "") {
        Some(v) => {
            let low = v.to_lowercase();
            low.contains(&exe_name(exe).to_lowercase()) && low.contains("--mailto")
        }
        None => false,
    }
}

/// 登记 / 撤销的结果。
#[derive(Debug, Clone, Default)]
pub struct ApplyResult {
    /// 还需要用户去「设置 → 默认应用」里点一下（Windows 上有别的程序占着邮件默认）
    pub needs_confirm: bool,
    /// 现在系统认定的默认邮件程序（ProgId 或可执行文件），给提示文案用
    pub current: String,
}

/// Windows 里「邮件」的默认应用记在 UserChoice 上，优先级高于协议键。
/// 拿它的 ProgId；没有就返回 None（这时写协议键就直接生效）。
pub fn user_choice() -> Option<String> {
    read_value(
        r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\mailto\UserChoice",
        "ProgId",
    )
}

/// 撤销时的 ProgId 判断：mailto 命令里是不是本程序写的
fn ours(cmd: &str) -> bool {
    let low = cmd.to_lowercase();
    low.contains("--mailto") && (low.contains("kikimail.exe") || low.contains("kikimail-rs"))
}

/// 登记 / 撤销。返回 Err 时调用方把消息显示给用户。
pub fn apply(exe: &str, on: bool) -> Result<ApplyResult> {
    if on {
        clear_legacy();
        register(exe)?;
        // UserChoice 指向别的邮件客户端时，协议键会被它盖住，得让用户去设置里确认
        let choice = user_choice().unwrap_or_default();
        let ours_choice = choice.eq_ignore_ascii_case(PROG_ID)
            || choice.eq_ignore_ascii_case(LEGACY_PROG_ID);
        Ok(ApplyResult {
            needs_confirm: !choice.is_empty() && !ours_choice,
            current: choice,
        })
    } else {
        unregister()?;
        Ok(ApplyResult::default())
    }
}

/// 把改名前的 ProgId / Capabilities / RegisteredApplications 那几条清掉。
fn clear_legacy() {
    let _ = drop_value(REG_APPS, LEGACY_REG_VALUE);
    let _ = drop_tree(LEGACY_ROOT);
    let _ = drop_tree(LEGACY_PROG_KEY);
}

fn register(exe: &str) -> Result<()> {
    let cmd = command_line(exe);
    let icon = format!("\"{exe}\",0");
    // 1) 协议程序本体
    write_value(PROG_KEY, "", &format!("URL:{PROG_ID} 协议"))?;
    write_value(PROG_KEY, "URL Protocol", "")?;
    write_value(PROG_KEY, "FriendlyTypeName", APP_NAME)?;
    write_value(&format!("{PROG_KEY}\\DefaultIcon"), "", &icon)?;
    write_value(&format!("{PROG_KEY}\\shell\\open\\command"), "", &cmd)?;
    // 2) 让「设置 → 默认应用」认识本程序
    write_value(CAP_KEY, "ApplicationName", APP_NAME)?;
    write_value(CAP_KEY, "ApplicationDescription", "收发邮件、处理 mailto 链接")?;
    write_value(CAP_KEY, "ApplicationIcon", &icon)?;
    write_value(CAP_URL_KEY, "mailto", PROG_ID)?;
    write_value(REG_APPS, REG_VALUE, CAP_KEY)?;
    // 3) 接管 mailto：先把系统原来的命令留一份，取消时还回去
    let prev = read_value(MAILTO_KEY, "");
    if let Some(prev) = prev {
        if !enabled(exe) {
            write_value(BACKUP_KEY, BACKUP_VALUE, &prev)?;
        }
    }
    write_value(MAILTO_KEY, "", &cmd)?;
    Ok(())
}

fn unregister() -> Result<()> {
    drop_value(REG_APPS, REG_VALUE)?;
    drop_tree(CAP_KEY)?;
    drop_tree(PROG_KEY)?;
    clear_legacy();
    // 只有还是本程序在接管时才动 mailto，别把别人的命令冲掉
    if let Some(cur) = read_value(MAILTO_KEY, "") {
        if ours(&cur) {
            match read_value(BACKUP_KEY, BACKUP_VALUE) {
                Some(prev) if !prev.trim().is_empty() => write_value(MAILTO_KEY, "", &prev)?,
                _ => drop_tree(r"Software\Classes\mailto\shell\open\command")?,
            }
        }
    }
    drop_value(BACKUP_KEY, BACKUP_VALUE)?;
    Ok(())
}

/// `mailto:` 链接拆出来的字段。
#[derive(Debug, Default, Clone)]
pub struct Draft {
    pub to: String,
    pub cc: String,
    pub subject: String,
    pub body: String,
}

/// 把 `mailto:a@b.com,c@d.com?subject=xx&body=yy` 拆成写信窗口要的字段。
pub fn parse(uri: &str) -> Draft {
    let text = uri.trim();
    let text = if text.to_lowercase().starts_with("mailto:") {
        &text[7..]
    } else {
        text
    };
    let (head, query) = match text.split_once('?') {
        Some((h, q)) => (h, q),
        None => (text, ""),
    };
    let to: Vec<String> = head
        .split(',')
        .map(|a| percent_decode_str(a.trim()).decode_utf8_lossy().to_string())
        .filter(|a| !a.is_empty())
        .collect();
    let mut draft = Draft {
        to: to.join(", "),
        ..Default::default()
    };
    for pair in query.split('&').filter(|p| !p.is_empty()) {
        let (k, v) = match pair.split_once('=') {
            Some((k, v)) => (k, v),
            None => (pair, ""),
        };
        let val = percent_decode_str(&v.replace('+', " ")).decode_utf8_lossy().to_string();
        match k.to_lowercase().as_str() {
            "cc" if draft.cc.is_empty() => draft.cc = val,
            "subject" if draft.subject.is_empty() => draft.subject = val,
            "body" if draft.body.is_empty() => draft.body = val,
            _ => {}
        }
    }
    draft
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parse_full_uri() {
        let d = parse("mailto:a@b.com,c@d.com?subject=%E4%BD%A0%E5%A5%BD&cc=x@y.com&body=hi%0Athere");
        assert_eq!(d.to, "a@b.com, c@d.com");
        assert_eq!(d.cc, "x@y.com");
        assert_eq!(d.subject, "你好");
        assert_eq!(d.body, "hi\nthere");
    }

    #[test]
    fn command_line_quotes() {
        assert_eq!(
            command_line(r"D:\Soft\KikiMail.exe"),
            "\"D:\\Soft\\KikiMail.exe\" --mailto \"%1\""
        );
    }
}
