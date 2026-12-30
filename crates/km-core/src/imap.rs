//! IMAP 客户端（TLS，纯 Rust：tokio + rustls + async-imap）。
//!
//! 这一层只管「连上去、列文件夹、取最近若干封原始邮件」，不碰数据库；
//! 解析和落库在 `sync` 里做，这样将来 Tauri 端可以在后台线程里跑同样的流程。

use std::sync::Arc;

use async_imap::Client;
use futures::StreamExt;
use tokio::net::TcpStream;
use tokio_rustls::{rustls, TlsConnector};

use crate::error::{Error, Result};
use crate::folders;
use crate::model::{Account, RemoteFolder, RemoteMail};

type TlsStream = tokio_rustls::client::TlsStream<TcpStream>;

/// 连服务器需要的最小信息（从账号表来）
#[derive(Debug, Clone)]
pub struct ImapConfig {
    pub host: String,
    pub port: u16,
    pub user: String,
    pub pass: String,
    /// 微软 OAuth 账号的 refresh_token；有值就用 XOAUTH2 认证，不用密码
    pub refresh: Option<String>,
    /// HTTP 代理（`http://127.0.0.1:7897`）。国内网络直连 993 一律超时，
    /// 收信必须靠它打隧道；None 表示直连。
    pub proxy: Option<String>,
}

impl ImapConfig {
    pub fn from_account(a: &Account) -> Self {
        let refresh = crate::oauth::refresh_of(&a.oauth, &a.oauth_secret);
        Self {
            host: a.imap_host.clone(),
            port: a.imap_port,
            user: if a.username.is_empty() { a.email.clone() } else { a.username.clone() },
            pass: if refresh.is_some() { String::new() } else { a.secret.clone() },
            refresh,
            proxy: crate::proxyconn::active_proxy(),
        }
    }
}

/// XOAUTH2：服务端先发一个空 challenge，客户端回 `user=…\x01auth=Bearer …\x01\x01`；
/// 如果 token 不对，服务端会带着错误描述再发一次 challenge，这时回空串结束握手。
/// 那个错误描述要留下来——不然接口只报一句「连接被关掉」，看不出到底是哪一步不认。
struct Xoauth2 {
    payload: String,
    sent: bool,
    said: std::sync::Arc<std::sync::Mutex<String>>,
}

impl async_imap::Authenticator for Xoauth2 {
    type Response = String;

    fn process(&mut self, challenge: &[u8]) -> String {
        if self.sent {
            if let Ok(mut s) = self.said.lock() {
                *s = String::from_utf8_lossy(challenge).to_string();
            }
            String::new()
        } else {
            self.sent = true;
            self.payload.clone()
        }
    }
}

/// 连上并登录；OAuth 账号走 XOAUTH2，其余走普通的 LOGIN
async fn login(cfg: &ImapConfig, stream: TlsStream) -> Result<async_imap::Session<TlsStream>> {
    let client = Client::new(stream);
    if let Some(refresh) = &cfg.refresh {
        let token = crate::oauth::token_from_refresh(refresh).map_err(Error::Config)?;
        let payload = crate::oauth::xoauth2_string(&cfg.user, &token.access_token);
        let said = std::sync::Arc::new(std::sync::Mutex::new(String::new()));
        let auth = Xoauth2 { payload, sent: false, said: said.clone() };
        return client.authenticate("XOAUTH2", auth).await.map_err(|(e, _)| {
            let extra = said.lock().map(|s| s.trim().to_string()).unwrap_or_default();
            if extra.is_empty() {
                Error::Imap(format!("OAuth 认证失败：{e}（token 没通过服务器校验，重新授权一次）"))
            } else {
                Error::Imap(format!("OAuth 认证失败：服务器说 {extra}"))
            }
        });
    }
    client
        .login(cfg.user.clone(), cfg.pass.clone())
        .await
        .map_err(|(e, _)| Error::Imap(format!("登录失败：{e}")))
}

