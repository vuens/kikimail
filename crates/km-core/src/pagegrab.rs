//! 「获取」的第二种情况：有些邮件（云票 `fp.bwjf.cn`、电子发票平台那类）
//! 正文里给的链接打开是一个网页，文件得在**网页里点「下载PDF文件」**才有——
//! 静态抓链接永远抓不到。
//!
//! 这里的做法：起一个不显示窗口的无头 Edge/Chrome（用户桌面看不到任何东西），
//! 用 DevTools 协议把页面渲染出来，找出页面上的「下载」按钮逐个点掉，
//! 把浏览器落到磁盘上的文件读回来，当成这封邮件的附件。

use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant};

use serde_json::{json, Value};

use crate::{Error, Result};

/// 一次最多从页面上抓这么多个文件（一般发票就是 PDF/XML/OFD 三个）
const MAX_PAGE_FILES: usize = 6;
/// 单个文件上限
const MAX_PAGE_BYTES: u64 = 40 * 1024 * 1024;
/// 等页面把按钮渲染出来最多等这么久。页面早就加载完了还一个「下载」都找不到，
/// 说明这页根本没按钮，没必要傻等 25 秒（试过好几个发票页，按钮 1~3 秒就出来了）。
const RENDER_WAIT: Duration = Duration::from_secs(15);
/// 页面加载完之后再给这么久渲染「下载」按钮（单页应用要等接口回来才画出来），
/// 这段时间里一个按钮都扫不到就认为这页没有，直接放掉。发票页实测按钮 2~4 秒出来。
const IDLE_GIVE_UP: Duration = Duration::from_millis(5000);
/// 点了一个按钮之后，等文件落地最多等这么久
const FILE_WAIT: Duration = Duration::from_secs(15);

/// 从页面上下回来的一个文件
pub struct PageFile {
    pub name: String,
    pub ctype: String,
    pub bytes: Vec<u8>,
}

/// 按扩展名给 Content-Type（后面入库、双击打开都看它）
fn ctype_of_name(name: &str) -> String {
    let low = name.to_ascii_lowercase();
    if low.ends_with(".pdf") {
        "application/pdf"
    } else if low.ends_with(".ofd") {
        "application/ofd"
    } else if low.ends_with(".xml") {
        "text/xml"
    } else if low.ends_with(".zip") {
        "application/zip"
    } else if low.ends_with(".png") {
        "image/png"
    } else if low.ends_with(".jpg") || low.ends_with(".jpeg") {
        "image/jpeg"
    } else {
        "application/octet-stream"
    }
    .to_string()
}

