//! KikiMail-RS 的 Tauri 壳：只做「把 km-core 的能力暴露成前端能调的命令」。
//!
//! 前端（app/index.html + assets/）调 `invoke('tree')` 之类的命令，
//! 这里全部落在 km-core 的 db / imap / sync 上，业务逻辑不写在界面层。

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::sync::Mutex;

use km_core::model::{Account, Folder, MessageRow};
use km_core::{db, sync};
use rusqlite_::Connection;
use serde::Serialize;
use tauri::{Emitter, Manager};

// 复用 km-core 依赖的那份 rusqlite，避免两份 sqlite 类型对不上
use km_core::rusqlite as rusqlite_;

struct App {
    conn: Mutex<Connection>,
    /// 正在念的朗读进程（再点一次朗读 / 点停止就 kill 它）
    speaking: Mutex<Option<std::process::Child>>,
}

#[derive(Serialize)]
struct Tree {
    accounts: Vec<Account>,
    folders: Vec<Folder>,
}

#[derive(Serialize)]
struct MailView {
    id: i64,
    account_id: i64,
    folder_id: i64,
    subject: String,
    from_name: String,
    from_addr: String,
    to_addrs: String,
    date_ts: i64,
    size: i64,
    seen: bool,
    flagged: bool,
    has_attachment: bool,
    body_html: String,
    body_text: String,
}

/// 侧栏账号拖动排序：前端把新的 id 顺序整包传过来，写进 settings 就持久了
#[tauri::command]
fn set_account_order(state: tauri::State<'_, App>, ids: Vec<i64>) -> Result<(), String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::set_account_order(&conn, &ids).map_err(|e| e.to_string())
}

/// 侧栏：账号 + 它们各自的文件夹（已经是 roles 归一化过的中文显示名）
#[tauri::command]
fn tree(state: tauri::State<'_, App>) -> Result<Tree, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    let mut accounts = db::accounts(&conn).map_err(|e| e.to_string())?;
    // 账号密码只在后端用，别跟着界面数据一起发到前端（剪贴板、DevTools、
    // 崩溃转储都能看到）。前端需要的字段一个不少，密码一律清空。
    for a in &mut accounts {
        a.secret.clear();
    }
    let mut folders = Vec::new();
    for a in &accounts {
        folders.extend(db::folders(&conn, a.id).map_err(|e| e.to_string())?);
    }
    Ok(Tree { accounts, folders })
}

/// 中间列：某个文件夹里最新的若干封（不带正文，列表只要摘要）
#[tauri::command]
fn messages(
    state: tauri::State<'_, App>,
    folder_id: Option<i64>,
    limit: Option<i64>,
) -> Result<Vec<MessageRow>, String> {
    let Some(fid) = folder_id else { return Ok(Vec::new()) };
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::recent_messages(&conn, fid, limit.unwrap_or(500))
        .map_err(|e| e.to_string())
}

/// 搜索框：按 from:/subject:/has:attachment/is:unread 这类语法在本地库里筛
#[tauri::command]
fn search(
    state: tauri::State<'_, App>,
    folder_id: Option<i64>,
    q: String,
    limit: Option<i64>,
) -> Result<Vec<MessageRow>, String> {
    // 不带 folder_id 就是全库搜：网易邮箱大师那种「在所有邮件里搜」的体验
    let _ = folder_id;
    if q.trim().is_empty() {
        let conn = state.conn.lock().map_err(|e| e.to_string())?;
        if let Some(fid) = folder_id {
            return db::recent_messages(&conn, fid, limit.unwrap_or(500))
                .map_err(|e| e.to_string());
        }
        return Ok(Vec::new());
    }
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::search_messages(&conn, folder_id, &q, limit.unwrap_or(500)).map_err(|e| e.to_string())
}

/// 批量标记已读/未读
#[tauri::command]
fn mark_seen(state: tauri::State<'_, App>, ids: Vec<i64>, seen: bool) -> Result<usize, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::set_seen_many(&conn, &ids, seen).map_err(|e| e.to_string())
}