async fn connect(cfg: &ImapConfig) -> Result<TlsStream> {
    if cfg.host.trim().is_empty() {
        return Err(Error::Config("没有填 IMAP 服务器地址".into()));
    }
    let mut roots = rustls::RootCertStore::empty();
    roots.extend(webpki_roots::TLS_SERVER_ROOTS.iter().cloned());
    let tls_cfg = rustls::ClientConfig::builder()
        .with_root_certificates(roots)
        .with_no_client_auth();
    let connector = TlsConnector::from(Arc::new(tls_cfg));

    let tcp = crate::proxyconn::open(
        cfg.proxy.as_deref(),
        &cfg.host,
        cfg.port,
        std::time::Duration::from_secs(25),
    )
    .await
    .map_err(|e| Error::Imap(format!("连不上 {}:{}：{e}", cfg.host, cfg.port)))?;
    let _ = tcp.set_nodelay(true);
    let server_name = rustls::pki_types::ServerName::try_from(cfg.host.clone())
        .map_err(|_| Error::Config(format!("服务器名不合法：{}", cfg.host)))?;
    let mut tls = connector
        .connect(server_name, tcp)
        .await
        .map_err(|e| Error::Imap(format!("TLS 握手失败：{e}（证书/网络问题）")))?;
    // 先把服务器问候语（`* OK ...`）读掉再交给 async-imap。
    // 微软的服务器会把问候语和 `+` 续行挤在同一个 TLS 记录里发，async-imap 自己没先读问候语，
    // 一上来就发 AUTHENTICATE，收到这一坨以后解析就乱了，最后只能看到「连接被关掉」。
    read_greeting(&mut tls).await?;
    Ok(tls)
}

/// 读一行服务器问候语（到 `\n` 为止），顺便确认它是以 `*` 开头的正常问候
async fn read_greeting(stream: &mut TlsStream) -> Result<()> {
    use tokio::io::AsyncReadExt;
    let mut line: Vec<u8> = Vec::new();
    let mut one = [0u8; 1];
    loop {
        let n = stream
            .read(&mut one)
            .await
            .map_err(|e| Error::Imap(format!("读服务器问候语失败：{e}")))?;
        if n == 0 {
            return Err(Error::Imap("服务器没发问候语就断开了连接".into()));
        }
        if one[0] == b'\n' {
            break;
        }
        if one[0] != b'\r' {
            line.push(one[0]);
        }
        if line.len() > 8192 {
            break;
        }
    }
    let text = String::from_utf8_lossy(&line);
    if !text.trim_start().starts_with('*') {
        return Err(Error::Imap(format!("服务器问候语看不懂：{}", text.trim())));
    }
    Ok(())
}

/// 新建文件夹（IMAP CREATE）。名字用服务器那边的原样写法（Gmail 的自定义标签就是名字本身）。
pub async fn create_folder(cfg: &ImapConfig, name: &str) -> Result<()> {
    let stream = connect(cfg).await?;
    let mut session = login(cfg, stream).await?;
    let r = session
        .create(name)
        .await
        .map_err(|e| Error::Imap(format!("建文件夹失败：{e}")));
    let _ = session.logout().await;
    r
}

/// 删文件夹（IMAP DELETE）。服务器那边整目录都没了，本地这边也要跟着清。
pub async fn delete_folder(cfg: &ImapConfig, name: &str) -> Result<()> {
    let stream = connect(cfg).await?;
    let mut session = login(cfg, stream).await?;
    let r = session
        .delete(name)
        .await
        .map_err(|e| Error::Imap(format!("删文件夹失败：{e}")));
    let _ = session.logout().await;
    r
}

