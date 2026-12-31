//! 开机自启：只动当前用户那一份注册表（HKCU 的 Run），不需要管理员权限。
//!
//! 跟普通版行为一致：勾上就写 `"<exe 全路径>"`，取消就删这一条。

/// HKCU 下的 Run 键
pub const RUN_KEY: &str = r"Software\Microsoft\Windows\CurrentVersion\Run";
/// 值名（跟 exe 名对上，方便用户在注册表里认出来）
pub const VALUE_NAME: &str = "KikiMail";
/// 转正改名前的旧值名：读到就顺手清掉，免得注册表里挂着两条自启
pub const LEGACY_VALUE_NAME: &str = "KikiMail-RS";

/// 打开 / 关掉开机自启。`exe` 传当前 exe 的绝对路径。
#[cfg(windows)]
pub fn set_enabled(on: bool, exe: &str) -> std::result::Result<(), String> {
    use winreg::enums::{HKEY_CURRENT_USER, KEY_SET_VALUE};

    let hkcu = winreg::RegKey::predef(HKEY_CURRENT_USER);
    let key = hkcu
        .open_subkey_with_flags(RUN_KEY, KEY_SET_VALUE)
        .map_err(|e| format!("打不开 Run 键：{e}"))?;
    // 老名字那条自启不管开还是关都先删掉：改名后它指向的还是旧 exe
    let _ = key.delete_value(LEGACY_VALUE_NAME);
    if on {
        let cmd = format!("\"{exe}\"");
        key.set_value(VALUE_NAME, &cmd)
            .map_err(|e| format!("写自启项失败：{e}"))
    } else {
        match key.delete_value(VALUE_NAME) {
            Ok(_) => Ok(()),
            // 本来就没有，当成已经关掉
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(()),
            Err(e) => Err(format!("删自启项失败：{e}")),
        }
    }
}

#[cfg(windows)]
pub fn is_enabled() -> bool {
    use winreg::enums::HKEY_CURRENT_USER;
    let hkcu = winreg::RegKey::predef(HKEY_CURRENT_USER);
    match hkcu.open_subkey(RUN_KEY) {
        Ok(k) => k.get_value::<String, _>(VALUE_NAME).is_ok()
            || k.get_value::<String, _>(LEGACY_VALUE_NAME).is_ok(),
        Err(_) => false,
    }
}

#[cfg(not(windows))]
pub fn set_enabled(_on: bool, _exe: &str) -> std::result::Result<(), String> {
    Ok(())
}

#[cfg(not(windows))]
pub fn is_enabled() -> bool {
    false
}
