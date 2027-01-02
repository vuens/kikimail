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

pub(crate) type TlsStream = tokio_rustls::client::TlsStream<TcpStream>;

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
            // 这个账户自己填了代理就用自己的，没填才跟系统代理
            proxy: if a.proxy.trim().is_empty() {
                crate::proxyconn::active_proxy()
            } else {
                Some(a.proxy.trim().to_string())
            },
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

/// 亮明身份：网易（163 / 126 / yeah）这类服务商不认没声明客户端身份的连接——
/// 登录能过，但一 SELECT 就回 "Unsafe Login. Please contact kefu@…"，
/// 表现就是「添加账户成功、收件箱却永远空着」。ID 只是报个名字，
/// 不支持的服务器会回 BAD，忽略即可。
async fn declare_client(session: &mut async_imap::Session<TlsStream>) {
    let _ = session
        .run_command_and_check_ok("ID (\"name\" \"KikiMail\" \"version\" \"1.5\" \"vendor\" \"KikiMail\")")
        .await;
}

/// 连上并登录；OAuth 账号走 XOAUTH2，其余走普通的 LOGIN
pub(crate) async fn login(cfg: &ImapConfig, stream: TlsStream) -> Result<async_imap::Session<TlsStream>> {
    let client = Client::new(stream);
    if let Some(refresh) = &cfg.refresh {
        let token = crate::oauth::token_from_refresh(refresh).map_err(Error::Config)?;
        let payload = crate::oauth::xoauth2_string(&cfg.user, &token.access_token);
        let said = std::sync::Arc::new(std::sync::Mutex::new(String::new()));
        let auth = Xoauth2 { payload, sent: false, said: said.clone() };
        let mut session = client.authenticate("XOAUTH2", auth).await.map_err(|(e, _)| {
            let extra = said.lock().map(|s| s.trim().to_string()).unwrap_or_default();
            if extra.is_empty() {
                Error::Imap(format!("OAuth 认证失败：{e}（token 没通过服务器校验，重新授权一次）"))
            } else {
                Error::Imap(format!("OAuth 认证失败：服务器说 {extra}"))
            }
        })?;
        declare_client(&mut session).await;
        return Ok(session);
    }
    let mut session = client
        .login(cfg.user.clone(), cfg.pass.clone())
        .await
        .map_err(|(e, _)| Error::Imap(format!("登录失败：{e}")))?;
    declare_client(&mut session).await;
    Ok(session)
}