/// 列文件夹
pub async fn list_folders(cfg: &ImapConfig) -> Result<Vec<RemoteFolder>> {
    let stream = connect(cfg).await?;
    let mut session = login(cfg, stream).await?;

    let mut out: Vec<RemoteFolder> = Vec::new();
    {
        let mut list = session
            .list(None, Some("*"))
            .await
            .map_err(|e| Error::Imap(format!("LIST 失败：{e}")))?;
        while let Some(item) = list.next().await {
            let item = item.map_err(|e| Error::Imap(format!("LIST 读取失败：{e}")))?;
            let raw_name = item.name().to_string();
            let attrs = format!("{:?}", item.attributes());
            if folders::is_container(&raw_name, &attrs) {
                continue;
            }
            let role = folders::role_for(&raw_name, &attrs);
            let display = folders::display_for(&raw_name, &role);
            out.push(RemoteFolder { name: raw_name, display, role });
        }
    }
    let _ = session.logout().await;
    Ok(out)
}

/// 把本地已经删掉的邮件真正从服务器删掉：UID STORE +FLAGS(\Deleted) 再 EXPUNGE。
///
/// 只对调用方给的 uid 列表动手，一次连一次断；返回真正处理过的条数。
pub async fn push_deletes(cfg: &ImapConfig, mailbox: &str, uids: &[u32]) -> Result<usize> {
    if uids.is_empty() {
        return Ok(0);
    }
    let stream = connect(cfg).await?;
    let mut session = login(cfg, stream).await?;
    let mut done = 0usize;
    let r = async {
        session
            .select(mailbox)
            .await
            .map_err(|e| Error::Imap(format!("SELECT {mailbox} 失败：{e}")))?;
        for uid in uids {
            // 一封一封来：UID STORE 的集合写法在各家实现上差别挺大，单发最稳
            let set = format!("{uid}");
            if session
                .uid_store(&set, "+FLAGS.SILENT (\\Deleted)")
                .await
                .is_ok()
            {
                done += 1;
            }
        }
        let _ = session.expunge().await;
        Ok::<(), Error>(())
    }
    .await;
    let _ = session.logout().await;
    r?;
    Ok(done)
}

/// 取某个文件夹里最新的 `count` 封（按服务器顺序，也就是从旧到新里的最后 count 封）
pub async fn fetch_newest(cfg: &ImapConfig, mailbox: &str, count: u32) -> Result<Vec<RemoteMail>> {
    let stream = connect(cfg).await?;
    let mut session = login(cfg, stream).await?;

    let mailbox_info = session
        .select(mailbox)
        .await
        .map_err(|e| Error::Imap(format!("SELECT {mailbox} 失败：{e}")))?;
    let exists = mailbox_info.exists;
    if exists == 0 {
        let _ = session.logout().await;
        return Ok(Vec::new());
    }
    let start = exists.saturating_sub(count).max(1);
    let range = if count == 0 { format!("{start}:*") } else { format!("{start}:{exists}") };

    let mut out = Vec::new();
    {
        let mut fetches = session
            .fetch(range, "(UID FLAGS RFC822.SIZE BODY.PEEK[])")
            .await
            .map_err(|e| Error::Imap(format!("FETCH 失败：{e}")))?;
        while let Some(item) = fetches.next().await {
            let f = item.map_err(|e| Error::Imap(format!("FETCH 读取失败：{e}")))?;
            let uid = match f.uid {
                Some(u) => u,
                None => continue,
            };
            let mut seen = false;
            let mut flagged = false;
            for flag in f.flags() {
                match flag {
                    async_imap::types::Flag::Seen => seen = true,
                    async_imap::types::Flag::Flagged => flagged = true,
                    _ => {}
                }
            }
            out.push(RemoteMail {
                uid,
                size: f.size.unwrap_or(0),
                seen,
                flagged,
                raw: f.body().map(|b| b.to_vec()).unwrap_or_default(),
            });
        }
    }
    let _ = session.logout().await;
    // 服务器一般从旧到新给，这里按 uid 倒序，最新的在前面
    out.sort_by(|a, b| b.uid.cmp(&a.uid));
    Ok(out)
}
