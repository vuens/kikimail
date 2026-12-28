//! 启动 PIN 锁：只挡住「别人随手打开这个程序」这种情况。
//!
//! 库里只存 `sha256(salt + pin)` 和盐，不存明文；忘了 PIN 就把设置里的
//! `pin_hash` / `pin_salt` 删掉（说明文档里写了怎么删）。

use rusqlite::Connection;
use sha2::{Digest, Sha256};

use crate::db;
use crate::error::{Error, Result};

pub const HASH_KEY: &str = "pin_hash";
pub const SALT_KEY: &str = "pin_salt";
pub const FAIL_KEY: &str = "pin_fail";

fn hex(raw: &[u8]) -> String {
    raw.iter().map(|b| format!("{b:02x}")).collect()
}

fn hash(salt: &str, pin: &str) -> String {
    let mut h = Sha256::new();
    h.update(salt.as_bytes());
    h.update(b":");
    h.update(pin.as_bytes());
    hex(&h.finalize())
}

/// 已经设过 PIN 没有
pub fn enabled(conn: &Connection) -> bool {
    db::get_setting(conn, HASH_KEY)
        .ok()
        .flatten()
        .map(|v| !v.trim().is_empty())
        .unwrap_or(false)
}

/// 设 / 换 PIN（4–12 位数字或字母都行，太短的不收）
pub fn set(conn: &Connection, pin: &str) -> Result<()> {
    let pin = pin.trim();
    if pin.chars().count() < 4 || pin.chars().count() > 32 {
        return Err(Error::Config("PIN 要 4–32 个字符".into()));
    }
    // 盐每次重设都换新的，避免两个人用同一串 PIN 时哈希看起来一样
    let salt = hex(&rand_bytes(16));
    db::set_setting(conn, SALT_KEY, &salt)?;
    db::set_setting(conn, HASH_KEY, &hash(&salt, pin))?;
    db::set_setting(conn, FAIL_KEY, "0")?;
    Ok(())
}

/// 校验一次；错一次就把失败次数写进设置，界面据此提示
pub fn check(conn: &Connection, pin: &str) -> Result<bool> {
    let Some(hash_v) = db::get_setting(conn, HASH_KEY)? else {
        return Ok(true); // 没设就是不用锁
    };
    let salt = db::get_setting(conn, SALT_KEY)?.unwrap_or_default();
    let ok = hash(&salt, pin.trim()) == hash_v;
    if !ok {
        let n = db::get_setting(conn, FAIL_KEY)?
            .and_then(|v| v.parse::<i64>().ok())
            .unwrap_or(0);
        db::set_setting(conn, FAIL_KEY, &(n + 1).to_string())?;
    } else {
        db::set_setting(conn, FAIL_KEY, "0")?;
    }
    Ok(ok)
}

/// 取消 PIN（要带上旧 PIN 才能取消，不然谁都能关掉）
pub fn clear(conn: &Connection, pin: &str) -> Result<()> {
    if !check(conn, pin)? {
        return Err(Error::Config("PIN 不对".into()));
    }
    db::set_setting(conn, HASH_KEY, "")?;
    db::set_setting(conn, SALT_KEY, "")?;
    Ok(())
}

/// 随便来点随机字节：用系统时间 + 计数器凑，够当盐用（不需要密码学强度）
fn rand_bytes(n: usize) -> Vec<u8> {
    let mut out = Vec::with_capacity(n);
    let mut seed = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_nanos() as u64)
        .unwrap_or(0x9e3779b9);
    while out.len() < n {
        // xorshift64*：简单但不会在同一纳秒里出同样的盐
        seed ^= seed << 13;
        seed ^= seed >> 7;
        seed ^= seed << 17;
        out.extend_from_slice(&seed.to_le_bytes());
    }
    out.truncate(n);
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn mem() -> Connection {
        let conn = Connection::open_in_memory().unwrap();
        db::init(&conn).unwrap();
        conn
    }

    #[test]
    fn set_and_check() {
        let conn = mem();
        assert!(!enabled(&conn));
        assert!(check(&conn, "whatever").unwrap()); // 没设锁时什么都能过
        set(&conn, "1234").unwrap();
        assert!(enabled(&conn));
        assert!(check(&conn, "1234").unwrap());
        assert!(!check(&conn, "0000").unwrap());
        clear(&conn, "1234").unwrap();
        assert!(!enabled(&conn));
    }

    #[test]
    fn reject_short_pin() {
        let conn = mem();
        assert!(set(&conn, "12").is_err());
    }
}