/// 读信：单封的全部字段 + 正文
#[tauri::command]
fn mail(state: tauri::State<'_, App>, id: i64, dark: Option<bool>) -> Result<Option<MailView>, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    let mut stmt = conn
        .prepare(
            "SELECT id, account_id, folder_id, subject, from_name, from_addr, to_addrs, date_ts,
                    size, seen, flagged, has_attachment, body_html, body_text
               FROM messages WHERE id = ?1",
        )
        .map_err(|e| e.to_string())?;
    let row = stmt
        .query_row([id], |r| {
            Ok(MailView {
                id: r.get(0)?,
                account_id: r.get::<_, Option<i64>>(1)?.unwrap_or(0),
                folder_id: r.get::<_, Option<i64>>(2)?.unwrap_or(0),
                subject: r.get::<_, Option<String>>(3)?.unwrap_or_default(),
                from_name: r.get::<_, Option<String>>(4)?.unwrap_or_default(),
                from_addr: r.get::<_, Option<String>>(5)?.unwrap_or_default(),
                to_addrs: r.get::<_, Option<String>>(6)?.unwrap_or_default(),
                date_ts: r.get::<_, Option<i64>>(7)?.unwrap_or(0),
                size: r.get::<_, Option<i64>>(8)?.unwrap_or(0),
                seen: r.get::<_, Option<i64>>(9)?.unwrap_or(0) != 0,
                flagged: r.get::<_, Option<i64>>(10)?.unwrap_or(0) != 0,
                has_attachment: r.get::<_, Option<i64>>(11)?.unwrap_or(0) != 0,
                body_html: r.get::<_, Option<String>>(12)?.unwrap_or_default(),
                body_text: r.get::<_, Option<String>>(13)?.unwrap_or_default(),
            })
        })
        .optional()
        .map_err(|e| e.to_string())?;
    // 记一笔「最近查看」，侧栏那个视图要靠它排序
    if row.is_some() {
        let _ = db::touch_viewed(&conn, id);
    }
    // 暗色主题下先把邮件自带的浅色底去掉（白卡片/白表格），否则就是白底白字
    let mut row = row;
    if let Some(view) = row.as_mut() {
        if dark.unwrap_or(false) {
            view.body_html = km_core::darkmail::darken_html(&view.body_html, "#3b4352");
        }
    }
    Ok(row)
}

/// 收信：把某个文件夹最新的 50 封拉进本地库
///
/// 读库是同步的、拉网络是异步的，所以整段丢给 spawn_blocking，在阻塞线程里
/// 建一个单线程 Runtime 跑 async 部分：Connection 不跨 await，也不用把
/// MutexGuard 带进异步执行器。
#[tauri::command]
async fn sync_folder(app: tauri::AppHandle, folder_id: i64) -> Result<String, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<App>();
        let conn = state.conn.lock().map_err(|e| e.to_string())?;

        let folder = db::folders_all(&conn)
            .map_err(|e| e.to_string())?
            .into_iter()
            .find(|f| f.id == folder_id)
            .ok_or_else(|| format!("库里没有这个文件夹：{folder_id}"))?;
        let account = db::accounts(&conn)
            .map_err(|e| e.to_string())?
            .into_iter()
            .find(|a| a.id == folder.account_id)
            .ok_or_else(|| "这个文件夹没有对应账号".to_string())?;

        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .map_err(|e| e.to_string())?;
        let report = rt
            .block_on(sync::sync_folder(&conn, &account, &folder.name, 50))
            .map_err(|e| e.to_string())?;

        // 有新邮件就顺带看看里面有没有验证码，有就往前端推一条，右下角弹窗
        let mut codes_note = String::new();
        if report.inserted > 0 {
            let hits = km_core::codes::recent(&conn, 1800, 5);
            if !hits.is_empty() {
                codes_note = format!("，{} 封带验证码", hits.len());
                let _ = app.emit("km-codes", &hits);
            }

            // 桌面通知：设置里没关（默认开）就弹 Windows 通知，窗口收进托盘时也看得到。
            // 前端同时收一条 km-newmail，用来刷新列表、闪一下任务栏。
            let latest = db::recent_messages(&conn, folder_id, 3).unwrap_or_default();
            let _ = app.emit("km-newmail", &latest);
            let notify_on = db::get_setting(&conn, "notify_new_mail")
                .ok()
                .flatten()
                .as_deref()
                != Some("0");
            if notify_on {
                use tauri_plugin_notification::NotificationExt;
                let title = format!("{} · {} 封新邮件", folder.display, report.inserted);
                let body = latest
                    .iter()
                    .take(3)
                    .map(|m| {
                        let who = if m.from_name.trim().is_empty() {
                            m.from_addr.clone()
                        } else {
                            m.from_name.clone()
                        };
                        let subj = if m.subject.trim().is_empty() {
                            "（无主题）".to_string()
                        } else {
                            m.subject.clone()
                        };
                        format!("{who}：{subj}")
                    })
                    .collect::<Vec<_>>()
                    .join("\n");
                let _ = app
                    .notification()
                    .builder()
                    .title(title)
                    .body(if body.is_empty() { "点开看看吧".to_string() } else { body })
                    .show();
            }
        }
        drop(conn);
        show_unread(&app);

        Ok(format!(
            "取回 {} 封，落库 {} 封，墓碑跳过 {}{}{}",
            report.fetched,
            report.inserted,
            report.skipped_tombstone,
            codes_note,
            if report.rules_hit.is_empty() {
                String::new()
            } else {
                format!("，规则命中 {} 条", report.rules_hit.len())
            }
        ))
    })
    .await
    .map_err(|e| e.to_string())?
}

