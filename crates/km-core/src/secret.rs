//! 账户密码本地加密。
//!
//! Windows 走 DPAPI（`CryptProtectData`，绑当前 Windows 用户），存成 `dpapi:<base64>`
//! —— 跟普通版（PyQt6）`secret.py` 的格式一模一样，所以 RS版能直接读普通版的账号库，
//! 反过来也一样。其它平台退化成 `local:<base64>` 的混淆（只为不明文落盘）。
//!
//! 没有前缀的老数据当明文读（早期 RS版就是这么存的），下次写入自动升级成 dpapi。

use base64::engine::general_purpose::STANDARD as B64;
use base64::Engine;

const DPAPI: &str = "dpapi:";
const LOCAL: &str = "local:";

/// 明文 → 存库用的密文串
pub fn protect(plain: &str) -> String {
    if plain.is_empty() {
        return String::new();
    }
    if let Some(sealed) = dpapi(plain.as_bytes(), true) {
        return format!("{DPAPI}{}", B64.encode(sealed));
    }
    format!("{LOCAL}{}", B64.encode(xor(plain.as_bytes())))
}

/// 存库的密文串 → 明文。解不开就当空（不让一封坏数据把整个账号列表拖死）
pub fn reveal(token: &str) -> String {
    let token = token.trim();
    if token.is_empty() {
        return String::new();
    }
    if let Some(b64) = token.strip_prefix(DPAPI) {
        return match B64.decode(b64).ok().and_then(|raw| dpapi(&raw, false)) {
            Some(plain) => String::from_utf8_lossy(&plain).to_string(),
            None => String::new(),
        };
    }
    if let Some(b64) = token.strip_prefix(LOCAL) {
        return match B64.decode(b64) {
            Ok(raw) => String::from_utf8_lossy(&xor(&raw)).to_string(),
            Err(_) => String::new(),
        };
    }
    token.to_string()
}

/// 是不是「已经加密过的」串（迁移/升级时用得上）
pub fn is_sealed(token: &str) -> bool {
    let t = token.trim();
    t.starts_with(DPAPI) || t.starts_with(LOCAL)
}

// ------------------------------------------------------------------ xor 兜底

fn xor_key() -> [u8; 32] {
    // 与本机绑定的密钥：主机名 + 用户名 + 机器标识文件，取个够用的 32 字节
    let mut buf = String::new();
    for k in ["COMPUTERNAME", "USERNAME", "USERDOMAIN"] {
        if let Ok(v) = std::env::var(k) {
            buf.push_str(&v);
        }
        buf.push('\u{1f}');
    }
    let seed = if buf.is_empty() { "kikimail-rs".to_string() } else { buf };
    let mut key = [0u8; 32];
    let digest = sha_like(seed.as_bytes(), 32);
    key.copy_from_slice(&digest[..32]);
    key
}

fn xor(data: &[u8]) -> Vec<u8> {
    let key = xor_key();
    data.iter().enumerate().map(|(i, b)| b ^ key[i % key.len()]).collect()
}

/// 够用的伪散列（不引新依赖）：反复混 FNV-1a 与位移
fn sha_like(data: &[u8], n: usize) -> Vec<u8> {
    let mut out = Vec::with_capacity(n);
    let mut prev: u64 = 0xcbf2_9ce4_8422_2325;
    let mut round: u64 = 1;
    while out.len() < n {
        for &b in data {
            prev ^= b as u64;
            prev = prev.wrapping_mul(0x1000_0000_01b3);
        }
        prev ^= round.wrapping_mul(0x9e37_79b9_7f4a_7c15);
        prev = prev.rotate_left(17) ^ prev >> 13;
        out.extend_from_slice(&prev.to_le_bytes());
        round += 1;
    }
    out.truncate(n);
    out
}

// ------------------------------------------------------------------ DPAPI

#[cfg(windows)]
fn dpapi(data: &[u8], protect: bool) -> Option<Vec<u8>> {
    use windows_sys::Win32::Foundation::LocalFree;
    use windows_sys::Win32::Security::Cryptography::{
        CryptProtectData, CryptUnprotectData, CRYPTPROTECT_UI_FORBIDDEN, CRYPT_INTEGER_BLOB,
    };

    let mut input = data.to_vec();
    let in_blob = CRYPT_INTEGER_BLOB {
        cbData: input.len() as u32,
        pbData: input.as_mut_ptr(),
    };
    let mut out_blob = CRYPT_INTEGER_BLOB {
        cbData: 0,
        pbData: std::ptr::null_mut(),
    };
    let ok = unsafe {
        if protect {
            CryptProtectData(
                &in_blob,
                std::ptr::null(),
                std::ptr::null(),
                std::ptr::null(),
                std::ptr::null(),
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut out_blob,
            )
        } else {
            CryptUnprotectData(
                &in_blob,
                std::ptr::null_mut(),
                std::ptr::null(),
                std::ptr::null(),
                std::ptr::null(),
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut out_blob,
            )
        }
    };
    if ok == 0 || out_blob.pbData.is_null() {
        return None;
    }
    let sealed = unsafe { std::slice::from_raw_parts(out_blob.pbData, out_blob.cbData as usize) }.to_vec();
    unsafe {
        LocalFree(out_blob.pbData as *mut core::ffi::c_void);
    }
    Some(sealed)
}

#[cfg(not(windows))]
fn dpapi(_data: &[u8], _protect: bool) -> Option<Vec<u8>> {
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn roundtrip_keeps_plaintext() {
        let pw = "abcd efgh ijkl mnop";
        let sealed = protect(pw);
        assert!(sealed.starts_with(if cfg!(windows) { "dpapi:" } else { "local:" }));
        assert_eq!(reveal(&sealed), pw);
    }

    #[test]
    fn empty_stays_empty() {
        assert_eq!(protect(""), "");
        assert_eq!(reveal(""), "");
    }

    #[test]
    fn plain_legacy_value_is_read_as_is() {
        assert_eq!(reveal("plain-pass"), "plain-pass");
    }

    #[test]
    fn sealed_is_detected() {
        let sealed = protect("x");
        assert!(is_sealed(&sealed));
        assert!(!is_sealed("plain"));
    }

    #[test]
    fn broken_base64_does_not_panic() {
        assert_eq!(reveal("dpapi:@@@not-base64@@@"), "");
    }
}
