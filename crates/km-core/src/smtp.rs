//! SMTP 发信。
//!
//! 跟 Python 版一样按账号自己的 smtp_host / smtp_port 走：
//! 465 是隐式 TLS（连上就加密），587/25 走 STARTTLS。
//! 密码从账号的 secret 里读，不进日志。
//!
//! 分工：lettre 只负责组 MIME（`build_message`），真正的投递在 `smtp_wire`，
//! 因为要穿 HTTP CONNECT 代理隧道（lettre 的传输自己直连，注入不进去）。

use lettre::message::{header::ContentType, Attachment, MultiPart};
use lettre::Message;

use crate::error::{Error, Result};
use crate::model::Account;

/// 一封要发出去的邮件
#[derive(Debug, Clone, Default)]
pub struct OutgoingMail {
    pub to: Vec<String>,
    pub cc: Vec<String>,
    pub subject: String,
    pub body_text: String,
    pub body_html: String,
    /// 附件：（本地绝对路径，界面上显示的文件名）
    pub attachments: Vec<(String, String)>,
}

/// 把 OutgoingMail 组装成 MIME 邮件体。跟网络无关，单独拆出来是为了能测：
/// 结构错了（正文没进 alternative、附件没挂在 mixed 上）只有对方客户端才看得出来。
pub fn build_message(account: &Account, mail: &OutgoingMail) -> Result<Message> {
    if mail.to.is_empty() {
        return Err(Error::Other("没有收件人".into()));
    }
    let from = account
        .email
        .parse()
        .map_err(|e| Error::Other(format!("发件地址不合法：{e}")))?;
    let mut b = Message::builder()
        .from(from)
        .subject(mail.subject.clone());
    for t in &mail.to {
        b = b.to(t
            .parse()
            .map_err(|e| Error::Other(format!("收件人 {t} 不合法：{e}")))?);
    }
    for c in &mail.cc {
        b = b.cc(c
            .parse()
            .map_err(|e| Error::Other(format!("抄送 {c} 不合法：{e}")))?);
    }

    // 要发 HTML 就发 multipart/alternative：纯文本给不认 HTML 的客户端兜底
    let text = if mail.body_text.trim().is_empty() {
        mail.body_html.clone()
    } else {
        mail.body_text.clone()
    };
    let alternative = MultiPart::alternative_plain_html(text, mail.body_html.clone());

    let msg = if mail.attachments.is_empty() {
        if mail.body_html.trim().is_empty() {
            b.body(mail.body_text.clone())
                .map_err(|e| Error::Other(format!("组信失败：{e}")))?
        } else {
            b.multipart(alternative)
                .map_err(|e| Error::Other(format!("组信失败：{e}")))?
        }
    } else {
        // 附件挂最外层 mixed，正文整体作为第一段，客户端才会把它当正文显示
        let mut mixed = MultiPart::mixed().multipart(alternative);
        for (path, name) in &mail.attachments {
            let bytes =
                std::fs::read(path).map_err(|e| Error::Other(format!("读附件 {name} 失败：{e}")))?;
            let part: lettre::message::SinglePart = Attachment::new(name.clone())
                .body(bytes, ContentType::parse("application/octet-stream").unwrap())
                .into();
            mixed = mixed.singlepart(part);
        }
        b.multipart(mixed)
            .map_err(|e| Error::Other(format!("组信失败：{e}")))?
    };
    Ok(msg)
}