/// 侧栏视图（未读/红旗/草稿/收件箱全部/已发送/已删除）：跨账号查询
#[tauri::command]
fn view(
    state: tauri::State<'_, App>,
    kind: String,
    limit: Option<i64>,
) -> Result<Vec<MessageRow>, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::view_messages(&conn, &kind, limit.unwrap_or(500)).map_err(|e| e.to_string())
}

/// 批量删除（写墓碑，下一轮同步不会又拉回来）
#[tauri::command]
fn delete_messages(state: tauri::State<'_, App>, ids: Vec<i64>) -> Result<usize, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::delete_messages(&conn, &ids).map_err(|e| e.to_string())
}

/// 批量旗标
#[tauri::command]
fn set_flagged(state: tauri::State<'_, App>, ids: Vec<i64>, flagged: bool) -> Result<usize, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::set_flagged_many(&conn, &ids, flagged).map_err(|e| e.to_string())
}

/// 发信参数（前端写信窗口直接整包传过来）
#[derive(serde::Deserialize)]
struct SendMailArgs {
    account_id: i64,
    to: Vec<String>,
    #[serde(default)]
    cc: Vec<String>,
    #[serde(default)]
    subject: String,
    #[serde(default)]
    body_text: String,
    #[serde(default)]
    body_html: String,
    /// 附件本地绝对路径（文件名取路径最后一段）
    #[serde(default)]
    attachments: Vec<String>,
}

/// 发信：SMTP 是阻塞网络调用，同样丢给 spawn_blocking
#[tauri::command]
async fn send_mail(app: tauri::AppHandle, args: SendMailArgs) -> Result<String, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<App>();
        let conn = state.conn.lock().map_err(|e| e.to_string())?;
        let account = db::account_by_id(&conn, args.account_id)
            .map_err(|e| e.to_string())?
            .ok_or_else(|| "找不到这个账号".to_string())?;

        let files: Vec<(String, String)> = args
            .attachments
            .iter()
            .map(|p| {
                let name = std::path::Path::new(p)
                    .file_name()
                    .map(|s| s.to_string_lossy().to_string())
                    .unwrap_or_else(|| p.clone());
                (p.clone(), name)
            })
            .collect();

        let mail = km_core::smtp::OutgoingMail {
            to: args.to,
            cc: args.cc,
            subject: args.subject,
            body_text: args.body_text,
            body_html: args.body_html,
            attachments: files,
        };
        km_core::smtp::send(&account, &mail).map_err(|e| e.to_string())?;
        Ok("已发送".to_string())
    })
    .await
    .map_err(|e| e.to_string())?
}

/// 添加/更新一个账号：只给邮箱和密码，服务商参数按域名补默认，填了就覆盖。
#[tauri::command]
fn add_account(
    state: tauri::State<'_, App>,
    email: String,
    secret: String,
    display_name: Option<String>,
    imap_host: Option<String>,
    imap_port: Option<u16>,
    smtp_host: Option<String>,
    smtp_port: Option<u16>,
    oauth_refresh: Option<String>,
) -> Result<i64, String> {
    let email = email.trim().to_string();
    let mut na = km_core::model::NewAccount::with_defaults(&email, secret.trim());
    if let Some(d) = display_name {
        if !d.trim().is_empty() {
            na.display_name = d.trim().to_string();
        }
    }
    if let Some(h) = imap_host {
        if !h.trim().is_empty() {
            na.imap_host = h.trim().to_string();
            na.provider = "custom".into();
        }
    }
    if let Some(p) = imap_port {
        na.imap_port = p;
    }
    if let Some(h) = smtp_host {
        if !h.trim().is_empty() {
            na.smtp_host = h.trim().to_string();
        }
    }
    if let Some(p) = smtp_port {
        na.smtp_port = p;
    }
    // 微软 OAuth 账号：secret 留空，refresh_token 单独存，认证时走 XOAUTH2
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    let id = db::upsert_account(&conn, &na).map_err(|e| e.to_string())?;
    if let Some(rt) = oauth_refresh {
        if !rt.trim().is_empty() {
            db::set_account_oauth(&conn, id, rt.trim()).map_err(|e| e.to_string())?;
        }
    }
    Ok(id)
}

/* ------------------------------------------------------------ 微软 OAuth（设备码） */

/// 第 1 步：向微软要一个 8 位设备码，前端把它显示给用户
#[tauri::command]
fn oauth_start() -> Result<km_core::oauth::DeviceCode, String> {
    km_core::oauth::device_start()
}

/// 返回给前端的轮询结果
#[derive(serde::Serialize)]
struct PollResult {
    status: String,       // pending / done / failed
    email: String,
    refresh: String,
    error: String,
    interval: i64,
}

