//! 数据结构：跟 Python 版 `db.py` 的表字段一一对应，方便两端对着看。

use serde::{Deserialize, Serialize};

/// 一个已落盘的附件（对应 attachments 表）
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AttachmentRow {
    pub id: i64,
    pub message_id: i64,
    pub name: String,
    pub ctype: String,
    pub size: i64,
    pub path: String,
}

/// 账号（对应 accounts 表）
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Account {
    pub id: i64,
    pub email: String,
    pub display_name: String,
    pub provider: String,
    pub imap_host: String,
    pub imap_port: u16,
    pub smtp_host: String,
    pub smtp_port: u16,
    pub smtp_ssl: bool,
    pub starttls: bool,
    pub username: String,
    pub secret: String,
    /// "ms" 表示这个账号用微软 OAuth 登录；空表示用密码/应用专用密码
    pub oauth: String,
    /// OAuth 的 refresh_token（只有 oauth 非空时才有意义）
    pub oauth_secret: String,
    pub color: String,
    pub signature: String,
    pub sync_days: i32,
    /// 这个账户单独走的 HTTP 代理（`http://127.0.0.1:7890`）；空＝跟系统代理
    pub proxy: String,
}

/// 新建账号时给的资料（还没落库，所以没有 id）
#[derive(Debug, Clone, Default)]
pub struct NewAccount {
    pub email: String,
    pub display_name: String,
    pub provider: String,
    pub imap_host: String,
    pub imap_port: u16,
    pub smtp_host: String,
    pub smtp_port: u16,
    pub username: String,
    pub secret: String,
    /// 这个账户单独走的 HTTP 代理；空＝跟系统代理
    pub proxy: String,
}

impl NewAccount {
    /// 只填邮箱和密码，剩下的按常见邮箱服务商的公开参数补默认值。
    pub fn with_defaults(email: &str, secret: &str) -> Self {
        let domain = email.rsplit('@').next().unwrap_or("").to_ascii_lowercase();
        let (provider, imap_host, smtp_host, smtp_port) = match domain.as_str() {
            "gmail.com" | "googlemail.com" => ("gmail", "imap.gmail.com", "smtp.gmail.com", 465),
            "qq.com" | "foxmail.com" => ("qq", "imap.qq.com", "smtp.qq.com", 465),
            "163.com" => ("netease", "imap.163.com", "smtp.163.com", 465),
            "126.com" => ("netease", "imap.126.com", "smtp.126.com", 465),
            "yeah.net" => ("netease", "imap.yeah.net", "smtp.yeah.net", 465),
            "live.com" | "hotmail.com" | "outlook.com" | "msn.com" | "outlook.cn" => {
                ("microsoft", "outlook.office365.com", "smtp.office365.com", 587)
            }
            "yahoo.com" => ("yahoo", "imap.mail.yahoo.com", "smtp.mail.yahoo.com", 465),
            "icloud.com" | "me.com" => ("icloud", "imap.mail.me.com", "smtp.mail.me.com", 587),
            _ => ("custom", "", "", 465),
        };
        Self {
            email: email.to_string(),
            display_name: email.to_string(),
            provider: provider.to_string(),
            imap_host: imap_host.to_string(),
            imap_port: 993,
            smtp_host: smtp_host.to_string(),
            smtp_port,
            username: email.to_string(),
            secret: secret.to_string(),
            proxy: String::new(),
        }
    }
}

/// 文件夹（对应 folders 表）
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Folder {
    pub id: i64,
    pub account_id: i64,
    pub name: String,
    pub display: String,
    pub role: String,
    pub unread: i64,
    pub total: i64,
}

/// 服务器上列出来的文件夹（还没落库）
#[derive(Debug, Clone)]
pub struct RemoteFolder {
    pub name: String,
    pub display: String,
    pub role: String,
}

/// 列表里的一行（列表只取需要的字段，不把正文捞出来）
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MessageRow {
    pub id: i64,
    pub account_id: i64,
    pub folder_id: i64,
    pub uid: u32,
    pub subject: String,
    pub from_name: String,
    pub from_addr: String,
    pub date_ts: i64,
    pub seen: bool,
    pub flagged: bool,
    pub has_attachment: bool,
    pub snippet: String,
    pub labels: String,
}

/// 解析好的一封邮件（准备落库）
#[derive(Debug, Clone, Default)]
pub struct ParsedMail {
    pub subject: String,
    pub from_name: String,
    pub from_addr: String,
    pub to_addrs: String,
    pub cc_addrs: String,
    pub message_id: String,
    pub date_ts: i64,
    pub snippet: String,
    pub body_text: String,
    pub body_html: String,
    pub attach_names: String,
    pub attach_count: usize,
    /// 附件本体：同步时直接落盘，界面按 id 打开/另存
    pub attachments: Vec<ParsedAttachment>,
}

/// 一个附件：名字、类型、大小和二进制本身（落盘后就只留 path）
#[derive(Debug, Clone)]
pub struct ParsedAttachment {
    pub name: String,
    pub content_type: String,
    pub bytes: Vec<u8>,
}

/// 从服务器取回来的一封原始邮件
#[derive(Debug, Clone)]
pub struct RemoteMail {
    pub uid: u32,
    pub size: u32,
    pub seen: bool,
    pub flagged: bool,
    pub raw: Vec<u8>,
}

/// 附件中心的一行：附件本身 + 它属于哪封邮件（普通版「附件中心」那张表）
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AttachItem {
    pub id: i64,
    pub message_id: i64,
    pub name: String,
    pub ctype: String,
    pub size: i64,
    pub path: String,
    pub subject: String,
    pub from_name: String,
    pub from_addr: String,
    pub date_ts: i64,
    pub account_id: i64,
    pub folder_id: i64,
}

/// 标签统计：标签名 + 用了多少封
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct LabelCount {
    pub label: String,
    pub count: i64,
}

/// 待办清单的一行（到点/快到期的那种）
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TodoItem {
    pub id: i64,
    pub subject: String,
    pub from_name: String,
    pub from_addr: String,
    pub date_ts: i64,
    pub todo_due: i64,
}
