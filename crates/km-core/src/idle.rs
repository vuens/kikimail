//! IMAP IDLE（RFC 2177）：给常用账户的收件箱挂一条长连接，
//! 服务器一有新信就回调，不必等下一轮轮询。
//!
//! 只在 `INBOX` 上挂。服务器不支持 IDLE、或连接被断开，都直接返回 Err，
//! 由上层决定退避多久再重连；RFC 建议 29 分钟内重发一次 IDLE，
//! 这里 `wait_with_timeout` 25 分钟就会自动 `DONE` 再重新 `IDLE`。

use std::time::Duration;

use async_imap::extensions::idle::IdleResponse;
use async_imap::imap_proto::types::MailboxDatum;
use async_imap::imap_proto::Response as ImapResponse;

use crate::error::{Error, Result};
use crate::imap::{connect, login, ImapConfig};

/// 单次 IDLE 最长挂多久。RFC 2177 建议 29 分钟内重发，这里留点余量。
const IDLE_ROUND: Duration = Duration::from_secs(25 * 60);

/// 挂住 `mailbox` 等新信：每来一封就同步调一次 `on_new`。
///
/// `on_new` 里只该做「记个标记、交给别的线程去收信」这种瞬间完成的事，
/// 千万别在回调里直接收信——那段时间连接是退出了 IDLE 的，会漏事件。
///
/// 返回值：`Ok` 表示被上层要求收手；`Err` 表示连接断了/服务器不配合，该重连。
pub async fn watch<F>(cfg: &ImapConfig, mailbox: &str, mut on_new: F) -> Result<()>
where
    F: FnMut(),
{
    let stream = connect(cfg).await?;
    let mut session = login(cfg, stream).await?;

    let caps = session
        .capabilities()
        .await
        .map_err(|e| Error::Imap(format!("取能力列表失败：{e}")))?;
    if !caps.has_str("IDLE") {
        let _ = session.logout().await;
        return Err(Error::Imap("服务器不支持 IDLE".into()));
    }

    let mb = session
        .select(mailbox)
        .await
        .map_err(|e| Error::Imap(format!("选不了 {mailbox}：{e}")))?;
    let mut exists = mb.exists;
    dbg_log(&format!("{} {mailbox}：已选上，现有 {exists} 封，开始 IDLE", cfg.host));

    loop {
        let mut handle = session.idle();
        if let Err(e) = handle.init().await {
            return Err(Error::Imap(format!("IDLE 起不来：{e}")));
        }
        let resp = {
            let (fut, _stop) = handle.wait_with_timeout(IDLE_ROUND);
            fut.await
        };
        let mut go = false;
        let mut quit = false;
        match resp {
            Ok(IdleResponse::NewData(data)) => {
                dbg_log(&format!("收到推送：{:?}", data.parsed()));
                // 只有「邮件数变多」才算新信；EXPUNGE 变少、FLAGS 变化都不弹
                if let ImapResponse::MailboxData(MailboxDatum::Exists(n)) = data.parsed() {
                    let n = *n;
                    if n != exists {
                        go = n > exists;
                        exists = n;
                    }
                }
            }
            Ok(IdleResponse::Timeout) => {} // 到点重发一次 IDLE，防止被服务器判为不活跃
            Ok(IdleResponse::ManualInterrupt) => quit = true,
            Err(e) => {
                let _ = handle.done().await;
                return Err(Error::Imap(format!("IDLE 断了：{e}")));
            }
        }
        // 处理前先退出 IDLE：同一时刻服务器只认一个命令
        session = match handle.done().await {
            Ok(s) => s,
            Err(e) => return Err(Error::Imap(format!("结束 IDLE 失败：{e}"))),
        };
        if go {
            dbg_log(&format!("判定有新信（现在 {exists} 封），叫上层去收"));
            on_new();
        }
        if quit {
            let _ = session.logout().await;
            return Ok(());
        }
    }
}

/// 调试日志：IDLE 收到什么推送都记一笔，出问题时看 `%APPDATA%\KikiMail\idle_debug.log`。
/// 只写几行短文本，平时几乎不产生 IO。
fn dbg_log(msg: &str) {
    use std::io::Write;
    let p = crate::home_dir().join("idle_debug.log");
    if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(p) {
        let _ = writeln!(f, "{} {}", chrono::Local::now().format("%m-%d %H:%M:%S"), msg);
    }
}

/// 调试用：往 `mailbox`（一般是 INBOX）塞一封测试信，验证 IDLE 是不是真的秒级推上来。
/// 只有 `examples/idle_probe` 会调，正式流程不碰。
pub async fn test_append(cfg: &ImapConfig, mailbox: &str, subject: &str, body: &str) -> Result<()> {
    let stream = connect(cfg).await?;
    let mut session = login(cfg, stream).await?;
    let rfc2822 = chrono::Utc::now().to_rfc2822();
    // IMAP 的 INTERNALDATE 是 `dd-Mon-yyyy hh:mm:ss +0000`，要自己带双引号，
    // 跟信头那个 RFC 2822 的 Date 不是一套格式
    let internal = format!("\"{}\"", chrono::Utc::now().format("%d-%b-%Y %H:%M:%S +0000"));
    let raw = format!(
        "From: {u}\r\nTo: {u}\r\nSubject: {s}\r\nDate: {d}\r\nMIME-Version: 1.0\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n{b}\r\n",
        u = cfg.user,
        s = subject,
        d = rfc2822,
        b = body
    );
    session
        .append(mailbox, None, Some(internal.as_str()), raw.as_bytes())
        .await
        .map_err(|e| Error::Imap(format!("APPEND 失败：{e}")))?;
    let _ = session.logout().await;
    Ok(())
}