/// 第 2 步：前端每隔几秒问一次，用户点完授权就返回 refresh_token 和登录邮箱
#[tauri::command]
fn oauth_poll(device_code: String) -> PollResult {
    match km_core::oauth::device_poll(&device_code) {
        km_core::oauth::Poll::Pending => PollResult {
            status: "pending".into(),
            email: String::new(),
            refresh: String::new(),
            error: String::new(),
            interval: 5,
        },
        km_core::oauth::Poll::Slow(secs) => PollResult {
            status: "pending".into(),
            email: String::new(),
            refresh: String::new(),
            error: String::new(),
            interval: secs,
        },
        km_core::oauth::Poll::Done(t) => PollResult {
            status: "done".into(),
            email: t.email,
            refresh: t.refresh_token,
            error: String::new(),
            interval: 0,
        },
        km_core::oauth::Poll::Failed(e) => PollResult {
            status: "failed".into(),
            email: String::new(),
            refresh: String::new(),
            error: e,
            interval: 0,
        },
    }
}

/// 用系统浏览器打开授权页面（别让窗口自己跳，WebView 里没法登录微软）
#[tauri::command]
fn open_url(url: String) -> Result<(), String> {
    if !(url.starts_with("https://") || url.starts_with("http://")) {
        return Err("只允许打开 http/https 链接".into());
    }
    std::process::Command::new("cmd")
        .args(["/c", "start", "", &url])
        .spawn()
        .map_err(|e| format!("打不开浏览器：{e}"))?;
    Ok(())
}

/// 从服务器重新列一遍某个账号的文件夹（新加账号后必须先有这个）
#[tauri::command]
async fn refresh_folders(app: tauri::AppHandle, account_id: i64) -> Result<usize, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<App>();
        let conn = state.conn.lock().map_err(|e| e.to_string())?;
        let account = db::account_by_id(&conn, account_id)
            .map_err(|e| e.to_string())?
            .ok_or_else(|| "找不到这个账号".to_string())?;
        let cfg = km_core::imap::ImapConfig::from_account(&account);
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .map_err(|e| e.to_string())?;
        let remote = rt
            .block_on(km_core::imap::list_folders(&cfg))
            .map_err(|e| format!("列文件夹失败：{e}"))?;
        for f in &remote {
            db::upsert_folder(&conn, account.id, f).map_err(|e| e.to_string())?;
        }
        Ok(remote.len())
    })
    .await
    .map_err(|e| e.to_string())?
}

/// 某封邮件的附件清单
#[tauri::command]
fn attachments(
    state: tauri::State<'_, App>,
    message_id: i64,
) -> Result<Vec<km_core::model::AttachmentRow>, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::attachments(&conn, message_id).map_err(|e| e.to_string())
}

/// 用系统默认程序打开一个附件（异步执行，不阻塞界面）
#[tauri::command]
fn open_attachment(state: tauri::State<'_, App>, id: i64) -> Result<(), String> {
    let path = {
        let conn = state.conn.lock().map_err(|e| e.to_string())?;
        conn.query_row("SELECT path FROM attachments WHERE id=?1", [id], |r| {
            r.get::<_, String>(0)
        })
        .map_err(|e| format!("找不到这个附件：{e}"))?
    };
    if !std::path::Path::new(&path).exists() {
        return Err("文件已经不在磁盘上了，重新收取一次即可".into());
    }
    // 走 explorer 而不是 cmd /c start：路径里带空格不用拼引号
    std::process::Command::new("explorer")
        .arg(&path)
        .spawn()
        .map_err(|e| format!("打开失败：{e}"))?;
    Ok(())
}

/// 只问附件在本机落在哪（传云附件、导出时用），不打开也不改
#[tauri::command]
fn attachment_path(state: tauri::State<'_, App>, id: i64) -> Result<String, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    let path: String = conn
        .query_row("SELECT path FROM attachments WHERE id=?1", [id], |r| r.get(0))
        .map_err(|e| format!("找不到这个附件：{e}"))?;
    if !std::path::Path::new(&path).exists() {
        return Err("这个附件还没落盘（点一下「打开」或重新收信后再试）".into());
    }
    Ok(path)
}

/// 另存为：拷到用户选的位置
#[tauri::command]
fn save_attachment(state: tauri::State<'_, App>, id: i64, dest: String) -> Result<String, String> {
    let path = {
        let conn = state.conn.lock().map_err(|e| e.to_string())?;
        conn.query_row("SELECT path FROM attachments WHERE id=?1", [id], |r| {
            r.get::<_, String>(0)
        })
        .map_err(|e| format!("找不到这个附件：{e}"))?
    };
    std::fs::copy(&path, &dest).map_err(|e| format!("保存失败：{e}"))?;
    Ok(dest)
}

/// 存草稿：只在本地草稿箱留一份（不上传服务器，草稿同步排在 M4）
#[tauri::command]
fn save_draft(
    state: tauri::State<'_, App>,
    account_id: i64,
    to: Vec<String>,
    cc: Vec<String>,
    subject: String,
    body_text: String,
    body_html: String,
) -> Result<i64, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    let m = km_core::model::ParsedMail {
        subject: if subject.trim().is_empty() {
            "(无主题)".into()
        } else {
            subject
        },
        to_addrs: to.join(", "),
        cc_addrs: cc.join(", "),
        date_ts: std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_secs() as i64)
            .unwrap_or(0),
        body_text,
        body_html,
        ..Default::default()
    };
    db::save_draft(&conn, account_id, &m).map_err(|e| e.to_string())
}

