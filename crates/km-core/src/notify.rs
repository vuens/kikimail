//! 通知策略：免打扰时段、只通知常用收件箱这些判断都放这里，
//! 命令层（main.rs）只负责「什么时候弹」，不重复写时间逻辑。

use chrono::{Local, Timelike};

/// `"22:00"` → 1320（分钟数）；写不对就返回 None
pub fn parse_hhmm(s: &str) -> Option<u32> {
    let s = s.trim();
    if s.is_empty() {
        return None;
    }
    let mut it = s.split([':', '：']);
    let h: u32 = it.next()?.trim().parse().ok()?;
    let m: u32 = match it.next() {
        Some(v) => v.trim().parse().ok()?,
        None => 0,
    };
    if h > 23 || m > 59 {
        return None;
    }
    Some(h * 60 + m)
}

/// 本地时间现在是当天的第几分钟
pub fn local_minutes() -> u32 {
    let now = Local::now();
    now.hour() * 60 + now.minute()
}

/// 现在是不是落在免打扰时段里（支持跨零点，比如 22:00 → 07:00）
pub fn in_quiet(from: &str, to: &str, now_minutes: u32) -> bool {
    let (f, t) = match (parse_hhmm(from), parse_hhmm(to)) {
        (Some(a), Some(b)) => (a, b),
        _ => return false,
    };
    if f == t {
        return false;
    }
    if f < t {
        now_minutes >= f && now_minutes < t
    } else {
        now_minutes >= f || now_minutes < t
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn 时间段贯穿零点也要算对() {
        assert!(in_quiet("22:00", "07:00", 23 * 60));   // 23:00 在里面
        assert!(in_quiet("22:00", "07:00", 6 * 60));    // 06:00 还在里面
        assert!(!in_quiet("22:00", "07:00", 12 * 60));  // 中午不在
        assert!(in_quiet("09:00", "18:00", 10 * 60));   // 白天区间
        assert!(!in_quiet("09:00", "18:00", 8 * 60));
    }

    #[test]
    fn 空串和瞎写都不算免打扰() {
        assert!(!in_quiet("", "", 0));
        assert_eq!(parse_hhmm("7:05"), Some(425));
        assert_eq!(parse_hhmm("25:00"), None);
    }
}
