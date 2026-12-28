//! 裸 TCP 连接穿代理：IMAP 这种协议不认 HTTP 代理，只能自己开隧道。
//!
//! 国内网络直连 imap.gmail.com:993 / outlook.office365.com:993 一律超时
//! （实测 TCP 都建不起来），必须走本机 Clash 之类的 HTTP 代理，用 `CONNECT`
//! 让代理帮我们连到目标端口，之后这条 socket 就是「已连到邮件服务器」的裸流，
//! 再往上面套 TLS 就行。
//!
//! 只做 HTTP CONNECT（Clash / v2ray / Surge 默认端口都支持）。SOCKS5 明确报错，
//! 不假装支持。

use std::io;
use std::time::Duration;

use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::TcpStream;

/// 当前生效的代理（环境变量 → 注册表），跟翻译、WebDAV 用的是同一个来源
pub fn active_proxy() -> Option<String> {
    crate::translate::system_proxy()
}

/// `http://127.0.0.1:7897` / `127.0.0.1:7897` → ("127.0.0.1", 7897)
pub fn split_proxy(proxy: &str) -> Option<(String, u16)> {
    let s = proxy.trim();
    let s = s.strip_prefix("http://").unwrap_or(s);
    let s = s.trim_end_matches('/');
    let (host, port) = match s.rsplit_once(':') {
        Some((h, p)) => (h.trim().to_string(), p.trim().parse::<u16>().ok()?),
        None => (s.to_string(), 8080),
    };
    if host.is_empty() { None } else { Some((host, port)) }
}

fn timed_out(what: String, secs: u64) -> io::Error {
    io::Error::new(io::ErrorKind::TimedOut, format!("{what}（{secs} 秒没响应）"))
}

/// 建到 `host:port` 的连接，必要时经 HTTP 代理打隧道。
///
/// 返回的是**已经连到目标**的裸 TCP 流，调用方在上面套 TLS 即可。
pub async fn open(
    proxy: Option<&str>,
    host: &str,
    port: u16,
    timeout: Duration,
) -> io::Result<TcpStream> {
    let target = format!("{host}:{port}");
    let Some(px) = proxy.map(str::trim).filter(|p| !p.is_empty()) else {
        return tokio::time::timeout(timeout, TcpStream::connect(&target))
            .await
            .map_err(|_| timed_out(format!("连接 {target} 超时"), timeout.as_secs()))?;
    };
    if px.starts_with("socks") {
        return Err(io::Error::new(
            io::ErrorKind::Unsupported,
            "收信只支持 HTTP 代理（Clash 的 HTTP 端口），SOCKS5 还没做".to_string(),
        ));
    }
    let (ph, pp) = split_proxy(px).ok_or_else(|| {
        io::Error::new(io::ErrorKind::InvalidInput, format!("代理地址看不懂：{px}"))
    })?;
    let addr = format!("{ph}:{pp}");
    let mut tcp = tokio::time::timeout(timeout, TcpStream::connect(&addr))
        .await
        .map_err(|_| timed_out(format!("连不上代理 {addr}"), timeout.as_secs()))??;

    let req = format!(
        "CONNECT {target} HTTP/1.1\r\nHost: {target}\r\nProxy-Connection: Keep-Alive\r\n\r\n"
    );
    tcp.write_all(req.as_bytes()).await?;
    tcp.flush().await?;

    // 代理只回一行状态 + 若干响应头，读到空行为止；超过 8KB 就当它坏了
    let mut head = Vec::with_capacity(256);
    let mut buf = [0u8; 256];
    loop {
        let n = tokio::time::timeout(timeout, tcp.read(&mut buf))
            .await
            .map_err(|_| timed_out(format!("代理 {addr} 没回 CONNECT 响应"), timeout.as_secs()))??;
        if n == 0 {
            return Err(io::Error::new(
                io::ErrorKind::ConnectionAborted,
                format!("代理 {addr} 直接断开了"),
            ));
        }
        head.extend_from_slice(&buf[..n]);
        if head.windows(4).any(|w| w == b"\r\n\r\n") {
            break;
        }
        if head.len() > 8192 {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "代理的响应头太长，不像正常 HTTP 代理".to_string(),
            ));
        }
    }
    let text = String::from_utf8_lossy(&head);
    let code = text
        .split_whitespace()
        .nth(1)
        .and_then(|c| c.parse::<u16>().ok())
        .unwrap_or(0);
    if code != 200 {
        let first = text.lines().next().unwrap_or("").trim().to_string();
        return Err(io::Error::new(
            io::ErrorKind::PermissionDenied,
            format!("代理拒绝连 {target}：{first}"),
        ));
    }
    let _ = tcp.set_nodelay(true);
    Ok(tcp)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_http_proxy() {
        assert_eq!(split_proxy("http://127.0.0.1:7897"), Some(("127.0.0.1".into(), 7897)));
        assert_eq!(split_proxy("127.0.0.1:7897/"), Some(("127.0.0.1".into(), 7897)));
        assert_eq!(split_proxy("proxy.lan"), Some(("proxy.lan".into(), 8080)));
        assert_eq!(split_proxy("  "), None);
    }

    #[test]
    fn socks_is_rejected_clearly() {
        let rt = tokio::runtime::Builder::new_current_thread().enable_all().build().unwrap();
        let err = rt
            .block_on(open(Some("socks5://127.0.0.1:7898"), "imap.gmail.com", 993, Duration::from_secs(1)))
            .unwrap_err();
        assert!(err.to_string().contains("HTTP 代理"));
    }

    #[test]
    fn empty_proxy_means_direct() {
        // 连本机一个必然没人监听的端口：只验证报错不是「代理地址看不懂」
        let rt = tokio::runtime::Builder::new_current_thread().enable_all().build().unwrap();
        let err = rt
            .block_on(open(None, "127.0.0.1", 9, Duration::from_secs(1)))
            .unwrap_err();
        assert!(!err.to_string().contains("代理地址"));
    }
}