use rusqlite_::OptionalExtension;

/* ------------------------------------------------------------------ M4：读信页 */

/// 翻译正文（默认中英互译，也可以指定目标语言）；结果落库缓存
#[tauri::command]
async fn translate_mail(app: tauri::AppHandle, id: i64, lang: Option<String>) -> Result<km_core::translate::Translation, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<App>();
        let conn = state.conn.lock().map_err(|e| e.to_string())?;
        km_core::translate::translate_mail(&conn, id, &lang.unwrap_or_default())
            .map_err(|e| e.to_string())
    })
    .await
    .map_err(|e| e.to_string())?
}

/// 朗读：起一个 SAPI 子进程念正文；再点一次就是停
#[tauri::command]
fn speak_mail(state: tauri::State<'_, App>, id: i64) -> Result<(), String> {
    let (html, text) = {
        let conn = state.conn.lock().map_err(|e| e.to_string())?;
        conn.query_row(
            "SELECT COALESCE(body_html,''), COALESCE(body_text,'') FROM messages WHERE id=?1",
            [id],
            |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)),
        )
        .map_err(|e| format!("找不到这封邮件：{e}"))?
    };
    let plain = if text.trim().is_empty() {
        km_core::tts::plain_for_speech(&html, true)
    } else {
        km_core::tts::plain_for_speech(&text, false)
    };
    let mut slot = state.speaking.lock().map_err(|e| e.to_string())?;
    if let Some(mut old) = slot.take() {
        let _ = old.kill();
    }
    let child = km_core::tts::speak(&plain).map_err(|e| e.to_string())?;
    *slot = Some(child);
    Ok(())
}

#[tauri::command]
fn stop_speak(state: tauri::State<'_, App>) -> Result<(), String> {
    let mut slot = state.speaking.lock().map_err(|e| e.to_string())?;
    if let Some(mut child) = slot.take() {
        let _ = child.kill();
    }
    Ok(())
}

/// 正文 HTML（导出用）：有 html 用 html，只有纯文本就包一层 pre
fn body_for_export(conn: &Connection, id: i64) -> Result<(String, bool), String> {
    let (html, text): (String, String) = conn
        .query_row(
            "SELECT COALESCE(body_html,''), COALESCE(body_text,'') FROM messages WHERE id=?1",
            [id],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .map_err(|e| format!("找不到这封邮件：{e}"))?;
    if html.trim().is_empty() {
        let esc = text
            .replace('&', "&amp;")
            .replace('<', "&lt;")
            .replace('>', "&gt;");
        Ok((format!("<pre style=\"white-space:pre-wrap\">{esc}</pre>"), false))
    } else {
        Ok((html, true))
    }
}

/// 导出 PDF（dest 由前端弹保存框选好）
#[tauri::command]
async fn export_pdf(app: tauri::AppHandle, id: i64, dest: String, dark: Option<bool>) -> Result<String, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<App>();
        let (html, _) = {
            let conn = state.conn.lock().map_err(|e| e.to_string())?;
            body_for_export(&conn, id)?
        };
        km_core::render::pdf(&html, dark.unwrap_or(false), std::path::Path::new(&dest))
            .map(|p| p.to_string_lossy().to_string())
            .map_err(|e| e.to_string())
    })
    .await
    .map_err(|e| e.to_string())?
}

/// 长截图（dest 同上）
#[tauri::command]
async fn export_long_image(app: tauri::AppHandle, id: i64, dest: String, dark: Option<bool>) -> Result<String, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<App>();
        let (html, _) = {
            let conn = state.conn.lock().map_err(|e| e.to_string())?;
            body_for_export(&conn, id)?
        };
        km_core::render::long_image(&html, dark.unwrap_or(false), std::path::Path::new(&dest))
            .map(|p| p.to_string_lossy().to_string())
            .map_err(|e| e.to_string())
    })
    .await
    .map_err(|e| e.to_string())?
}

/// 备注 / 待办 / 标签 / 延后 的读写
#[tauri::command]
fn mail_extra(state: tauri::State<'_, App>, id: i64) -> Result<km_core::db::MessageExtra, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::message_extra(&conn, id).map_err(|e| e.to_string())
}

#[tauri::command]
fn set_note(state: tauri::State<'_, App>, id: i64, note: String) -> Result<(), String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::set_note(&conn, id, &note).map_err(|e| e.to_string())
}

#[tauri::command]
fn set_todo(state: tauri::State<'_, App>, id: i64, todo: bool, due: Option<i64>) -> Result<(), String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::set_todo(&conn, id, todo, due.unwrap_or(0)).map_err(|e| e.to_string())
}

#[tauri::command]
fn set_labels(state: tauri::State<'_, App>, id: i64, labels: String) -> Result<(), String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::set_labels(&conn, id, &labels).map_err(|e| e.to_string())
}

