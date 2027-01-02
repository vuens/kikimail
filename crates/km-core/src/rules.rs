//! 邮件过滤规则引擎。
//!
//! 规则 = 一组条件 + 一组动作，跟 Python 版 `kikimail/rules.py` 的口径一致：
//! 条件字段 from/to/subject/snippet/account/has_attachment/size，动作
//! mark_read/mark_unread/star/unstar/label/move/junk/delete/notify，
//! 再加一个 skip 表示「命中后不再往下匹配」。

use rusqlite::{params, Connection};
use serde::{Deserialize, Serialize};

use crate::db::{self, RuleRow};
use crate::error::Result;

pub const FIELDS: [(&str, &str); 7] = [
    ("from", "发件人"),
    ("to", "收件人"),
    ("subject", "主题"),
    ("snippet", "正文摘要"),
    ("account", "收件账号"),
    ("has_attachment", "带附件"),
    ("size", "大小(KB)"),
];

pub const OPS: [(&str, &str); 8] = [
    ("contains", "包含"),
    ("not_contains", "不包含"),
    ("equals", "等于"),
    ("startswith", "开头是"),
    ("endswith", "结尾是"),
    ("regex", "正则匹配"),
    ("gt", "大于"),
    ("lt", "小于"),
];

pub const ACTIONS: [(&str, &str); 10] = [
    ("mark_read", "标为已读"),
    ("mark_unread", "标为未读"),
    ("star", "加星标"),
    ("unstar", "取消星标"),
    ("label", "加标签"),
    ("move", "移动到文件夹"),
    ("junk", "标记为垃圾邮件"),
    ("delete", "删除"),
    ("notify", "弹出提醒"),
    ("skip", "停止后续规则"),
];

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct Cond {
    #[serde(default)]
    pub field: String,
    #[serde(default)]
    pub op: String,
    #[serde(default)]
    pub value: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct Action {
    /// JSON 里叫 type，这里用 kind 接（type 是 Rust 关键字）
    #[serde(rename = "type", default)]
    pub kind: String,
    #[serde(default)]
    pub value: String,
}

/// 一条规则里匹配要用到的邮件字段
struct Facts {
    from: String,
    to: String,
    subject: String,
    snippet: String,
    body_text: String,
    account: String,
    has_attachment: bool,
    size_kb: f64,
    account_id: i64,
}

fn facts(conn: &Connection, msg_id: i64) -> Result<Option<Facts>> {
    use rusqlite::OptionalExtension;
    let row = conn
        .query_row(
            "SELECT COALESCE(m.from_name,''), COALESCE(m.from_addr,''), COALESCE(m.to_addrs,''),
                    COALESCE(m.subject,''), COALESCE(m.snippet,''), COALESCE(m.body_text,''),
                    COALESCE(a.email,''), COALESCE(m.has_attachment,0), COALESCE(m.size,0),
                    m.account_id
               FROM messages m LEFT JOIN accounts a ON a.id = m.account_id WHERE m.id=?1",
            params![msg_id],
            |r| {
                Ok(Facts {
                    from: format!("{} <{}>", r.get::<_, String>(0)?, r.get::<_, String>(1)?),
                    to: r.get(2)?,
                    subject: r.get(3)?,
                    snippet: r.get(4)?,
                    body_text: r.get(5)?,
                    account: r.get(6)?,
                    has_attachment: r.get::<_, i64>(7)? != 0,
                    size_kb: r.get::<_, i64>(8)? as f64 / 1024.0,
                    account_id: r.get(9)?,
                })
            },
        )
        .optional()?;
    Ok(row)
}

fn field_value(f: &Facts, field: &str) -> String {
    match field {
        "from" => f.from.clone(),
        "to" => f.to.clone(),
        "subject" => f.subject.clone(),
        "snippet" => format!("{}\n{}", f.snippet, f.body_text),
        "account" => f.account.clone(),
        "has_attachment" => {
            if f.has_attachment {
                "1".into()
            } else {
                "0".into()
            }
        }
        "size" => format!("{:.1}", f.size_kb),
        _ => String::new(),
    }
}

fn truthy(v: &str) -> bool {
    matches!(v.trim().to_lowercase().as_str(), "1" | "true" | "yes" | "是" | "有")
}

pub fn match_condition(f: &Facts, c: &Cond) -> bool {
    let field = if c.field.is_empty() { "subject" } else { c.field.as_str() };
    let op = if c.op.is_empty() { "contains" } else { c.op.as_str() };
    let value = c.value.as_str();

    if field == "has_attachment" {
        let want = truthy(value);
        return if want { f.has_attachment } else { !f.has_attachment };
    }
    if field == "size" {
        let Ok(target) = value.trim().parse::<f64>() else { return false };
        return if op == "gt" { f.size_kb > target } else { f.size_kb < target };
    }

    let actual = field_value(f, field);
    let a = actual.to_lowercase();
    let v = value.to_lowercase();
    match op {
        "contains" => a.contains(&v),
        "not_contains" => !a.contains(&v),
        "equals" => a == v,
        "startswith" => a.starts_with(&v),
        "endswith" => a.ends_with(&v),
        "gt" | "lt" => false,
        "regex" => match regex::Regex::new(value) {
            Ok(re) => re.is_match(&actual),
            Err(_) => false,
        },
        _ => false,
    }
}

fn match_rule(f: &Facts, rule: &RuleRow) -> bool {
    let conds: Vec<Cond> = serde_json::from_str(&rule.conditions).unwrap_or_default();
    if conds.is_empty() {
        return false;
    }
    if rule.match_all {
        conds.iter().all(|c| match_condition(f, c))
    } else {
        conds.iter().any(|c| match_condition(f, c))
    }
}

fn add_label(conn: &Connection, msg_id: i64, label: &str) -> Result<()> {
    let cur: String = conn.query_row(
        "SELECT COALESCE(labels,'') FROM messages WHERE id=?1",
        params![msg_id],
        |r| r.get(0),
    )?;
    let mut list: Vec<String> =
        cur.split(',').map(|s| s.trim().to_string()).filter(|s| !s.is_empty()).collect();
    if !list.iter().any(|x| x == label) {
        list.push(label.to_string());
    }
    db::set_labels(conn, msg_id, &list.join(","))?;
    Ok(())
}

/// 对一封已入库的邮件跑一遍规则，返回命中的规则名（给界面提示用）
pub fn apply(conn: &Connection, msg_id: i64, list: &[RuleRow]) -> Result<Vec<String>> {
    let Some(f) = facts(conn, msg_id)? else { return Ok(Vec::new()) };
    let mut hit = Vec::new();
    for rule in list
        .iter()
        .filter(|r| r.enabled && (r.account_id.is_none() || r.account_id == Some(f.account_id)))
    {
        if !match_rule(&f, rule) {
            continue;
        }
        hit.push(rule.name.clone());
        let actions: Vec<Action> = serde_json::from_str(&rule.actions).unwrap_or_default();
        let mut stop = false;
        for act in actions {
            let value = act.value.trim().to_string();
            match act.kind.as_str() {
                "mark_read" => {
                    // 已读统一以服务器为准：规则不再自动把新到的信标成已读。
                    // （以前这里会改本地 seen，Gmail 网页显示 2 封未读、客户端却是 0，
                    //  两边数字永远对不上；规则只负责打标签、加星、搬文件夹。）
                    let _ = &value;
                }
                "mark_unread" => {
                    let _ = &value;
                }
                "star" => {
                    db::set_flagged_many(conn, &[msg_id], true)?;
                }
                "unstar" => {
                    db::set_flagged_many(conn, &[msg_id], false)?;
                }
                "label" if !value.is_empty() => add_label(conn, msg_id, &value)?,
                "move" if !value.is_empty() => {
                    let fid = db::ensure_folder(conn, f.account_id, &value, &value, "custom")?;
                    db::move_messages(conn, &[msg_id], fid)?;
                }
                "junk" => {
                    // 先认这个账号已有的垃圾邮件夹（服务器上可能叫「垃圾邮件」也可能叫 Junk），
                    // 认不到才建 Junk：以前一律按名字建，163 账号就多出一个同名垃圾箱。
                    let fid = db::ensure_role_folder(conn, f.account_id, "junk", "Junk", "垃圾邮件")?;
                    db::move_messages(conn, &[msg_id], fid)?;
                }
                "delete" => {
                    db::delete_messages(conn, &[msg_id])?;
                }
                "notify" => {}
                "skip" => stop = true,
                _ => {}
            }
        }
        if stop {
            break;
        }
    }
    Ok(hit)
}

/// 把界面上的规则描述拼成人话（「发件人 包含 “aliyun” → 加标签「账单」」）
pub fn describe(rule: &RuleRow) -> String {
    let conds: Vec<Cond> = serde_json::from_str(&rule.conditions).unwrap_or_default();
    let acts: Vec<Action> = serde_json::from_str(&rule.actions).unwrap_or_default();
    let name_of = |table: &[(&str, &str)], k: &str| -> String {
        table
            .iter()
            .find(|(key, _)| *key == k)
            .map(|(_, v)| (*v).to_string())
            .unwrap_or_else(|| k.to_string())
    };
    let mut cparts = Vec::new();
    for c in &conds {
        let field = name_of(&FIELDS, if c.field.is_empty() { "subject" } else { &c.field });
        if c.field == "has_attachment" {
            cparts.push(format!("{field}{}", if truthy(&c.value) { "有" } else { "无" }));
        } else {
            cparts.push(format!("{field} {} 「{}」", name_of(&OPS, &c.op), c.value));
        }
    }
    let mut aparts = Vec::new();
    for a in &acts {
        let name = name_of(&ACTIONS, &a.kind);
        if a.value.is_empty() {
            aparts.push(name);
        } else {
            aparts.push(format!("{name}「{}」", a.value));
        }
    }
    format!(
        "{} {}",
        if cparts.is_empty() { "（未设置条件）".to_string() } else { cparts.join(if rule.match_all { " 且 " } else { " 或 " }) },
        if aparts.is_empty() { String::new() } else { format!("→ {}", aparts.join("、")) }
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    fn rule(conds: &str, acts: &str, all: bool) -> RuleRow {
        RuleRow {
            id: 1,
            name: "测试规则".into(),
            enabled: true,
            priority: 100,
            match_all: all,
            account_id: None,
            conditions: conds.into(),
            actions: acts.into(),
            source: "local".into(),
        }
    }

    #[test]
    fn 包含与正则都能匹配() {
        let f = Facts {
            from: "阿里云 <system@aliyun.com>".into(),
            to: "me@x.com".into(),
            subject: "【账单】12 月".into(),
            snippet: String::new(),
            body_text: String::new(),
            account: "me@x.com".into(),
            has_attachment: true,
            size_kb: 34.0,
            account_id: 1,
        };
        assert!(match_condition(&f, &Cond { field: "from".into(), op: "contains".into(), value: "aliyun".into() }));
        assert!(match_condition(&f, &Cond { field: "subject".into(), op: "regex".into(), value: "账单".into() }));
        assert!(!match_condition(&f, &Cond { field: "from".into(), op: "equals".into(), value: "aliyun".into() }));
        assert!(match_condition(&f, &Cond { field: "has_attachment".into(), op: "".into(), value: "有".into() }));
        assert!(match_condition(&f, &Cond { field: "size".into(), op: "gt".into(), value: "10".into() }));
    }

    #[test]
    fn 全部条件与任一条件的差别() {
        let f = Facts {
            from: "a@b.com".into(), to: String::new(), subject: "账单".into(), snippet: String::new(),
            body_text: String::new(), account: String::new(), has_attachment: false, size_kb: 0.0,
            account_id: 1,
        };
        let conds = r#"[{"field":"subject","op":"contains","value":"账单"},{"field":"from","op":"contains","value":"zzz"}]"#;
        assert!(!match_rule(&f, &rule(conds, "[]", true)));
        assert!(match_rule(&f, &rule(conds, "[]", false)));
    }

    #[test]
    fn 描述能拼成人话() {
        let r = rule(
            r#"[{"field":"from","op":"contains","value":"aliyun"}]"#,
            r#"[{"type":"label","value":"账单"},{"type":"star"}]"#,
            true,
        );
        let d = describe(&r);
        assert!(d.contains("发件人"));
        assert!(d.contains("加标签「账单」"));
        assert!(d.contains("加星标"));
    }
}