/// 找一个本机装着的 Chromium 内核浏览器（Edge 一定有，没 Edge 再试 Chrome）
fn find_browser() -> Option<PathBuf> {
    let mut cands: Vec<PathBuf> = Vec::new();
    for root in ["PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"] {
        if let Ok(base) = std::env::var(root) {
            let b = PathBuf::from(base);
            cands.push(b.join(r"Microsoft\Edge\Application\msedge.exe"));
            cands.push(b.join(r"Google\Chrome\Application\chrome.exe"));
        }
    }
    cands.push(PathBuf::from(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"));
    cands.push(PathBuf::from(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"));
    cands.into_iter().find(|p| p.is_file())
}

/// 要一个空闲端口给调试口用（让系统分配，绑完立刻放掉）
fn free_port() -> Result<u16> {
    let l = std::net::TcpListener::bind("127.0.0.1:0")
        .map_err(|e| Error::Other(format!("要不到端口：{e}")))?;
    let p = l.local_addr().map(|a| a.port()).unwrap_or(0);
    drop(l);
    if p == 0 {
        return Err(Error::Other("要不到端口".into()));
    }
    Ok(p)
}

/// 无头浏览器的收尾：不管中间怎么退出，都把这个进程和它的临时目录清干净
struct EdgeGuard {
    child: Child,
    dir: PathBuf,
}

impl Drop for EdgeGuard {
    fn drop(&mut self) {
        // Edge 是"主进程 + 一堆子进程"的：只 kill 主进程，子进程会留在后台。
        // 用 taskkill /T 把整棵进程树收掉，用户任务管理器里不会多出一堆 msedge。
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            let _ = Command::new("taskkill")
                .args(["/F", "/T", "/PID", &self.child.id().to_string()])
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .creation_flags(0x0800_0000)
                .status();
        }
        let _ = self.child.kill();
        let _ = self.child.wait();
        for _ in 0..6 {
            if std::fs::remove_dir_all(&self.dir).is_ok() {
                break;
            }
            std::thread::sleep(Duration::from_millis(250));
        }
    }
}

/// 一个极小的 DevTools 协议会话（本机明文 ws，够用就行）
struct Cdp {
    ws: tungstenite::WebSocket<tungstenite::stream::MaybeTlsStream<std::net::TcpStream>>,
    id: i64,
}

impl Cdp {
    fn new(ws_url: &str) -> Result<Self> {
        let (ws, _) = tungstenite::connect(ws_url)
            .map_err(|e| Error::Other(format!("连不上浏览器调试口：{e}")))?;
        // 读超时兜底：真卡住也不会让「获取」按钮一直转圈
        if let tungstenite::stream::MaybeTlsStream::Plain(s) = ws.get_ref() {
            let _ = s.set_read_timeout(Some(Duration::from_secs(20)));
        }
        Ok(Self { ws, id: 0 })
    }

    /// 发一条命令并等到它自己的回包（中间那些事件通知直接扔掉）
    fn call(&mut self, method: &str, params: Value, session: Option<&str>) -> Result<Value> {
        self.id += 1;
        let want = self.id;
        let mut msg = json!({ "id": want, "method": method, "params": params });
        if let Some(sid) = session {
            if !sid.is_empty() {
                msg["sessionId"] = json!(sid);
            }
        }
        self.ws
            .send(tungstenite::Message::Text(msg.to_string()))
            .map_err(|e| Error::Other(format!("跟浏览器说话失败：{e}")))?;
        loop {
            let m = self
                .ws
                .read()
                .map_err(|e| Error::Other(format!("浏览器没回话：{e}")))?;
            let txt = match m {
                tungstenite::Message::Text(t) => t.to_string(),
                tungstenite::Message::Binary(b) => String::from_utf8_lossy(&b).to_string(),
                tungstenite::Message::Close(_) => {
                    return Err(Error::Other("浏览器把连接关了".into()))
                }
                _ => continue,
            };
            let v: Value = match serde_json::from_str(&txt) {
                Ok(v) => v,
                Err(_) => continue,
            };
            if v.get("id").and_then(|x| x.as_i64()) == Some(want) {
                if let Some(err) = v.get("error") {
                    return Err(Error::Other(format!("浏览器回了错：{err}")));
                }
                return Ok(v.get("result").cloned().unwrap_or(Value::Null));
            }
        }
    }

    /// 在这个页面里跑一段 JS，拿回值（按 JSON 解析）
    fn eval(&mut self, sid: &str, expr: &str) -> Result<Value> {
        let r = self.call(
            "Runtime.evaluate",
            json!({ "expression": expr, "returnByValue": true, "awaitPromise": true }),
            Some(sid),
        )?;
        Ok(r.get("result")
            .and_then(|x| x.get("value"))
            .cloned()
            .unwrap_or(Value::Null))
    }
}

/// 目录里现有哪些「已经下完」的文件（排除浏览器还在写的半截货）
fn list_files(dir: &Path) -> Vec<(String, u64)> {
    let mut out: Vec<(String, u64)> = Vec::new();
    if let Ok(rd) = std::fs::read_dir(dir) {
        for e in rd.flatten() {
            let p = e.path();
            if !p.is_file() {
                continue;
            }
            let name = e.file_name().to_string_lossy().to_string();
            let low = name.to_ascii_lowercase();
            if low.ends_with(".crdownload") || low.ends_with(".tmp") || low.ends_with(".download") {
                continue;
            }
            let size = e.metadata().map(|m| m.len()).unwrap_or(0);
            if size > 0 {
                out.push((name, size));
            }
        }
    }
    out.sort();
    out
}

/// 抓取过程写一行日志到 `<数据目录>\logs\pagegrab.log`，出问题（按钮点不动、文件没落地）时能查
fn dbg(msg: &str) {
    use std::io::Write;
    let path = crate::logs_dir().join("pagegrab.log");
    if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(path) {
        let _ = writeln!(f, "[{}] {}", chrono::Local::now().format("%m-%d %H:%M:%S"), msg);
    }
}

/// 主入口：把这个网址当页面打开，把页面上的「下载」按钮点掉，把文件读回来
/// `work_dir` 是这封邮件放抓取文件的目录（下面会开一个 page 子目录当浏览器下载区）
pub fn grab_page_files(url: &str, work_dir: &Path) -> Result<Vec<PageFile>> {
    let browser = find_browser()
        .ok_or_else(|| Error::Other("这台机器上没找到 Edge / Chrome，抓不了只有网页里才有的附件".into()))?;
    let port = free_port()?;
    let dl = work_dir.join("page");
    std::fs::create_dir_all(&dl)?;
    // 上一次抓失败留下的半截文件先清掉，免得混淆
    for (name, _) in list_files(&dl) {
        let _ = std::fs::remove_file(dl.join(name));
    }
    let prof = crate::cache_dir()
        .join("pagegrab")
        .join(format!("km-page-{}-{}", std::process::id(), port));
    let _ = std::fs::remove_dir_all(&prof);

    let child = {
        let mut c = Command::new(&browser);
        c.args([
            "--headless=new",
            "--disable-gpu",
            "--disable-extensions",
            "--mute-audio",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-networking",
            // 这台机器上的 Edge 登着微软账号，全新 profile 一起就会跳「同步你的浏览数据」
            // 那个确认页，把真正要打开的发票页顶掉（表现就是等半天一个按钮都扫不到）。
            // 访客模式 + 关同步，一开就是目标页面。
            "--guest",
            "--disable-sync",
            "--disable-features=Translate,MediaRouter,msEdgeIdentityFeature",
        ])
        .arg(format!("--remote-debugging-port={port}"))
        .arg(format!("--user-data-dir={}", prof.display()))
        .arg(url)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            c.creation_flags(0x0800_0000); // CREATE_NO_WINDOW：不闪黑框
        }
        c.spawn()
            .map_err(|e| Error::Other(format!("无头浏览器起不来：{e}")))?
    };
    let _guard = EdgeGuard { child, dir: prof.clone() };
    dbg(&format!("spawn ok url={}", &url[..url.len().min(60)]));

    // 等调试口出来，直接连「已经打开目标页」那个 tab：
    // 不用 Target.createTarget（访客模式下它经常直接报错，而且还要多等一次导航）
    let cli = crate::attfetch::client(None)?;
    let endpoint = format!("http://127.0.0.1:{port}/json/list");
    let mut ws_url = String::new();
    let t0 = Instant::now();
    while t0.elapsed() < Duration::from_secs(15) {
        if let Ok(r) = cli.get(&endpoint).send() {
            if let Ok(v) = r.json::<Value>() {
                if let Some(arr) = v.as_array() {
                    for t in arr {
                        let ty = t.get("type").and_then(|x| x.as_str()).unwrap_or("");
                        let u = t.get("url").and_then(|x| x.as_str()).unwrap_or("");
                        if ty == "page" && u.starts_with("http") {
                            if let Some(w) = t.get("webSocketDebuggerUrl").and_then(|x| x.as_str()) {
                                ws_url = w.to_string();
                                break;
                            }
                        }
                    }
                }
            }
        }
        if !ws_url.is_empty() {
            break;
        }
        std::thread::sleep(Duration::from_millis(200));
    }
    if ws_url.is_empty() {
        dbg("no page target");
        return Err(Error::Other("无头浏览器没起来（调试口没开）".into()));
    }

    let mut cdp = Cdp::new(&ws_url)?;
    dbg("ws ok");
    let sid = "";
    // 让浏览器把文件直接落到我们的下载区，别弹「另存为」。
    // 注意：在 page 级连接上 Browser.setDownloadBehavior 会「成功但不生效」，
    // 文件实际落到系统「下载」目录；Page 域那条才是页面级真正管用的。
    let _ = cdp.call(
        "Page.setDownloadBehavior",
        json!({ "behavior": "allow", "downloadPath": dl.to_string_lossy() }),
        None,
    );
    let _ = cdp.call(
        "Browser.setDownloadBehavior",
        json!({ "behavior": "allow", "downloadPath": dl.to_string_lossy(), "eventsEnabled": true }),
        None,
    );

    // 等页面把「下载」按钮渲染出来（SPA 要等脚本跑完）。
    // 页面 readyState 已经是 complete、又连续一阵子扫不到按钮，就别再耗着了。
    let list_js = "JSON.stringify({r:document.readyState,o:(function(){var out=[];var i=0;Array.prototype.forEach.call(document.querySelectorAll('button,a,[role=button],div,span,li'),function(x){var t=(x.innerText||x.textContent||'').trim();if(!t||t.length>24)return;var p=x.parentElement;if(p&&p.getAttribute&&p.getAttribute('data-kmbtn')!==null)return;var tag=x.tagName;var cs;try{cs=getComputedStyle(x)}catch(e){return}var clickable=(tag==='BUTTON')||(tag==='A')||x.getAttribute('role')==='button'||x.hasAttribute('onclick')||cs.cursor==='pointer';if(!clickable)return;x.setAttribute('data-kmbtn',String(i));out.push({i:i,t:t});i++});return out})()})";
    let mut buttons: Vec<(usize, String)> = Vec::new();
    let t1 = Instant::now();
    let mut calm_since: Option<Instant> = None;
    while t1.elapsed() < RENDER_WAIT {
        let mut ready = false;
        if let Ok(v) = cdp.eval(&sid, list_js) {
            if let Some(s) = v.as_str() {
                if let Ok(obj) = serde_json::from_str::<Value>(s) {
                    ready = obj.get("r").and_then(|x| x.as_str()) == Some("complete");
                    let arr = obj.get("o").and_then(|x| x.as_array()).cloned().unwrap_or_default();
                    let hits: Vec<(usize, String)> = arr
                        .iter()
                        .filter_map(|o| {
                            let t = o.get("t")?.as_str()?.trim().to_string();
                            let i = o.get("i")?.as_u64()? as usize;
                            let low = t.to_ascii_lowercase();
                            let is_dl = t.contains("下载")
                                || t.contains("获取")
                                || t.contains("保存")
                                || low.contains("download");
                            // 「下载」不算的话，也不要「微信/支付宝」那种无关按钮
                            if is_dl && t.chars().count() <= 24 {
                                Some((i, t))
                            } else {
                                None
                            }
                        })
                        .collect();
                    if !hits.is_empty() {
                        buttons = hits;
                        break;
                    }
                }
            }
        }
        if ready {
            let since = *calm_since.get_or_insert_with(Instant::now);
            if since.elapsed() >= IDLE_GIVE_UP {
                break;
            }
        } else {
            calm_since = None;
        }
        std::thread::sleep(Duration::from_millis(250));
    }
    dbg(&format!("buttons={} elapsed={:?}", buttons.len(), t1.elapsed()));
    if buttons.is_empty() {
        return Ok(Vec::new());
    }

    // 把「下载」按钮一口气全点一遍，再统一等文件落盘：
    // 以前是点一个、等满一个超时，三个按钮就要白等四十多秒。
    let before = list_files(&dl);
    let mut clicked = 0usize;
    for (idx, _label) in buttons.iter().take(MAX_PAGE_FILES) {
        let js = format!(
            "(()=>{{const el=document.querySelector('[data-kmbtn=\"{idx}\"]');if(!el)return 0;el.scrollIntoView({{block:'center'}});el.click();return 1}})()"
        );
        match cdp.eval(&sid, &js) {
            Ok(v) => {
                if v.as_i64().unwrap_or(0) == 1 {
                    clicked += 1;
                    std::thread::sleep(Duration::from_millis(500));
                }
            }
            Err(_) => break,
        }
    }
    dbg(&format!("clicked={clicked}"));
    if clicked == 0 {
        return Ok(Vec::new());
    }

    // 等下载区里出现新文件，并且大小稳定下来（连续 1.2 秒没变化就算写完）
    let t2 = Instant::now();
    let mut stable_since: Option<Instant> = None;
    let mut last_sig = String::new();
    while t2.elapsed() < FILE_WAIT {
        std::thread::sleep(Duration::from_millis(400));
        let now = list_files(&dl);
        let sig = now
            .iter()
            .filter(|(n, _)| !before.iter().any(|(bn, _)| bn == n))
            .map(|(n, s)| format!("{n}:{s}"))
            .collect::<Vec<_>>()
            .join("|");
        if !sig.is_empty() && sig == last_sig {
            let since = *stable_since.get_or_insert_with(Instant::now);
            if since.elapsed() >= Duration::from_millis(1200) {
                break;
            }
        } else {
            stable_since = None;
        }
        last_sig = sig;
    }

    let mut got: Vec<PageFile> = Vec::new();
    for (fname, _size) in list_files(&dl) {
        if before.iter().any(|(bn, _)| *bn == fname) {
            continue;
        }
        let p = dl.join(&fname);
        let bytes = match std::fs::read(&p) {
            Ok(b) => b,
            Err(_) => continue,
        };
        if bytes.is_empty() || bytes.len() as u64 > MAX_PAGE_BYTES {
            let _ = std::fs::remove_file(&p);
            continue;
        }
        got.push(PageFile {
            ctype: ctype_of_name(&fname),
            name: fname,
            bytes,
        });
        if got.len() >= MAX_PAGE_FILES {
            break;
        }
    }
    dbg(&format!(
        "files={:?}",
        got.iter().map(|f| format!("{}:{}", f.name, f.bytes.len())).collect::<Vec<_>>()
    ));

    // 文件已经读进内存，下载区里那份删掉，别留残渣
    dbg(&format!("got files={}", got.len()));
    let _ = std::fs::remove_dir_all(&dl);
    Ok(got)
}