#[tauri::command]
fn set_snooze(state: tauri::State<'_, App>, id: i64, until: i64) -> Result<(), String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::set_snooze(&conn, id, until).map_err(|e| e.to_string())
}

/// 侧栏「备注 / 待办 / 最近查看」视图
#[tauri::command]
fn view_extra(state: tauri::State<'_, App>, kind: String, limit: Option<i64>) -> Result<Vec<MessageRow>, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    if kind == "recent" {
        return db::recent_viewed(&conn, limit.unwrap_or(60)).map_err(|e| e.to_string());
    }
    db::view_extra(&conn, &kind, limit.unwrap_or(500)).map_err(|e| e.to_string())
}

/// 归档 / 移动到某个文件夹
#[tauri::command]
fn archive_messages(state: tauri::State<'_, App>, ids: Vec<i64>) -> Result<usize, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::archive_messages(&conn, &ids).map_err(|e| e.to_string())
}

#[tauri::command]
fn move_messages(state: tauri::State<'_, App>, ids: Vec<i64>, folder_id: i64) -> Result<usize, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::move_messages(&conn, &ids, folder_id).map_err(|e| e.to_string())
}

/* ------------------------------------------------------------------ M4：规则 */

#[derive(Serialize)]
struct RuleView {
    id: i64,
    name: String,
    enabled: bool,
    text: String,
    conditions: String,
    actions: String,
}

#[tauri::command]
fn rules_list(state: tauri::State<'_, App>) -> Result<Vec<RuleView>, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    let list = db::rules(&conn).map_err(|e| e.to_string())?;
    Ok(list
        .into_iter()
        .map(|r| RuleView {
            id: r.id,
            name: r.name.clone(),
            enabled: r.enabled,
            text: km_core::rules::describe(&r),
            conditions: r.conditions,
            actions: r.actions,
        })
        .collect())
}

#[tauri::command]
fn save_rule(
    state: tauri::State<'_, App>,
    name: String,
    conditions: String,
    actions: String,
    match_all: Option<bool>,
) -> Result<i64, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::save_rule(&conn, name.trim(), true, match_all.unwrap_or(true), &conditions, &actions)
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn delete_rule(state: tauri::State<'_, App>, id: i64) -> Result<(), String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::delete_rule(&conn, id).map_err(|e| e.to_string())
}

#[tauri::command]
fn toggle_rule(state: tauri::State<'_, App>, id: i64, enabled: bool) -> Result<(), String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::toggle_rule(&conn, id, enabled).map_err(|e| e.to_string())
}

/// 拿现有邮件试一遍规则（改了规则不用等下一封邮件才知道对不对）
#[tauri::command]
fn run_rules_on(state: tauri::State<'_, App>, id: i64) -> Result<Vec<String>, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    let list = db::rules(&conn).map_err(|e| e.to_string())?;
    km_core::rules::apply(&conn, id, &list).map_err(|e| e.to_string())
}

/// 用系统默认程序打开任意文件（导出 PDF/长截图后用）
#[tauri::command]
fn open_path(path: String) -> Result<(), String> {
    if !std::path::Path::new(&path).exists() {
        return Err("文件不存在".into());
    }
    std::process::Command::new("explorer")
        .arg(&path)
        .spawn()
        .map_err(|e| format!("打开失败：{e}"))?;
    Ok(())
}

/* ------------------------------------------------------------ M5：设置与角标 */

/// 设置项全量读（key → value），前端一次拿齐
#[tauri::command]
fn get_settings(state: tauri::State<'_, App>) -> Result<std::collections::HashMap<String, String>, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    let mut out = std::collections::HashMap::new();
    let mut stmt = conn.prepare("SELECT key, COALESCE(value,'') FROM settings").map_err(|e| e.to_string())?;
    let rows = stmt.query_map([], |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)))
        .map_err(|e| e.to_string())?;
    for row in rows.flatten() {
        out.insert(row.0, row.1);
    }
    Ok(out)
}

/// 只写传进来的那几项，没传的不动
#[tauri::command]
fn set_settings(state: tauri::State<'_, App>, values: std::collections::HashMap<String, String>) -> Result<(), String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    for (k, v) in values {
        db::set_setting(&conn, &k, &v).map_err(|e| e.to_string())?;
    }
    Ok(())
}

/// 未读总数（标题栏和托盘提示都用它）
fn unread_of(conn: &Connection) -> i64 {
    conn.query_row(
        "SELECT COUNT(1) FROM messages m JOIN folders f ON f.id = m.folder_id
          WHERE m.seen = 0 AND f.role IN ('inbox')",
        [],
        |r| r.get(0),
    )
    .unwrap_or(0)
}

#[tauri::command]
fn unread_total(state: tauri::State<'_, App>) -> Result<i64, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    Ok(unread_of(&conn))
}