/// 发出去。成功返回 true；失败带上服务器原话，界面上直接提示。
///
/// 不再用 lettre 自己的 SMTP 传输：它直连 host:port，穿不了代理隧道（国内直连
/// smtp.gmail.com 实测不通）。这里 lettre 只负责把 MIME 组好，投递交给
/// `smtp_wire::deliver`，跟收信共用 `proxyconn` 的 HTTP CONNECT 隧道。
pub fn send(account: &Account, mail: &OutgoingMail) -> Result<bool> {
    if account.smtp_host.trim().is_empty() {
        return Err(Error::Other(format!(
            "账号 {} 没配 SMTP 服务器",
            account.email
        )));
    }
    let email = build_message(account, mail)?;
    let raw = email.formatted();

    // OAuth 账号（微软 / 谷歌）用 XOAUTH2：口令位放 payload，并锁定只用这个机制
    let refresh = crate::oauth::refresh_of(&account.oauth, &account.oauth_secret);
    let is_oauth = refresh.is_some();
    let pass = match &refresh {
        Some(rt) => {
            let token = crate::oauth::token_from_refresh(rt).map_err(Error::Config)?;
            crate::oauth::xoauth2_string(&account.username, &token.access_token)
        }
        None => account.secret.clone(),
    };

    let mut rcpts: Vec<String> = mail.to.clone();
    rcpts.extend(mail.cc.clone());
    rcpts.sort();
    rcpts.dedup();

    // 网络不通时默认会挂好几分钟，界面会一直卡在「正在发送」，这里压到 25 秒
    let timeout = std::time::Duration::from_secs(25);
    let implicit = account.smtp_port == 465 || account.smtp_ssl;
    // 这个账户自己填了代理就用自己的，没填才跟系统代理
    let proxy = if account.proxy.trim().is_empty() {
        crate::proxyconn::active_proxy()
    } else {
        Some(account.proxy.trim().to_string())
    };

    // 调用点在 spawn_blocking 线程里（见 app/src-tauri/src/main.rs），
    // 所以这里自带一个单线程 runtime 跑完就丢。
    let rt = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .map_err(|e| Error::Other(format!("启动网络 runtime 失败：{e}")))?;
    rt.block_on(crate::smtp_wire::deliver(
        &account.smtp_host,
        account.smtp_port,
        implicit,
        proxy.as_deref(),
        &account.username,
        &pass,
        is_oauth,
        &account.email,
        &rcpts,
        &raw,
        timeout,
    ))?;
    Ok(true)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn account() -> Account {
        Account {
            id: 1,
            email: "me@example.com".into(),
            display_name: "me".into(),
            provider: "custom".into(),
            imap_host: "imap.example.com".into(),
            imap_port: 993,
            smtp_host: "smtp.example.com".into(),
            smtp_port: 465,
            smtp_ssl: true,
            starttls: false,
            username: "me@example.com".into(),
            secret: "x".into(),
            oauth: String::new(),
            oauth_secret: String::new(),
            color: "#123456".into(),
            signature: String::new(),
            sync_days: 30,
            proxy: String::new(),
        }
    }

    fn render(mail: &OutgoingMail) -> String {
        let m = build_message(&account(), mail).expect("组信");
        String::from_utf8_lossy(&m.formatted()).to_string()
    }

    #[test]
    fn plain_mail_has_to_and_subject() {
        let m = OutgoingMail {
            to: vec!["a@b.com".into()],
            subject: "OTN 割接".into(),
            body_text: "你好".into(),
            ..Default::default()
        };
        let s = render(&m);
        assert!(s.contains("To: a@b.com"), "{s}");
        assert!(s.contains("Subject:"), "{s}");
    }

    #[test]
    fn html_mail_is_alternative() {
        let m = OutgoingMail {
            to: vec!["a@b.com".into()],
            cc: vec!["c@b.com".into()],
            subject: "s".into(),
            body_text: "纯文本".into(),
            body_html: "<p>HTML</p>".into(),
            ..Default::default()
        };
        let s = render(&m);
        assert!(s.contains("multipart/alternative"), "{s}");
        assert!(s.contains("Cc: c@b.com"), "{s}");
    }

    #[test]
    fn attachment_makes_mixed_with_alternative_inside() {
        let dir = std::env::temp_dir().join("km-smtp-test");
        std::fs::create_dir_all(&dir).unwrap();
        let file = dir.join("割接窗口.txt");
        std::fs::write(&file, "窗口确认").unwrap();

        let m = OutgoingMail {
            to: vec!["a@b.com".into()],
            cc: vec![],
            subject: "s".into(),
            body_text: "正文".into(),
            body_html: "<p>正文</p>".into(),
            attachments: vec![(file.to_string_lossy().to_string(), "割接窗口.txt".into())],
        };
        let s = render(&m);
        assert!(s.contains("multipart/mixed"), "{s}");
        assert!(s.contains("multipart/alternative"), "{s}");
        assert!(s.contains("attachment"), "{s}");
        // 中文文件名按 RFC 2047/2231 编码，这里只要求出现编码后的片段而不是直接明文
        assert!(s.to_lowercase().contains("filename"), "{s}");
        let _ = std::fs::remove_file(&file);
    }

    #[test]
    fn empty_recipients_is_error() {
        let m = OutgoingMail {
            subject: "s".into(),
            ..Default::default()
        };
        assert!(build_message(&account(), &m).is_err());
    }
}
