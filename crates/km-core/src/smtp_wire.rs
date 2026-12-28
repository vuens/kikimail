//! SMTP 协议层：自己说 SMTP，而不是让 lettre 自己去建 TCP。
//!
//! 为什么要自己写：lettre 的 `SmtpTransport` 内部直连 `host:port`，没法把已经穿好
//! HTTP CONNECT 隧道的 socket 塞进去。国内直连 smtp.gmail.com:465 是不通的（实测
//! os error 10060），所以发信必须跟收信一样走代理隧道。MIME 组装仍然交给 lettre
//! （`smtp::build_message`），这里只负责把那段字节发出去。
//!
//! 支持：465 隐式 TLS、587/25 STARTTLS、AUTH PLAIN / LOGIN / XOAUTH2、多收件人、
//! 超时、失败时把服务器原话带回去。

use std::pin::Pin;
use std::sync::Arc;
use std::task::{Context, Poll};
use std::time::Duration;

use tokio::io::{AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt, ReadBuf};
use tokio_rustls::{rustls, TlsConnector};

use crate::error::{Error, Result};

/// 明文和 TLS 流类型不同（STARTTLS 前后会换），统一装箱成这一种
trait Io: AsyncRead + AsyncWrite + Unpin + Send {}
impl<T: AsyncRead + AsyncWrite + Unpin + Send> Io for T {}

struct Stream(Box<dyn Io>);

impl Stream {
    fn new<T: Io + 'static>(t: T) -> Self {
        Stream(Box::new(t))
    }
}

impl AsyncRead for Stream {
    fn poll_read(
        self: Pin<&mut Self>,
        cx: &mut Context<'_>,
        buf: &mut ReadBuf<'_>,
    ) -> Poll<std::io::Result<()>> {
        Pin::new(&mut *self.get_mut().0).poll_read(cx, buf)
    }
}