/// 窗口标题 + 托盘提示一起刷成带未读数的样子（Windows 托盘没有数字徽标，就用提示语）
fn show_unread(app: &tauri::AppHandle) {
    let n = {
        let state = app.state::<App>();
        let locked = state.conn.lock();
        match locked {
            Ok(c) => unread_of(&c),
            Err(_) => 0,
        }
    };
    if let Some(w) = app.get_webview_window("main") {
        let title = if n > 0 {
            format!("({n}) 奇奇邮 KikiMail · Rust 版")
        } else {
            "奇奇邮 KikiMail · Rust 版".to_string()
        };
        let _ = w.set_title(&title);
    }
    if let Some(tray) = app.tray_by_id("main") {
        let tip = if n > 0 { format!("KikiMail · {n} 封未读") } else { "KikiMail · 没有未读".to_string() };
        let _ = tray.set_tooltip(Some(&tip));
    }
}

#[tauri::command]
fn sync_title(app: tauri::AppHandle) -> Result<i64, String> {
    show_unread(&app);
    let state = app.state::<App>();
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    Ok(unread_of(&conn))
}

/// 最近收到的验证码邮件（收完信弹一条，前端也可以主动查）
#[tauri::command]
fn recent_codes(state: tauri::State<'_, App>, within: Option<i64>) -> Result<Vec<km_core::codes::CodeHit>, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    Ok(km_core::codes::recent(&conn, within.unwrap_or(1800), 5))
}

/// 链接安全检测：本地启发式 +（可选）BOCE / VirusTotal
#[tauri::command]
fn scan_links(state: tauri::State<'_, App>, text: String) -> Result<Vec<km_core::urlsafe::LinkVerdict>, String> {
    let (vt, boce) = {
        let conn = state.conn.lock().map_err(|e| e.to_string())?;
        (
            db::get_setting(&conn, "vt_key").map_err(|e| e.to_string())?.unwrap_or_default(),
            db::get_setting(&conn, "boce_key").map_err(|e| e.to_string())?.unwrap_or_default(),
        )
    };
    Ok(km_core::urlsafe::scan(&text, &vt, &boce))
}

/* ------------------------------------------------------------ 云附件（WebDAV） */

/// 字节数说成人话（附件条、云附件列表都用）
fn size_text(n: i64) -> String {
    let n = n.max(0) as f64;
    if n < 1024.0 {
        format!("{n:.0} B")
    } else if n < 1024.0 * 1024.0 {
        format!("{:.1} KB", n / 1024.0)
    } else if n < 1024.0 * 1024.0 * 1024.0 {
        format!("{:.1} MB", n / 1024.0 / 1024.0)
    } else {
        format!("{:.2} GB", n / 1024.0 / 1024.0 / 1024.0)
    }
}

/// 从设置表拼出客户端；缺地址就直接报错给人看
fn dav_from_settings(conn: &Connection, folder: Option<&str>) -> Result<km_core::webdav::WebDav, String> {
    let get = |k: &str| db::get_setting(conn, k).ok().flatten().unwrap_or_default();
    let base = get("webdav_url");
    if base.trim().is_empty() {
        return Err("还没配 WebDAV：先在「设置 → 云附件」里填服务器地址、账号和应用密码".into());
    }
    let dav = km_core::webdav::WebDav::new(&base, &get("webdav_user"), &get("webdav_pass"))?;
    let _ = folder;
    Ok(dav)
}

fn dav_folder(conn: &Connection) -> String {
    let f = db::get_setting(conn, "webdav_folder").ok().flatten().unwrap_or_default();
    if f.trim().is_empty() { "KikiMail".into() } else { f.trim().trim_matches('/').to_string() }
}

#[tauri::command]
fn dav_test(base: String, user: String, pass: String, folder: String) -> Result<String, String> {
    let dav = km_core::webdav::WebDav::new(&base, &user, &pass)?;
    let msg = dav.test()?;
    // 顺便把目录建出来，免得第一次上传才发现路径不对
    let f = if folder.trim().is_empty() { "KikiMail".to_string() } else { folder.trim().trim_matches('/').to_string() };
    dav.mkcol(&f)?;
    Ok(format!("{msg}，目录 {f}/ 已就绪"))
}

#[tauri::command]
fn dav_list(state: tauri::State<'_, App>) -> Result<Vec<km_core::webdav::DavEntry>, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    let dav = dav_from_settings(&conn, None)?;
    dav.list_dir(&dav_folder(&conn))
}

#[tauri::command]
fn dav_quota(state: tauri::State<'_, App>) -> Result<km_core::webdav::DavQuota, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    let dav = dav_from_settings(&conn, None)?;
    dav.quota(&dav_folder(&conn))
}

