//! 文件夹角色与中文显示名。
//!
//! 规则来自 Python 版 `netmail.detect_role / folder_display`：先看服务器给的
//! special-use 属性，再看名字里的关键词，最后才当成自建文件夹。

/// 服务器给出的属性（转成字符串再判断，免得跟着 async-imap 的枚举变体名到处改）
pub fn role_for(name: &str, attrs_debug: &str) -> String {
    let n = name.to_ascii_lowercase();
    let a = attrs_debug.to_ascii_lowercase();

    // 1) special-use 属性最可信
    if a.contains("sent") {
        return "sent".into();
    }
    if a.contains("drafts") {
        return "drafts".into();
    }
    if a.contains("trash") {
        return "trash".into();
    }
    if a.contains("junk") {
        return "junk".into();
    }
    if a.contains("archive") {
        return "archive".into();
    }
    if a.contains("flagged") {
        return "starred".into();
    }
    if a.contains("all") {
        return "all".into();
    }

    // 2) 名字里的关键词（中文 / 英文都认）
    let hit = |keys: &[&str]| keys.iter().any(|k| n.contains(k));
    if n == "inbox" || hit(&["收件箱", "inbox"]) {
        "inbox".into()
    } else if hit(&["已发送", "sent"]) {
        "sent".into()
    } else if hit(&["草稿", "draft"]) {
        "drafts".into()
    } else if hit(&["已删除", "删除邮件", "trash", "deleted"]) {
        "trash".into()
    } else if hit(&["垃圾", "junk", "spam"]) {
        "junk".into()
    } else if hit(&["已加星标", "星标", "starred"]) {
        "starred".into()
    } else if hit(&["归档", "archive"]) {
        "archive".into()
    } else if hit(&["所有邮件", "全部邮件", "all mail"]) {
        "all".into()
    } else {
        "custom".into()
    }
}

/// 侧栏上显示的中文名；自建文件夹就用服务器名字的最后一段
pub fn display_for(name: &str, role: &str) -> String {
    match role {
        "inbox" => "收件箱".into(),
        "sent" => "已发送".into(),
        "drafts" => "草稿箱".into(),
        "trash" => "已删除".into(),
        "junk" => "垃圾邮件".into(),
        "starred" => "已加星标".into(),
        "archive" => "归档".into(),
        "all" => "所有邮件".into(),
        _ => {
            let last = name.rsplit('/').next().unwrap_or(name);
            last.rsplit('.').next().unwrap_or(last).to_string()
        }
    }
}

/// Gmail 的 `[Gmail]` 这种纯容器（自己没邮件、只装子文件夹）不显示
pub fn is_container(name: &str, attrs_debug: &str) -> bool {
    let a = attrs_debug.to_ascii_lowercase();
    (a.contains("noselect") || a.contains("haschildren")) && !name.is_empty()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn 角色靠属性和名字都能认() {
        assert_eq!(role_for("[Gmail]/Sent Mail", "NoSelect"), "sent");
        assert_eq!(role_for("已删除邮件", ""), "trash");
        assert_eq!(role_for("INBOX", ""), "inbox");
        assert_eq!(role_for("我的项目", ""), "custom");
    }

    #[test]
    fn 自建文件夹显示名取最后一段() {
        assert_eq!(display_for("INBOX/项目/割接", "custom"), "割接");
        assert_eq!(display_for("INBOX", "inbox"), "收件箱");
    }
}