impl AsyncWrite for Stream {
    fn poll_write(
        self: Pin<&mut Self>,
        cx: &mut Context<'_>,
        buf: &[u8],
    ) -> Poll<std::io::Result<usize>> {
        Pin::new(&mut *self.get_mut().0).poll_write(cx, buf)
    }
    fn poll_flush(self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<std::io::Result<()>> {
        Pin::new(&mut *self.get_mut().0).poll_flush(cx)
    }
    fn poll_shutdown(self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<std::io::Result<()>> {
        Pin::new(&mut *self.get_mut().0).poll_shutdown(cx)
    }
}

fn tls_connector() -> TlsConnector {
    let mut roots = rustls::RootCertStore::empty();
    roots.extend(webpki_roots::TLS_SERVER_ROOTS.iter().cloned());
    let cfg = rustls::ClientConfig::builder()
        .with_root_certificates(roots)
        .with_no_client_auth();
    TlsConnector::from(Arc::new(cfg))
}

async fn with_timeout<F, T>(dur: Duration, what: &str, fut: F) -> Result<T>
where
    F: std::future::Future<Output = std::io::Result<T>>,
{
    match tokio::time::timeout(dur, fut).await {
        Ok(Ok(v)) => Ok(v),
        Ok(Err(e)) => Err(Error::Other(format!("{what}失败：{e}"))),
        Err(_) => Err(Error::Other(format!(
            "{what}超时（{} 秒没响应，检查网络或代理）",
            dur.as_secs()
        ))),
    }
}

/// 一条（或多行 `250-` 续行）应答。返回代码与原文
async fn read_reply(s: &mut Stream, timeout: Duration) -> Result<(u16, String)> {
    let mut text = String::new();
    let mut guard = 0;
    loop {
        guard += 1;
        if guard > 64 {
            return Err(Error::Other("服务器应答行数异常，先断开".into()));
        }
        let line = read_line(s, timeout).await?;
        let code = line
            .get(..3)
            .and_then(|c| c.parse::<u16>().ok())
            .unwrap_or(0);
        // 第 4 个字符是 '-' 表示还有续行
        let more = line.as_bytes().get(3) == Some(&b'-');
        if text.len() < 4096 {
            text.push_str(line.trim_end());
            text.push('\n');
        }
        if !more {
            return Ok((code, text.trim_end().to_string()));
        }
    }
}

async fn read_line(s: &mut Stream, timeout: Duration) -> Result<String> {
    let mut buf = Vec::with_capacity(64);
    let mut b = [0u8; 1];
    let deadline = tokio::time::Instant::now() + timeout;
    loop {
        let n = match tokio::time::timeout_at(deadline, s.read(&mut b)).await {
            Ok(Ok(n)) => n,
            Ok(Err(e)) => return Err(Error::Other(format!("读应答失败：{e}"))),
            Err(_) => return Err(Error::Other("等服务器应答超时".into())),
        };
        if n == 0 {
            return Err(Error::Other("服务器把连接关了".into()));
        }
        if b[0] == b'\n' {
            break;
        }
        if b[0] != b'\r' && buf.len() < 2048 {
            buf.push(b[0]);
        }
    }
    Ok(String::from_utf8_lossy(&buf).to_string())
}

async fn cmd(
    s: &mut Stream,
    line: &str,
    timeout: Duration,
    expect: &[u16],
) -> Result<(u16, String)> {
    s.write_all(format!("{line}\r\n").as_bytes())
        .await
        .map_err(|e| Error::Other(format!("发 {line} 失败：{e}")))?;
    s.flush()
        .await
        .map_err(|e| Error::Other(format!("发送缓冲失败：{e}")))?;
    let (code, text) = read_reply(s, timeout).await?;
    if expect.is_empty() || expect.contains(&code) {
        Ok((code, text))
    } else {
        Err(Error::Other(format!(
            "服务器拒了（{code}）：{}",
            text.replace('\n', " ")
        )))
    }
}

fn b64(s: &str) -> String {
    use base64::Engine;
    base64::engine::general_purpose::STANDARD.encode(s.as_bytes())
}

/// DATA 阶段要做 dot-stuffing：正文里以 '.' 开头的行要再加一个 '.'，
/// 否则服务器会把 ".\r\n" 当成结束标记。
pub fn dot_stuff(raw: &[u8]) -> Vec<u8> {
    let text = String::from_utf8_lossy(raw);
    // 统一成 CRLF 再按行处理（lettre 一般已经是 CRLF，这里兜底）
    let normalized = text.replace("\r\n", "\n").replace('\r', "\n");
    let mut out = String::with_capacity(normalized.len() + 64);
    for line in normalized.split('\n') {
        if line.starts_with('.') {
            out.push('.');
        }
        out.push_str(line);
        out.push_str("\r\n");
    }
    if out.is_empty() {
        out.push_str("\r\n");
    }
    out.into_bytes()
}

/// AUTH：先 PLAIN（Gmail / Exchange 都认），被拒再退 LOGIN
async fn auth(
    s: &mut Stream,
    user: &str,
    pass: &str,
    is_oauth: bool,
    timeout: Duration,
) -> Result<()> {
    if is_oauth {
        // XOAUTH2 的 payload 由 oauth 模块生成，pass 位放的就是它
        let (code, text) = cmd(
            s,
            &format!("AUTH XOAUTH2 {pass}"),
            timeout,
            &[235, 334],
        )
        .await?;
        if code == 235 {
            return Ok(());
        }
        // 334 表示要带错误说明收尾
        let _ = cmd(s, "", timeout, &[]).await;
        return Err(Error::Other(format!(
            "OAuth 发信认证失败（{code}）：{}（授权可能过期，重新登录一次）",
            text.replace('\n', " ")
        )));
    }
    let plain = b64(&format!("\0{user}\0{pass}"));
    match cmd(s, &format!("AUTH PLAIN {plain}"), timeout, &[]).await {
        Ok((code, _)) if code == 235 => Ok(()),
        Ok((code, text)) => {
            // 说得清是「不支持这个机制」就换 LOGIN 再试；密码错就直接报
            if code == 504 || code == 500 || text.contains("not supported") {
                let (c1, t1) = cmd(s, "AUTH LOGIN", timeout, &[334]).await?;
                if c1 != 334 {
                    return Err(Error::Other(format!("认证失败：{t1}")));
                }
                cmd(s, &b64(user), timeout, &[334]).await?;
                let (c3, t3) = cmd(s, &b64(pass), timeout, &[235]).await?;
                if c3 != 235 {
                    return Err(Error::Other(format!("认证失败：{t3}")));
                }
                Ok(())
            } else {
                Err(Error::Other(format!(
                    "认证失败（{code}）：{}",
                    text.replace('\n', " ")
                )))
            }
        }
        Err(e) => Err(e),
    }
}

/// 真正把一段 MIME 字节投出去。
///
/// `pass` 是登录口令；OAuth 账号传的是 XOAUTH2 的 payload（`user\0auth=Bearer token\0\0`）。
pub async fn deliver(
    host: &str,
    port: u16,
    implicit_tls: bool,
    proxy: Option<&str>,
    user: &str,
    pass: &str,
    is_oauth: bool,
    from: &str,
    rcpts: &[String],
    raw: &[u8],
    timeout: Duration,
) -> Result<()> {
    if host.trim().is_empty() {
        return Err(Error::Other("没有填 SMTP 服务器地址".into()));
    }
    if rcpts.is_empty() {
        return Err(Error::Other("没有收件人".into()));
    }
    let mut stream = Stream::new(with_timeout(
        timeout,
        &format!("连接 {host}:{port}"),
        crate::proxyconn::open(proxy, host, port, timeout),
    )
    .await?);

    let connector = tls_connector();
    let server_name = rustls::pki_types::ServerName::try_from(host.to_string())
        .map_err(|_| Error::Config(format!("服务器名不合法：{host}")))?;
    let server_name2 = server_name.clone();

    if implicit_tls {
        let tls = with_timeout(
            timeout,
            "SMTP TLS 握手",
            connector.connect(server_name, stream),
        )
        .await
        .map_err(|e| {
            Error::Other(format!(
                "{e}\n连上了 {host}:{port} 但 TLS 被对方（或代理节点）掐断：多半是这个出口不允许 465 发信，\
                 换个代理节点，或把端口改成 587（STARTTLS）再试"
            ))
        })?;
        stream = Stream::new(tls);
    }
    // 服务器问候
    let (code, text) = read_reply(&mut stream, timeout).await?;
    if code != 220 {
        return Err(Error::Other(format!("服务器没准备好：{text}")));
    }

    // EHLO：拿域名当参数，被拒就退 HELO
    let helo = from
        .rsplit('@')
        .next()
        .map(|d| format!("EHLO {d}"))
        .unwrap_or_else(|| "EHLO localhost".to_string());
    let mut ehlo = match cmd(&mut stream, &helo, timeout, &[]).await {
        Ok((c, t)) if c == 250 => t,
        _ => {
            cmd(&mut stream, "HELO localhost", timeout, &[250]).await?.1
        }
    };

    // STARTTLS：只有非隐式 TLS 才需要
    if !implicit_tls {
        if !ehlo.to_uppercase().contains("STARTTLS") {
            return Err(Error::Other(format!(
                "{host}:{port} 不支持 STARTTLS，这个端口不能明文发信（邮件商也不允许）"
            )));
        }
        cmd(&mut stream, "STARTTLS", timeout, &[220]).await?;
        // 明文层换成 TLS 层，注意要丢掉旧的缓冲
        let tls = with_timeout(
            timeout,
            "STARTTLS 握手",
            connector.connect(server_name2, stream),
        )
        .await
        .map_err(|e| Error::Other(format!("{e}（证书问题）")))?;
        stream = Stream::new(tls);
        ehlo = cmd(&mut stream, &helo, timeout, &[250]).await?.1;
    }

    if !ehlo.to_uppercase().contains("AUTH") && !user.is_empty() {
        return Err(Error::Other(format!(
            "{host} 没有提供认证机制，本地账号可能是 IP 白名单类型"
        )));
    }
    if !user.is_empty() {
        auth(&mut stream, user, pass, is_oauth, timeout).await?;
    }

    cmd(&mut stream, &format!("MAIL FROM:<{from}>"), timeout, &[250])
        .await?;
    for r in rcpts {
        // 251 表示「会转交」，也算收下
        cmd(&mut stream, &format!("RCPT TO:<{r}>"), timeout, &[250, 251]).await?;
    }
    cmd(&mut stream, "DATA", timeout, &[354]).await?;
    let body = dot_stuff(raw);
    stream
        .write_all(&body)
        .await
        .map_err(|e| Error::Other(format!("投递正文失败：{e}")))?;
    stream
        .write_all(b".\r\n")
        .await
        .map_err(|e| Error::Other(format!("投递结束标记失败：{e}")))?;
    stream.flush().await.ok();
    let (code, text) = read_reply(&mut stream, timeout).await?;
    if code != 250 {
        return Err(Error::Other(format!(
            "服务器收下正文但回 {code}：{text}"
        )));
    }
    let _ = cmd(&mut stream, "QUIT", timeout, &[]).await;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dot_stuffing_adds_escape() {
        let raw = "Subject: x\r\n\r\n第一行\r\n.隐藏行\r\n..两个点\r\n".as_bytes();
        let out = String::from_utf8(dot_stuff(raw)).unwrap();
        assert!(out.contains("\r\n..隐藏行\r\n"), "{out}");
        assert!(out.contains("\r\n...两个点\r\n"), "{out}");
        // 结尾一定是 CRLF
        assert!(out.ends_with("\r\n"), "{out}");
    }

    #[test]
    fn dot_stuffing_handles_lf_only() {
        let raw = b"a\n.b\n";
        let out = String::from_utf8(dot_stuff(raw)).unwrap();
        assert!(out.contains("a\r\n..b\r\n"), "{out}");
    }

    #[test]
    fn plain_auth_payload_shape() {
        // AUTH PLAIN 的载荷是 \0user\0pass
        assert_eq!(b64("\0me@x.com\0pw"), "AG1lQHguY29tAHB3");
    }
}