pub(crate) async fn connect(cfg: &ImapConfig) -> Result<TlsStream> {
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
        .map_err(|e| Error::Imap(format!(
            "TLS 握手失败：{e}（多半是网络或代理这一下抖了，隔几秒再收一次通常就好）"
        )))?;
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

/// 改文件夹名（IMAP RENAME）。子文件夹服务器会跟着改，本地也要按前缀跟着改。
pub async fn rename_folder(cfg: &ImapConfig, old: &str, new: &str) -> Result<()> {
    let stream = connect(cfg).await?;
    let mut session = login(cfg, stream).await?;
    let r = session
        .rename(old, new)
        .await
        .map_err(|e| Error::Imap(format!("改文件夹名失败：{e}")));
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

/// 把「已读 / 未读」推回服务器：UID STORE +FLAGS.SILENT (\Seen) 或 -FLAGS。
///
/// 不推的话，下一轮同步又会把服务器的「未读」盖回本地，小窗就会反复弹同一批信。
pub async fn push_seen(cfg: &ImapConfig, mailbox: &str, uids: &[u32], seen: bool) -> Result<usize> {
    if uids.is_empty() {
        return Ok(0);
    }
    let stream = connect(cfg).await?;
    let mut session = login(cfg, stream).await?;
    let mut done = 0usize;
    let op = if seen {
        "+FLAGS.SILENT (\\Seen)"
    } else {
        "-FLAGS.SILENT (\\Seen)"
    };
    let r = async {
        session
            .select(mailbox)
            .await
            .map_err(|e| Error::Imap(format!("SELECT {mailbox} 失败：{e}")))?;
        for uid in uids {
            // 同删除：一封一封发，兼容性最好
            if session.uid_store(&format!("{uid}"), op).await.is_ok() {
                done += 1;
            }
        }
        Ok::<(), Error>(())
    }
    .await;
    let _ = session.logout().await;
    r?;
    Ok(done)
}

/// 把「星标」推回服务器：UID STORE +FLAGS.SILENT (\Flagged) 或 -FLAGS。
///
/// 只改本地的话，下一轮同步会拿服务器的 flags 覆盖回来（`upsert` 里 flagged 是直接覆盖的），
/// 用户在客户端点的星标就等于白点——重收一次邮件就没了。
pub async fn push_flag(
    cfg: &ImapConfig,
    mailbox: &str,
    uids: &[u32],
    flagged: bool,
) -> Result<usize> {
    if uids.is_empty() {
        return Ok(0);
    }
    let stream = connect(cfg).await?;
    let mut session = login(cfg, stream).await?;
    let mut done = 0usize;
    let op = if flagged {
        "+FLAGS.SILENT (\\Flagged)"
    } else {
        "-FLAGS.SILENT (\\Flagged)"
    };
    let r = async {
        session
            .select(mailbox)
            .await
            .map_err(|e| Error::Imap(format!("SELECT {mailbox} 失败：{e}")))?;
        for uid in uids {
            if session.uid_store(&format!("{uid}"), op).await.is_ok() {
                done += 1;
            }
        }
        Ok::<(), Error>(())
    }
    .await;
    let _ = session.logout().await;
    r?;
    Ok(done)
}

/// 把标签写到服务器：Gmail 走原生 `X-GM-LABELS`（网页端/手机端都能看到），
/// 其它服务器退回自定义关键字 `FLAGS`。
///
/// 标签名一律先转 IMAP 修改版 UTF-7（纯 ASCII）——Gmail 对中文 atom 直接 BAD，
/// 而它自己存标签用的也正是这个编码，转过去正好与既有标签同名。
pub async fn push_labels(
    cfg: &ImapConfig,
    mailbox: &str,
    uids: &[u32],
    add: &[String],
    remove: &[String],
) -> Result<usize> {
    if uids.is_empty() || (add.is_empty() && remove.is_empty()) {
        return Ok(0);
    }
    let stream = connect(cfg).await?;
    let mut session = login(cfg, stream).await?;
    let gmail = session
        .capabilities()
        .await
        .map(|caps| caps.has_str("X-GM-EXT-1"))
        .unwrap_or(false);
    let mut done = 0usize;
    let r = async {
        session
            .select(mailbox)
            .await
            .map_err(|e| Error::Imap(format!("SELECT {mailbox} 失败：{e}")))?;
        let head = if gmail { "X-GM-LABELS" } else { "FLAGS.SILENT" };
        let mut steps: Vec<(String, bool)> = Vec::new();
        if !add.is_empty() {
            steps.push((format!("({})", label_list(add)), true));
        }
        if !remove.is_empty() {
            steps.push((format!("({})", label_list(remove)), false));
        }
        for uid in uids {
            let mut ok = false;
            for (list, plus) in &steps {
                let q = format!("{}{head} {list}", if *plus { "+" } else { "-" });
                if session.uid_store(&uid.to_string(), &q).await.is_ok() {
                    ok = true;
                }
            }
            if ok {
                done += 1;
            }
        }
        Ok::<(), Error>(())
    }
    .await;
    let _ = session.logout().await;
    r?;
    Ok(done)
}

/// `("订阅" "账单")`——名字先转纯 ASCII 的 UTF-7，再套引号转义。
fn label_list(names: &[String]) -> String {
    names
        .iter()
        .map(|n| {
            let enc = crate::folders::utf7_encode(n.trim());
            format!("\"{}\"", enc.replace('\\', "\\\\").replace('"', "\\\""))
        })
        .collect::<Vec<_>>()
        .join(" ")
}

/// 只回读若干封的 FLAGS（不下载正文），诊断/核对「已读是否真的写到服务器」用。
pub async fn fetch_flags(
    cfg: &ImapConfig,
    mailbox: &str,
    uids: &[u32],
) -> Result<Vec<(u32, bool, bool)>> {
    if uids.is_empty() {
        return Ok(Vec::new());
    }
    let stream = connect(cfg).await?;
    let mut session = login(cfg, stream).await?;
    let mut out: Vec<(u32, bool, bool)> = Vec::new();
    let r = async {
        session
            .select(mailbox)
            .await
            .map_err(|e| Error::Imap(format!("SELECT {mailbox} 失败：{e}")))?;
        let set = uids
            .iter()
            .map(|u| u.to_string())
            .collect::<Vec<_>>()
            .join(",");
        let mut fetches = session
            .uid_fetch(&set, "(UID FLAGS)")
            .await
            .map_err(|e| Error::Imap(format!("UID FETCH FLAGS 失败：{e}")))?;
        while let Some(item) = fetches.next().await {
            let f = item.map_err(|e| Error::Imap(format!("UID FETCH FLAGS 读取失败：{e}")))?;
            let Some(uid) = f.uid else { continue };
            let mut seen = false;
            let mut flagged = false;
            for flag in f.flags() {
                match flag {
                    async_imap::types::Flag::Seen => seen = true,
                    async_imap::types::Flag::Flagged => flagged = true,
                    _ => {}
                }
            }
            out.push((uid, seen, flagged));
        }
        Ok::<(), Error>(())
    }
    .await;
    let _ = session.logout().await;
    r?;
    Ok(out)
}

/// 服务器这个文件夹里全部 uid（UID SEARCH ALL）。跟本地 uid 一比就知道有没有漏收。
pub async fn all_uids(cfg: &ImapConfig, mailbox: &str) -> Result<Vec<u32>> {
    let stream = connect(cfg).await?;
    let mut session = login(cfg, stream).await?;
    let r = async {
        session
            .select(mailbox)
            .await
            .map_err(|e| Error::Imap(format!("SELECT {mailbox} 失败：{e}")))?;
        let mut set = session
            .uid_search("ALL")
            .await
            .map_err(|e| Error::Imap(format!("UID SEARCH {mailbox} 失败：{e}")))?
            .into_iter()
            .collect::<Vec<u32>>();
        set.sort_unstable();
        Ok::<Vec<u32>, Error>(set)
    }
    .await;
    let _ = session.logout().await;
    r
}

/// 只取「服务器上有、本地还没有」的那批邮件（全量收取/补齐历史用），**分批回调**。
///
/// 先用 UID SEARCH ALL 拿服务端全部 uid，跟本地已有的一比，缺哪些才 FETCH 哪些：
/// 这样收几千封历史时后续每轮几乎不下载任何正文。
/// 每批 200 封（一条命令塞太多 uid 服务器会拒），拉完一批立刻交给 `on_batch` 落库，
/// 所以内存里同时只有一批正文，调用方也能边收边报进度。
/// `limit == 0` 表示缺多少拉多少，大于 0 时只拉最新的 `limit` 封。
///
/// 返回 `(拉下来的封数, 服务器上这个夹子的全部 uid)`：后者给调用方做「服务器已经没有了」
/// 的核对用（别为了拿一份 uid 再登一次服务器）。
pub async fn fetch_missing_batched<F>(
    cfg: &ImapConfig,
    mailbox: &str,
    known: &std::collections::HashSet<u32>,
    limit: u32,
    mut on_batch: F,
) -> Result<(usize, Vec<u32>)>
where
    F: FnMut(Vec<RemoteMail>),
{
    let stream = connect(cfg).await?;
    let mut session = login(cfg, stream).await?;
    let r = async {
        let info = session
            .select(mailbox)
            .await
            .map_err(|e| Error::Imap(format!("SELECT {mailbox} 失败：{e}")))?;
        if info.exists == 0 {
            return Ok::<(usize, Vec<u32>), Error>((0, Vec::new()));
        }
        let all_set = session
            .uid_search("ALL")
            .await
            .map_err(|e| Error::Imap(format!("UID SEARCH {mailbox} 失败：{e}")))?;
        let all: Vec<u32> = all_set.iter().copied().collect();
        let mut missing: Vec<u32> = all_set.iter().filter(|u| !known.contains(u)).copied().collect();
        missing.sort_unstable();
        if limit > 0 && missing.len() as u32 > limit {
            // 只要最新的 limit 封：uid 递增，砍掉前面老的
            missing = missing.split_off(missing.len() - limit as usize);
        }
        let mut done = 0usize;
        for chunk in missing.chunks(200) {
            let set = chunk
                .iter()
                .map(|u| u.to_string())
                .collect::<Vec<_>>()
                .join(",");
            let mut fetches = session
                .uid_fetch(&set, "(UID FLAGS RFC822.SIZE BODY.PEEK[])")
                .await
                .map_err(|e| Error::Imap(format!("UID FETCH 失败：{e}")))?;
            let mut batch: Vec<RemoteMail> = Vec::with_capacity(chunk.len());
            while let Some(item) = fetches.next().await {
                let f = item.map_err(|e| Error::Imap(format!("UID FETCH 读取失败：{e}")))?;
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
                batch.push(RemoteMail {
                    uid,
                    size: f.size.unwrap_or(0),
                    seen,
                    flagged,
                    raw: f.body().map(|b| b.to_vec()).unwrap_or_default(),
                });
            }
            done += batch.len();
            if !batch.is_empty() {
                // 最新的在前面，跟 fetch_newest 的顺序保持一致
                batch.sort_by(|a, b| b.uid.cmp(&a.uid));
                on_batch(batch);
            }
        }
        Ok((done, all))
    }
    .await;
    let _ = session.logout().await;
    r
}

/// 一轮增量同步的全部网络动作：**同一条连接**里 SELECT → 取最新 `count` 封的头
/// （只 UID/FLAGS/SIZE，不下载正文）→ 只对 `known` 里没有的那些 uid 取正文。
///
/// 为什么要挤在一条连接里：Gmail、Outlook 一次登录+代理隧道就要二十多秒，
/// 多登一次比多传几 MB 还贵。以前「收一次 LIST、再收一次正文」两趟登录，
/// 十几个文件夹走下来一轮要十几分钟，定时器每分钟一轮根本追不上，越叠越卡。
///
/// 返回 `(这一批的头, 缺的正文)`；align 顺序照旧（uid 从新到旧）。
pub async fn fetch_window(
    cfg: &ImapConfig,
    mailbox: &str,
    count: u32,
    known: &std::collections::HashSet<u32>,
) -> Result<(Vec<(u32, bool, bool, u32)>, Vec<RemoteMail>)> {
    let stream = connect(cfg).await?;
    let mut session = login(cfg, stream).await?;
    let mut heads: Vec<(u32, bool, bool, u32)> = Vec::new();
    let mut mails: Vec<RemoteMail> = Vec::new();
    let r = async {
        let info = session
            .select(mailbox)
            .await
            .map_err(|e| Error::Imap(format!("SELECT {mailbox} 失败：{e}")))?;
        let exists = info.exists;
        if exists == 0 {
            return Ok::<(), Error>(());
        }
        let first = if count == 0 { 1 } else { exists.saturating_sub(count).max(1) };
        let mut a = first;
        while a <= exists {
            let b = (a + 199).min(exists);
            let range = format!("{a}:{b}");
            let mut fetches = session
                .fetch(&range, "(UID FLAGS RFC822.SIZE)")
                .await
                .map_err(|e| Error::Imap(format!("FETCH 头部失败：{e}")))?;
            while let Some(item) = fetches.next().await {
                let f = item.map_err(|e| Error::Imap(format!("FETCH 头部读取失败：{e}")))?;
                let Some(uid) = f.uid else { continue };
                let mut seen = false;
                let mut flagged = false;
                for flag in f.flags() {
                    match flag {
                        async_imap::types::Flag::Seen => seen = true,
                        async_imap::types::Flag::Flagged => flagged = true,
                        _ => {}
                    }
                }
                heads.push((uid, seen, flagged, f.size.unwrap_or(0)));
            }
            a = b + 1;
        }
        // 只把本地没有的那几封的正文拉下来
        let mut need: Vec<u32> = heads
            .iter()
            .filter(|(u, _, _, _)| !known.contains(u))
            .map(|(u, _, _, _)| *u)
            .collect();
        need.sort_unstable();
        for chunk in need.chunks(200) {
            let set = chunk
                .iter()
                .map(|u| u.to_string())
                .collect::<Vec<_>>()
                .join(",");
            let mut fetches = session
                .uid_fetch(&set, "(UID FLAGS RFC822.SIZE BODY.PEEK[])")
                .await
                .map_err(|e| Error::Imap(format!("UID FETCH 正文失败：{e}")))?;
            while let Some(item) = fetches.next().await {
                let f = item.map_err(|e| Error::Imap(format!("UID FETCH 正文读取失败：{e}")))?;
                let Some(uid) = f.uid else { continue };
                let mut seen = false;
                let mut flagged = false;
                for flag in f.flags() {
                    match flag {
                        async_imap::types::Flag::Seen => seen = true,
                        async_imap::types::Flag::Flagged => flagged = true,
                        _ => {}
                    }
                }
                mails.push(RemoteMail {
                    uid,
                    size: f.size.unwrap_or(0),
                    seen,
                    flagged,
                    raw: f.body().map(|b| b.to_vec()).unwrap_or_default(),
                });
            }
        }
        Ok::<(), Error>(())
    }
    .await;
    let _ = session.logout().await;
    r?;
    heads.sort_by(|a, b| b.0.cmp(&a.0));
    mails.sort_by(|a, b| b.uid.cmp(&a.uid));
    Ok((heads, mails))
}

/// 只读「最新 `count` 封」的 uid / flags / 大小，**不下载正文**。
///
/// 增量收信每分钟都要跑一趟：老信已经在本库里，正文再下一遍纯属白烧流量
/// （一家 Gmail 收件箱 50 封正文就有几 MB，一分钟一轮很吓人，也容易被服务器限流）。
/// 所以增量分两步——先拿这一批的头，缺哪封再单独去取正文（`fetch_bodies`）。
pub async fn fetch_newest_flags(
    cfg: &ImapConfig,
    mailbox: &str,
    count: u32,
) -> Result<Vec<(u32, bool, bool, u32)>> {
    let stream = connect(cfg).await?;
    let mut session = login(cfg, stream).await?;
    let mut out: Vec<(u32, bool, bool, u32)> = Vec::new();
    let r = async {
        let info = session
            .select(mailbox)
            .await
            .map_err(|e| Error::Imap(format!("SELECT {mailbox} 失败：{e}")))?;
        let exists = info.exists;
        if exists == 0 {
            return Ok::<(), Error>(());
        }
        let first = if count == 0 { 1 } else { exists.saturating_sub(count).max(1) };
        let mut a = first;
        while a <= exists {
            let b = (a + 199).min(exists);
            let range = format!("{a}:{b}");
            let mut fetches = session
                .fetch(&range, "(UID FLAGS RFC822.SIZE)")
                .await
                .map_err(|e| Error::Imap(format!("FETCH 头部失败：{e}")))?;
            while let Some(item) = fetches.next().await {
                let f = item.map_err(|e| Error::Imap(format!("FETCH 头部读取失败：{e}")))?;
                let Some(uid) = f.uid else { continue };
                let mut seen = false;
                let mut flagged = false;
                for flag in f.flags() {
                    match flag {
                        async_imap::types::Flag::Seen => seen = true,
                        async_imap::types::Flag::Flagged => flagged = true,
                        _ => {}
                    }
                }
                out.push((uid, seen, flagged, f.size.unwrap_or(0)));
            }
            a = b + 1;
        }
        Ok::<(), Error>(())
    }
    .await;
    let _ = session.logout().await;
    r?;
    out.sort_by(|a, b| b.0.cmp(&a.0));
    Ok(out)
}

/// 按 uid 精确下载正文（只下本地缺的那几封），每 200 封一批，服务器才不会拒。
pub async fn fetch_bodies(cfg: &ImapConfig, mailbox: &str, uids: &[u32]) -> Result<Vec<RemoteMail>> {
    if uids.is_empty() {
        return Ok(Vec::new());
    }
    let stream = connect(cfg).await?;
    let mut session = login(cfg, stream).await?;
    let mut out: Vec<RemoteMail> = Vec::new();
    let r = async {
        session
            .select(mailbox)
            .await
            .map_err(|e| Error::Imap(format!("SELECT {mailbox} 失败：{e}")))?;
        for chunk in uids.chunks(200) {
            let set = chunk
                .iter()
                .map(|u| u.to_string())
                .collect::<Vec<_>>()
                .join(",");
            let mut fetches = session
                .uid_fetch(&set, "(UID FLAGS RFC822.SIZE BODY.PEEK[])")
                .await
                .map_err(|e| Error::Imap(format!("UID FETCH 正文失败：{e}")))?;
            while let Some(item) = fetches.next().await {
                let f = item.map_err(|e| Error::Imap(format!("UID FETCH 正文读取失败：{e}")))?;
                let Some(uid) = f.uid else { continue };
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
        Ok::<(), Error>(())
    }
    .await;
    let _ = session.logout().await;
    r?;
    out.sort_by(|a, b| b.uid.cmp(&a.uid));
    Ok(out)
}

/// 取某个文件夹里最新的 `count` 封（按服务器顺序，也就是从旧到新里的最后 count 封）；
/// `count == 0` 表示全量，从第 1 封一直取到最后一封。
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
    // 全量时一次 FETCH 几千封，服务端容易直接拒（一条命令的响应体太大），
    // 所以按序号分批拉，每批 200 封；增量收取一般一批就完了。
    let first = if count == 0 { 1 } else { exists.saturating_sub(count).max(1) };
    let mut out = Vec::new();
    let mut a = first;
    while a <= exists {
        let b = (a + 199).min(exists);
        let range = format!("{a}:{b}");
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
        a = b + 1;
    }
    let _ = session.logout().await;
    // 服务器一般从旧到新给，这里按 uid 倒序，最新的在前面
    out.sort_by(|a, b| b.uid.cmp(&a.uid));
    Ok(out)
}