/// 把本地文件传上去；远端同名就覆盖
#[tauri::command]
fn dav_upload(state: tauri::State<'_, App>, local_path: String, name: Option<String>) -> Result<String, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    let dav = dav_from_settings(&conn, None)?;
    let folder = dav_folder(&conn);
    let p = std::path::Path::new(&local_path);
    if !p.is_file() {
        return Err(format!("本地文件不在了：{local_path}"));
    }
    let fname = name
        .filter(|n| !n.trim().is_empty())
        .unwrap_or_else(|| p.file_name().map(|s| s.to_string_lossy().to_string()).unwrap_or_else(|| "upload.bin".into()));
    let data = std::fs::read(p).map_err(|e| format!("读文件失败：{e}"))?;
    let size = data.len();
    let remote = format!("{folder}/{fname}");
    dav.put_bytes(&remote, data, "application/octet-stream")?;
    Ok(format!("已上传 {remote}（{}）", size_text(size as i64)))
}

#[tauri::command]
fn dav_download(state: tauri::State<'_, App>, name: String, save_to: String) -> Result<String, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    let dav = dav_from_settings(&conn, None)?;
    let remote = format!("{}/{}", dav_folder(&conn), name.trim_start_matches('/'));
    let bytes = dav.get(&remote)?;
    std::fs::write(&save_to, &bytes).map_err(|e| format!("写文件失败：{e}"))?;
    Ok(format!("已保存到 {save_to}（{}）", size_text(bytes.len() as i64)))
}

#[tauri::command]
fn dav_delete(state: tauri::State<'_, App>, name: String) -> Result<(), String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    let dav = dav_from_settings(&conn, None)?;
    dav.delete(&format!("{}/{}", dav_folder(&conn), name.trim_start_matches('/')))
}

/// 把主窗口顶到前面（托盘点一下、菜单「显示主窗口」都用它）
fn focus_main(app: &tauri::AppHandle) {
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.show();
        let _ = w.unminimize();
        let _ = w.set_focus();
    }
}

fn main() {
    let conn = km_core::open_db().expect("打不开数据库");
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_notification::init())
        .manage(App { conn: Mutex::new(conn), speaking: Mutex::new(None) })
        .setup(|app| {
            // 托盘：左键显示主窗口，右键菜单里能收取和退出
            use tauri::menu::{Menu, MenuItem};
            use tauri::tray::TrayIconBuilder;

            let show = MenuItem::with_id(app, "show", "显示主窗口", true, None::<&str>)?;
            let sync_item = MenuItem::with_id(app, "sync", "收取收件箱", true, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "退出", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&show, &sync_item, &quit])?;

            let icon = tauri::image::Image::from_bytes(include_bytes!("../icons/32x32.png"))?;
            TrayIconBuilder::with_id("main")
                .icon(icon)
                .tooltip("奇奇邮 KikiMail")
                .menu(&menu)
                .show_menu_on_left_click(false)
                .on_menu_event(|app, ev| match ev.id.as_ref() {
                    "show" => focus_main(app),
                    "sync" => {
                        let _ = app.emit("km-sync-inbox", ());
                        focus_main(app);
                    }
                    "quit" => app.exit(0),
                    _ => {}
                })
                .on_tray_icon_event(|tray, ev| {
                    if let tauri::tray::TrayIconEvent::Click {
                        button: tauri::tray::MouseButton::Left,
                        button_state: tauri::tray::MouseButtonState::Up,
                        ..
                    } = ev
                    {
                        focus_main(tray.app_handle());
                    }
                })
                .build(app)?;

            show_unread(app.handle());
            Ok(())
        })
        .on_window_event(|window, event| {
            if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                // 设置里勾了「关闭时最小化到托盘」，就把窗口收起来而不是退出
                let app = window.app_handle();
                let hide = {
                    let state = app.state::<App>();
                    let locked = state.conn.lock();
                    match locked {
                        Ok(c) => db::get_setting(&c, "close_to_tray").ok().flatten().as_deref() == Some("1"),
                        Err(_) => false,
                    }
                };
                if hide {
                    api.prevent_close();
                    let _ = window.hide();
                }
            }
        })
        .invoke_handler(tauri::generate_handler![
            tree,
            set_account_order,
            messages,
            search,
            mail,
            sync_folder,
            mark_seen,
            view,
            delete_messages,
            set_flagged,
            send_mail,
            add_account,
            refresh_folders,
            attachments,
            open_attachment,
            save_attachment,
            save_draft,
            translate_mail,
            speak_mail,
            stop_speak,
            export_pdf,
            export_long_image,
            mail_extra,
            set_note,
            set_todo,
            set_labels,
            set_snooze,
            view_extra,
            archive_messages,
            move_messages,
            rules_list,
            save_rule,
            delete_rule,
            toggle_rule,
            run_rules_on,
            open_path,
            get_settings,
            set_settings,
            unread_total,
            sync_title,
            recent_codes,
            scan_links,
            dav_test,
            dav_list,
            dav_quota,
            dav_upload,
            dav_download,
            dav_delete,
            attachment_path,
            oauth_start,
            oauth_poll,
            open_url
        ])
        .run(tauri::generate_context!())
        .expect("Tauri 启动失败");
}
