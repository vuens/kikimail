//! KikiMail-RS 的 Tauri 壳：只做「把 km-core 的能力暴露成前端能调的命令」。
//!
//! 前端（app/index.html + assets/）调 `invoke('tree')` 之类的命令，
//! 这里全部落在 km-core 的 db / imap / sync 上，业务逻辑不写在界面层。

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::sync::Mutex;

use km_core::model::{Account, AttachItem, Folder, LabelCount, MessageRow, TodoItem};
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

/// 托盘/角标的底图（打包时嵌进来，运行时不依赖外部文件）
const TRAY_BASE: &[u8] = include_bytes!("../icons/32x32.png");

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

/// 侧栏「常用收件箱」认的账户：设为常用的那些
#[tauri::command]
fn pinned_accounts(state: tauri::State<'_, App>) -> Result<Vec<i64>, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::pinned_accounts(&conn).map_err(|e| e.to_string())
}

#[tauri::command]
fn set_account_pinned(state: tauri::State<'_, App>, id: i64, pinned: bool) -> Result<(), String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::set_account_pinned(&conn, id, pinned).map_err(|e| e.to_string())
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
        // 收信是几十秒到几分钟的网络活儿，用自己的一条库连接（WAL 下两条连接可以并存），
        // 不占界面那把全局锁——否则收信期间点设置页任何按钮都要排队等它，看着就是卡死。
        let conn = km_core::open_db().map_err(|e| e.to_string())?;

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

            // 桌面通知：总开关、只通知常用收件箱、免打扰时段、提示音，全按设置来。
            // 前端同时收一条 km-newmail，用来刷列表、闪任务栏。
            let latest = db::recent_messages(&conn, folder_id, 3).unwrap_or_default();
            let _ = app.emit("km-newmail", &latest);
            let get = |k: &str| db::get_setting(&conn, k).ok().flatten();
            let notify_on = get("notify_new_mail").as_deref() != Some("0");
            let only_inbox = get("notify_only_inbox").as_deref() == Some("1");
            let quiet_from = get("quiet_from").unwrap_or_default();
            let quiet_to = get("quiet_to").unwrap_or_default();
            let quiet = km_core::notify::in_quiet(
                &quiet_from,
                &quiet_to,
                km_core::notify::local_minutes(),
            );
            let sound_on = get("notify_sound").as_deref() != Some("0");
            if notify_on && (!only_inbox || folder.role == "inbox") && !quiet {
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
                let mut note = app
                    .notification()
                    .builder()
                    .title(title)
                    .body(if body.is_empty() { "点开看看吧".to_string() } else { body });
                if sound_on {
                    note = note.sound("ms-winsoundevent:Notification.Mail");
                }
                let _ = note.show();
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
    account_id: Option<i64>,
    limit: Option<i64>,
) -> Result<Vec<MessageRow>, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::view_messages(&conn, &kind, account_id, limit.unwrap_or(500))
        .map_err(|e| e.to_string())
}

/// 侧栏「所有未读」这类跨账户视图，点开之后每个邮箱各有多少封。
/// 返回 [[视图, 账户, 封数], …]：一次拿全，别一个视图一次 IPC。
#[tauri::command]
fn view_acc_counts(state: tauri::State<'_, App>) -> Result<Vec<(String, i64, i64)>, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::view_account_counts(
        &conn,
        &[
            "unread_all",
            "all_all",
            "trash_all",
            "junk_all",
            "snoozed_all",
            "flagged_all",
            "todo_all",
            "attach_all",
            "inbox_all",
        ],
    )
    .map_err(|e| e.to_string())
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
        // 发信要连 SMTP，可能卡好几十秒（大附件更久），不拿界面那把锁
        let conn = km_core::open_db().map_err(|e| e.to_string())?;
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

/// 授权登录（OAuth）客户端 ID：内置那个不明文吐给界面，只告诉前端「有没有自己填」
#[tauri::command]
fn oauth_client_get(state: tauri::State<App>) -> Result<serde_json::Value, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    let custom = db::get_setting(&conn, "oauth_client_ms")
        .ok()
        .flatten()
        .unwrap_or_default();
    Ok(serde_json::json!({
        "custom": !custom.trim().is_empty(),
        "value": custom,
        "builtin": custom.trim().is_empty(),
    }))
}

/// 存自己申请的微软客户端 ID；留空＝回到内置的
#[tauri::command]
fn oauth_client_set(state: tauri::State<App>, client_id: String) -> Result<String, String> {
    let id = client_id.trim().to_string();
    {
        let conn = state.conn.lock().map_err(|e| e.to_string())?;
        db::set_setting(&conn, "oauth_client_ms", &id).map_err(|e| e.to_string())?;
    }
    km_core::oauth::set_ms_client_id(&id);
    Ok(if id.is_empty() {
        "已改回内置客户端 ID".into()
    } else {
        "已保存，从下次授权登录开始用你自己申请的客户端 ID".into()
    })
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
        // 列文件夹要连 IMAP，别占界面那把锁
        let conn = km_core::open_db().map_err(|e| e.to_string())?;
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

#[derive(Serialize)]
struct ExtractResult {
    dir: String,
    files: usize,
}

fn count_files(dir: &std::path::Path) -> usize {
    let mut n = 0;
    if let Ok(rd) = std::fs::read_dir(dir) {
        for e in rd.flatten() {
            let p = e.path();
            if p.is_dir() {
                n += count_files(&p);
            } else {
                n += 1;
            }
        }
    }
    n
}

/// 在线解压一个附件：zip / tar / tar.gz 交给系统自带的 tar.exe（libarchive，能读 zip），
/// rar / 7z 解不了就原样把系统提示带回去。目标目录不传就解到临时目录里一个新文件夹。
#[tauri::command]
fn extract_attachment(
    state: tauri::State<'_, App>,
    id: i64,
    target: Option<String>,
) -> Result<ExtractResult, String> {
    let (path, name) = {
        let conn = state.conn.lock().map_err(|e| e.to_string())?;
        conn.query_row("SELECT path, name FROM attachments WHERE id=?1", [id], |r| {
            Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?))
        })
        .map_err(|e| format!("找不到这个附件：{e}"))?
    };
    if !std::path::Path::new(&path).exists() {
        return Err("这个附件还没落盘（点一下「打开」或重新收信后再试）".into());
    }
    let stem = std::path::Path::new(&name)
        .file_stem()
        .and_then(|s| s.to_str())
        .unwrap_or("附件")
        .to_string();
    let base = match target.filter(|t| !t.trim().is_empty()) {
        Some(t) => std::path::PathBuf::from(t),
        None => {
            let ts = std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|d| d.as_secs())
                .unwrap_or(0);
            std::env::temp_dir()
                .join("KikiMail-RS-extract")
                .join(format!("{stem}-{ts}"))
        }
    };
    std::fs::create_dir_all(&base).map_err(|e| format!("建目录失败：{e}"))?;
    let out = std::process::Command::new("tar")
        .arg("-xf")
        .arg(&path)
        .arg("-C")
        .arg(&base)
        .output()
        .map_err(|e| format!("调用系统解压器失败：{e}"))?;
    if !out.status.success() {
        let err = String::from_utf8_lossy(&out.stderr);
        return Err(format!(
            "这个格式没法在线解压（支持 zip / tar / tar.gz）。rar、7z 请用 7-Zip 打开。系统提示：{}",
            err.trim()
        ));
    }
    Ok(ExtractResult {
        dir: base.to_string_lossy().to_string(),
        files: count_files(&base),
    })
}

/// 把「待办」里所有邮件的附件收进本机一个固定目录，返回目录（之后用 open_path 打开）
#[tauri::command]
fn collect_todo_attachments(state: tauri::State<'_, App>) -> Result<String, String> {
    let rows: Vec<(i64, String)> = {
        let conn = state.conn.lock().map_err(|e| e.to_string())?;
        let mut st = conn
            .prepare("SELECT id, subject FROM messages WHERE todo=1 ORDER BY todo_due")
            .map_err(|e| e.to_string())?;
        let it = st
            .query_map([], |r| Ok((r.get::<_, i64>(0)?, r.get::<_, String>(1)?)))
            .map_err(|e| e.to_string())?;
        it.flatten().collect()
    };
    if rows.is_empty() {
        return Err("还没有标成待办的邮件".into());
    }
    let base = km_core::home_dir().join("todo");
    std::fs::create_dir_all(&base).map_err(|e| format!("建目录失败：{e}"))?;
    let mut copied = 0usize;
    for (mid, subject) in rows {
        let srcs: Vec<String> = {
            let conn = state.conn.lock().map_err(|e| e.to_string())?;
            let mut st = conn
                .prepare("SELECT path FROM attachments WHERE message_id=?1")
                .map_err(|e| e.to_string())?;
            let it = st
                .query_map([mid], |r| r.get::<_, String>(0))
                .map_err(|e| e.to_string())?;
            it.flatten().collect()
        };
        if srcs.is_empty() {
            continue;
        }
        let safe: String = subject
            .chars()
            .map(|c| if "\\/:*?\"<>|".contains(c) || c.is_control() { '_' } else { c })
            .take(60)
            .collect();
        let label = if safe.trim().is_empty() { "无主题".to_string() } else { safe };
        let dir = base.join(format!("{mid}-{label}"));
        std::fs::create_dir_all(&dir).map_err(|e| format!("建目录失败：{e}"))?;
        for src in srcs {
            let p = std::path::Path::new(&src);
            if !p.exists() {
                continue;
            }
            if let Some(fname) = p.file_name() {
                if std::fs::copy(p, dir.join(fname)).is_ok() {
                    copied += 1;
                }
            }
        }
    }
    if copied == 0 {
        return Err("这些待办邮件里没有已落盘的附件".into());
    }
    Ok(base.to_string_lossy().to_string())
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

/// 改账户资料：显示名 / 颜色 / 签名 / 同步天数
#[tauri::command]
fn account_update(
    state: tauri::State<'_, App>,
    id: i64,
    display_name: String,
    color: String,
    signature: String,
    sync_days: i32,
) -> Result<(), String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::update_account(&conn, id, &display_name, &color, &signature, sync_days)
        .map_err(|e| e.to_string())
}

/// 邮箱设置窗保存：连接参数 + 密码 + 显示 + 签名一起写（普通版 5 个 tab 一次保存）
#[tauri::command]
#[allow(clippy::too_many_arguments)]
fn account_update_full(
    state: tauri::State<'_, App>,
    id: i64,
    display_name: String,
    color: String,
    signature: String,
    sync_days: i32,
    imap_host: String,
    imap_port: i32,
    smtp_host: String,
    smtp_port: i32,
    smtp_ssl: Option<bool>,
    starttls: Option<bool>,
    secret: String,
) -> Result<(), String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::update_account_full(
        &conn,
        id,
        &display_name,
        &color,
        &signature,
        sync_days,
        &imap_host,
        imap_port,
        &smtp_host,
        smtp_port,
        smtp_ssl.unwrap_or(true),
        starttls.unwrap_or(false),
        &secret,
    )
    .map_err(|e| e.to_string())
}

/// 账户当前完整配置（邮箱设置窗要回填连接参数和加密方式）
#[tauri::command]
fn account_detail(state: tauri::State<'_, App>, id: i64) -> Result<serde_json::Value, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    conn.query_row(
        "SELECT email, display_name, color, signature, sync_days,
                imap_host, imap_port, smtp_host, smtp_port, smtp_ssl, starttls, oauth
         FROM accounts WHERE id=?1",
        rusqlite_::params![id],
        |r| {
            Ok(serde_json::json!({
                "email": r.get::<_, String>(0)?,
                "display_name": r.get::<_, String>(1)?,
                "color": r.get::<_, String>(2)?,
                "signature": r.get::<_, String>(3)?,
                "sync_days": r.get::<_, i64>(4)?,
                "imap_host": r.get::<_, String>(5)?,
                "imap_port": r.get::<_, i64>(6)?,
                "smtp_host": r.get::<_, String>(7)?,
                "smtp_port": r.get::<_, i64>(8)?,
                "smtp_ssl": r.get::<_, i64>(9)? != 0,
                "starttls": r.get::<_, i64>(10)? != 0,
                "oauth": r.get::<_, String>(11)?,
            }))
        },
    )
    .map_err(|e| e.to_string())
}

/// 删账户（连同这个账号的邮件一起清掉）
#[tauri::command]
fn account_delete(state: tauri::State<'_, App>, id: i64) -> Result<usize, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::delete_account(&conn, id).map_err(|e| e.to_string())
}

/// 新建文件夹：先让服务器 IMAP CREATE 成功，再落本地（失败就不留半截）
#[tauri::command]
async fn folder_create(
    app: tauri::AppHandle,
    account_id: i64,
    name: String,
    display: Option<String>,
) -> Result<i64, String> {
    tauri::async_runtime::spawn_blocking(move || {
        // IMAP CREATE 是网络活儿，不占界面那把锁
        let conn = km_core::open_db().map_err(|e| e.to_string())?;
        let account = db::account_by_id(&conn, account_id)
            .map_err(|e| e.to_string())?
            .ok_or_else(|| "找不到这个账号".to_string())?;
        let name = name.trim().to_string();
        if name.is_empty() {
            return Err("文件夹名不能空".into());
        }
        let cfg = km_core::imap::ImapConfig::from_account(&account);
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .map_err(|e| e.to_string())?;
        rt.block_on(km_core::imap::create_folder(&cfg, &name))
            .map_err(|e| e.to_string())?;
        let shown = display.unwrap_or_else(|| name.clone());
        db::ensure_folder(&conn, account_id, &name, &shown, "custom").map_err(|e| e.to_string())
    })
    .await
    .map_err(|e| e.to_string())?
}

/// 删文件夹：服务器删掉 + 本地连带邮件一起清（危险操作，前端要二次确认）
#[tauri::command]
async fn folder_delete(app: tauri::AppHandle, folder_id: i64) -> Result<usize, String> {
    tauri::async_runtime::spawn_blocking(move || {
        // IMAP DELETE 是网络活儿，不占界面那把锁
        let conn = km_core::open_db().map_err(|e| e.to_string())?;
        let folder = db::folder_by_id(&conn, folder_id)
            .map_err(|e| e.to_string())?
            .ok_or_else(|| "找不到这个文件夹".to_string())?;
        if matches!(folder.role.as_str(), "inbox" | "sent" | "drafts" | "trash" | "junk") {
            return Err("系统文件夹不能删".into());
        }
        let account = db::account_by_id(&conn, folder.account_id)
            .map_err(|e| e.to_string())?
            .ok_or_else(|| "找不到这个账号".to_string())?;
        let cfg = km_core::imap::ImapConfig::from_account(&account);
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .map_err(|e| e.to_string())?;
        rt.block_on(km_core::imap::delete_folder(&cfg, &folder.name))
            .map_err(|e| e.to_string())?;
        db::remove_folder(&conn, folder_id).map_err(|e| e.to_string())
    })
    .await
    .map_err(|e| e.to_string())?
}

/// 开机自启：写 / 删 HKCU 的 Run 项（不需要管理员）
#[tauri::command]
fn set_autostart(state: tauri::State<'_, App>, on: bool) -> Result<(), String> {
    let exe = std::env::current_exe().map_err(|e| e.to_string())?;
    km_core::autostart::set_enabled(on, &exe.to_string_lossy())?;
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::set_setting(&conn, "autostart", if on { "1" } else { "0" }).map_err(|e| e.to_string())
}

/// 附件中心（工具 → 附件中心）：全库附件，可按名字/主题/发件人过滤
#[tauri::command]
fn attachments_all(
    state: tauri::State<'_, App>,
    q: Option<String>,
    limit: Option<i64>,
) -> Result<Vec<AttachItem>, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::attachments_all(&conn, &q.unwrap_or_default(), limit.unwrap_or(300)).map_err(|e| e.to_string())
}

/// 标签管理：所有标签及用量
#[tauri::command]
fn labels_list(state: tauri::State<'_, App>) -> Result<Vec<LabelCount>, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::labels_summary(&conn).map_err(|e| e.to_string())
}

/// 标签改名（to 为空＝删除这个标签）
#[tauri::command]
fn label_rename(
    state: tauri::State<'_, App>,
    from: String,
    to: Option<String>,
) -> Result<usize, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::rename_label(&conn, &from, &to.unwrap_or_default()).map_err(|e| e.to_string())
}

#[tauri::command]
fn label_delete(state: tauri::State<'_, App>, name: String) -> Result<usize, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::delete_label(&conn, &name).map_err(|e| e.to_string())
}

/// 到点的待办：前端每 30 秒问一次，有新到期的就弹通知
#[tauri::command]
fn due_todos(
    state: tauri::State<'_, App>,
    within: Option<i64>,
    limit: Option<i64>,
) -> Result<Vec<TodoItem>, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::due_todos(&conn, within.unwrap_or(60), limit.unwrap_or(50)).map_err(|e| e.to_string())
}

/// 「最近查看的邮件」弹窗：查看时间 / 主题 / 发件人 / 邮箱 / 备注
#[tauri::command]
fn recent_viewed(state: tauri::State<'_, App>, limit: Option<i64>) -> Result<Vec<km_core::db::RecentRow>, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::recent_viewed_rows(&conn, limit.unwrap_or(80)).map_err(|e| e.to_string())
}

/// 清空「最近查看」
#[tauri::command]
fn clear_recent(state: tauri::State<'_, App>) -> Result<usize, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::clear_viewed(&conn).map_err(|e| e.to_string())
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
    /// 来源：local / pack:<id>，界面据此判断是不是规则包装的
    source: String,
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
            source: r.source,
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
#[allow(clippy::too_many_arguments)]
fn rule_save_full(
    state: tauri::State<'_, App>,
    name: String,
    conditions: String,
    actions: String,
    match_all: Option<bool>,
    enabled: Option<bool>,
    priority: Option<i64>,
    account_id: Option<i64>,
) -> Result<i64, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::save_rule_full(
        &conn,
        name.trim(),
        enabled.unwrap_or(true),
        match_all.unwrap_or(true),
        priority.unwrap_or(100),
        account_id,
        &conditions,
        &actions,
    )
    .map_err(|e| e.to_string())
}

#[tauri::command]
#[allow(clippy::too_many_arguments)]
fn rule_update_full(
    state: tauri::State<'_, App>,
    id: i64,
    name: String,
    conditions: String,
    actions: String,
    match_all: Option<bool>,
    enabled: Option<bool>,
    priority: Option<i64>,
    account_id: Option<i64>,
) -> Result<(), String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::update_rule_full(
        &conn,
        id,
        name.trim(),
        enabled.unwrap_or(true),
        match_all.unwrap_or(true),
        priority.unwrap_or(100),
        account_id,
        &conditions,
        &actions,
    )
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

#[tauri::command]
fn update_rule(
    state: tauri::State<'_, App>,
    id: i64,
    name: String,
    conditions: String,
    actions: String,
    match_all: Option<bool>,
) -> Result<(), String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::update_rule(&conn, id, name.trim(), match_all.unwrap_or(true), &conditions, &actions)
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn rule_move(state: tauri::State<'_, App>, id: i64, delta: i64) -> Result<(), String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::move_rule(&conn, id, delta).map_err(|e| e.to_string())
}

/// 拿现有邮件试一遍规则（改了规则不用等下一封邮件才知道对不对）
#[tauri::command]
fn run_rules_on(state: tauri::State<'_, App>, id: i64) -> Result<Vec<String>, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    let list = db::rules(&conn).map_err(|e| e.to_string())?;
    km_core::rules::apply(&conn, id, &list).map_err(|e| e.to_string())
}

/// 普通版那个「立即应用到收件箱」：把规则对着历史邮件整批跑一遍。
/// `folder_id` 给了就只跑那个文件夹，不给就跑全库（跨账号）。
#[tauri::command]
fn run_rules_all(
    state: tauri::State<'_, App>,
    folder_id: Option<i64>,
    limit: Option<i64>,
) -> Result<usize, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    let list = db::rules(&conn).map_err(|e| e.to_string())?;
    let lim = limit.unwrap_or(20000);
    let mut ids: Vec<i64> = Vec::new();
    // 两个闭包类型不同，不能塞进同一个 match，只能各写一支
    if let Some(fid) = folder_id {
        let mut stmt = conn
            .prepare("SELECT id FROM messages WHERE folder_id=?1 ORDER BY id DESC LIMIT ?2")
            .map_err(|e| e.to_string())?;
        let it = stmt
            .query_map(rusqlite_::params![fid, lim], |r| r.get::<_, i64>(0))
            .map_err(|e| e.to_string())?;
        for x in it.flatten() {
            ids.push(x);
        }
    } else {
        let mut stmt = conn
            .prepare("SELECT id FROM messages ORDER BY id DESC LIMIT ?1")
            .map_err(|e| e.to_string())?;
        let it = stmt
            .query_map(rusqlite_::params![lim], |r| r.get::<_, i64>(0))
            .map_err(|e| e.to_string())?;
        for x in it.flatten() {
            ids.push(x);
        }
    }
    let mut hit = 0usize;
    for id in ids {
        if let Ok(names) = km_core::rules::apply(&conn, id, &list) {
            if !names.is_empty() {
                hit += 1;
            }
        }
    }
    Ok(hit)
}

/// 规则包：从仓库（jsdelivr / GitHub raw / Gitee）拉索引和包，装进本地规则表
#[tauri::command]
async fn rulepack_sync(app: tauri::AppHandle) -> Result<km_core::rulepack::SyncResult, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<App>();
        let conn = state.conn.lock().map_err(|e| e.to_string())?;
        Ok(km_core::rulepack::sync(&conn))
    })
    .await
    .map_err(|e| e.to_string())?
}

/// 现在装着哪些包（版本 / 条数 / 启用条数 / 上次失败原因）
#[tauri::command]
fn rulepack_state(state: tauri::State<'_, App>) -> Result<Vec<km_core::rulepack::PackState>, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    Ok(km_core::rulepack::state(&conn))
}

/// 整包启用 / 停用
#[tauri::command]
fn rulepack_toggle(
    state: tauri::State<'_, App>,
    id: String,
    enabled: bool,
) -> Result<usize, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    km_core::rulepack::set_enabled(&conn, &id, enabled).map_err(|e| e.to_string())
}

/// 导出成一封 .eml（本地字段拼 MIME，附件一起带上）
#[tauri::command]
fn export_eml(state: tauri::State<'_, App>, id: i64, dest: String) -> Result<String, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    let n = km_core::eml::export(&conn, id, std::path::Path::new(&dest)).map_err(|e| e.to_string())?;
    Ok(format!("已导出 {dest}（{}）", size_text(n as i64)))
}

/// 导出框里预填的文件名（按主题来）
#[tauri::command]
fn eml_name(state: tauri::State<'_, App>, id: i64) -> Result<String, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    Ok(km_core::eml::suggest_name(&conn, id))
}

/// 打印：先生成一份带 @page 规则的 HTML，交给系统默认浏览器打开，用户在打印对话框里选纸
#[tauri::command]
async fn print_mail(app: tauri::AppHandle, id: i64) -> Result<String, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<App>();
        let (html, head) = {
            let conn = state.conn.lock().map_err(|e| e.to_string())?;
            let (body, _) = body_for_export(&conn, id)?;
            let row: (String, String, String, String) = conn
                .query_row(
                    "SELECT COALESCE(subject,''), COALESCE(from_name,''), COALESCE(from_addr,''),
                            COALESCE(to_addrs,'') FROM messages WHERE id=?1",
                    [id],
                    |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)),
                )
                .map_err(|e| format!("找不到这封邮件：{e}"))?;
            let from = if row.1.trim().is_empty() { row.2.clone() } else { format!("{} <{}>", row.1, row.2) };
            (body, (row.0, from, row.3, id))
        };
        let (subject, from, to, mid) = head;
        let esc = |s: &str| s.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;");
        let page = format!(
            "<!DOCTYPE html><html><head><meta charset=\"utf-8\"><title>{}</title>\
             <style>@page{{margin:16mm 14mm}}body{{font:14px/1.7 \"Microsoft YaHei UI\",sans-serif;color:#222;margin:0}}\
             .h{{border-bottom:1px solid #ddd;padding-bottom:8px;margin-bottom:14px}}\
             .h b{{font-size:17px}} .h div{{color:#666;font-size:12px;margin-top:4px}}\
             img{{max-width:100%;height:auto}}</style></head><body>\
             <div class=\"h\"><b>{}</b><div>发件人：{}　收件人：{}</div></div>{}\
             <script>window.addEventListener('load',()=>setTimeout(()=>window.print(),400))</script></body></html>",
            esc(&subject), esc(&subject), esc(&from), esc(&to), html
        );
        let dir = std::env::temp_dir().join("KikiMail-RS-print");
        std::fs::create_dir_all(&dir).map_err(|e| format!("建临时目录失败：{e}"))?;
        let path = dir.join(format!("mail-{mid}.html"));
        std::fs::write(&path, page).map_err(|e| format!("写打印页失败：{e}"))?;
        open_with_default(&path)?;
        Ok("已打开打印页，浏览器里会自动弹打印对话框（没弹就 Ctrl+P）".to_string())
    })
    .await
    .map_err(|e| e.to_string())?
}

/// 启动锁：有没有设过 PIN
#[tauri::command]
fn pin_enabled(state: tauri::State<'_, App>) -> Result<bool, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    Ok(km_core::pin::enabled(&conn))
}

#[tauri::command]
fn pin_set(state: tauri::State<'_, App>, pin: String) -> Result<(), String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    km_core::pin::set(&conn, &pin).map_err(|e| e.to_string())
}

#[tauri::command]
fn pin_check(state: tauri::State<'_, App>, pin: String) -> Result<bool, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    km_core::pin::check(&conn, &pin).map_err(|e| e.to_string())
}

#[tauri::command]
fn pin_clear(state: tauri::State<'_, App>, pin: String) -> Result<(), String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    km_core::pin::clear(&conn, &pin).map_err(|e| e.to_string())
}

/// 通讯录
#[tauri::command]
fn contacts_list(state: tauri::State<'_, App>, like: Option<String>) -> Result<Vec<db::Contact>, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::contacts(&conn, like.as_deref()).map_err(|e| e.to_string())
}

#[tauri::command]
fn contact_add(state: tauri::State<'_, App>, email: String, name: Option<String>) -> Result<bool, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::add_contact(&conn, &email, name.as_deref().unwrap_or("")).map_err(|e| e.to_string())
}

#[tauri::command]
fn contact_delete(state: tauri::State<'_, App>, email: String) -> Result<(), String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::delete_contact(&conn, &email).map_err(|e| e.to_string())
}

/// 备份：打一个 zip 到 dest
#[tauri::command]
async fn backup_export(app: tauri::AppHandle, dest: String) -> Result<String, String> {
    tauri::async_runtime::spawn_blocking(move || {
        // 打包可能好几秒，用独立连接，界面不跟着卡
        let conn = km_core::open_db().map_err(|e| e.to_string())?;
        let home = km_core::home_dir();
        let p = km_core::backup::export(&conn, &home, std::path::Path::new(&dest), env!("CARGO_PKG_VERSION"))
            .map_err(|e| e.to_string())?;
        let size = std::fs::metadata(&p).map(|m| m.len() as i64).unwrap_or(0);
        Ok(format!("已备份到 {}（{}）", p.to_string_lossy(), size_text(size)))
    })
    .await
    .map_err(|e| e.to_string())?
}

/// 恢复前先看一眼这个备份是什么时候的、有多少封信
#[tauri::command]
fn backup_peek(src: String) -> Result<km_core::backup::BackupInfo, String> {
    km_core::backup::peek(std::path::Path::new(&src)).map_err(|e| e.to_string())
}

/// 恢复：把现有库改名留底，再把备份铺回来；当前进程还连着旧库，所以要重启才生效
#[tauri::command]
async fn backup_restore(app: tauri::AppHandle, src: String) -> Result<String, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<App>();
        {
            // 先把写入刷进盘，别让恢复出来的库跟内存里的缓存打架
            let conn = state.conn.lock().map_err(|e| e.to_string())?;
            let _ = conn.execute_batch("PRAGMA wal_checkpoint(TRUNCATE);");
        }
        let msg = km_core::backup::restore(std::path::Path::new(&src), &km_core::home_dir())
            .map_err(|e| e.to_string())?;
        Ok(format!("{msg}。请关掉程序再打开，恢复才生效。"))
    })
    .await
    .map_err(|e| e.to_string())?
}

/// 把本地删过的邮件真正从服务器删掉（每封 UID STORE \Deleted + EXPUNGE）
#[tauri::command]
async fn push_deletes(app: tauri::AppHandle, account_id: Option<i64>) -> Result<String, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<App>();
        let accounts = {
            let conn = state.conn.lock().map_err(|e| e.to_string())?;
            let rows = db::accounts(&conn).map_err(|e| e.to_string())?;
            rows.into_iter()
                .filter(|a| account_id.map(|id| id == a.id).unwrap_or(true))
                .collect::<Vec<_>>()
        };
        if accounts.is_empty() {
            return Ok("没有要处理的账号".to_string());
        }
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .map_err(|e| e.to_string())?;
        let mut pushed = 0usize;
        let mut failed = Vec::new();
        for acc in accounts {
            // 这个账号下每个文件夹各自有多少条墓碑
            let jobs: Vec<(String, Vec<u32>)> = {
                let conn = state.conn.lock().map_err(|e| e.to_string())?;
                let folders = db::folders(&conn, acc.id).unwrap_or_default();
                folders
                    .into_iter()
                    .filter_map(|f| {
                        let uids = db::tombstones(&conn, acc.id, &f.name).ok().unwrap_or_default();
                        if uids.is_empty() { None } else { Some((f.name, uids)) }
                    })
                    .collect()
            };
            if jobs.is_empty() {
                continue;
            }
            let cfg = km_core::imap::ImapConfig::from_account(&acc);
            for (fname, uids) in jobs {
                match rt.block_on(km_core::imap::push_deletes(&cfg, &fname, &uids)) {
                    Ok(n) => {
                        pushed += n;
                        let conn = state.conn.lock().map_err(|e| e.to_string())?;
                        let _ = db::clear_tombstones(&conn, acc.id, &fname, &uids);
                    }
                    Err(e) => failed.push(format!("{} / {}：{e}", acc.email, fname)),
                }
            }
        }
        if failed.is_empty() {
            Ok(if pushed == 0 {
                "服务器上没有需要删的（本地删过的都已经同步过了）".to_string()
            } else {
                format!("已从服务器删掉 {pushed} 封")
            })
        } else {
            Ok(format!(
                "删掉 {pushed} 封，{} 个文件夹失败：{}",
                failed.len(),
                failed.join("；")
            ))
        }
    })
    .await
    .map_err(|e| e.to_string())?
}

/// 自动备份：打一份 zip 传到云附件目录，云端只留最近 N 份。
/// 手动点一下也走这里（`force=true` 就不管「到没到点」）。
fn auto_backup_once(state: &App, force: bool) -> Result<String, String> {
    let version = env!("CARGO_PKG_VERSION");
    let (enabled, every, keep, last) = {
        let conn = state.conn.lock().map_err(|e| e.to_string())?;
        let get = |k: &str, d: &str| db::get_setting(&conn, k).ok().flatten().unwrap_or_else(|| d.to_string());
        (
            get("backup_auto", "0") == "1",
            get("backup_every_hours", "24").parse::<i64>().unwrap_or(24).max(1),
            get("backup_keep", "5").parse::<usize>().unwrap_or(5).max(1),
            get("backup_last", "0").parse::<i64>().unwrap_or(0),
        )
    };
    if !force && !enabled {
        return Ok(String::new());
    }
    let now = chrono::Utc::now().timestamp();
    if !force && now - last < every * 3600 {
        return Ok(String::new());
    }

    let dav = {
        let conn = state.conn.lock().map_err(|e| e.to_string())?;
        dav_from_settings(&conn, None)?
    };
    let folder = {
        let conn = state.conn.lock().map_err(|e| e.to_string())?;
        dav_folder(&conn)
    };

    let home = km_core::home_dir();
    let tmp = std::env::temp_dir().join("KikiMail-RS-backup");
    std::fs::create_dir_all(&tmp).map_err(|e| format!("建临时目录失败：{e}"))?;
    let name = km_core::backup::default_name(now);
    let local = tmp.join(&name);
    {
        // 打包要读写整库（附件多的时候好几秒），用独立连接，别把界面顶住
        let conn = km_core::open_db().map_err(|e| e.to_string())?;
        km_core::backup::export(&conn, &home, &local, version).map_err(|e| e.to_string())?;
    }
    let bytes = std::fs::read(&local).map_err(|e| format!("读备份失败：{e}"))?;
    let size = bytes.len() as i64;
    dav.put_bytes(&format!("{folder}/{name}"), bytes, "application/zip")
        .map_err(|e| format!("上传失败：{e}"))?;
    let _ = std::fs::remove_file(&local);

    // 云端只留最近 keep 份：名字里带时间戳，按名字倒序就是按时间倒序
    let mut removed = 0;
    if let Ok(list) = dav.list_dir(&folder) {
        let mut backups: Vec<String> = list
            .into_iter()
            .filter(|e| !e.is_dir && e.name.starts_with("KikiMail-RS-") && e.name.ends_with(".zip"))
            .map(|e| e.name)
            .collect();
        backups.sort_by(|a, b| b.cmp(a));
        for old in backups.into_iter().skip(keep) {
            if dav.delete(&format!("{folder}/{old}")).is_ok() {
                removed += 1;
            }
        }
    }

    {
        let conn = state.conn.lock().map_err(|e| e.to_string())?;
        let _ = db::set_setting(&conn, "backup_last", &now.to_string());
        let _ = db::set_setting(&conn, "backup_last_name", &name);
        let _ = db::set_setting(&conn, "backup_last_error", "");
    }
    Ok(format!(
        "已备份到云附件 {folder}/{name}（{}{}）",
        size_text(size),
        if removed > 0 { format!("，清掉旧备份 {removed} 份") } else { String::new() }
    ))
}

/// 手动「立刻备份一次」
#[tauri::command]
async fn backup_auto_now(app: tauri::AppHandle) -> Result<String, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<App>();
        auto_backup_once(&state, true)
    })
    .await
    .map_err(|e| e.to_string())?
}

/// 真退出：关窗口只是回托盘，这个才把进程结束掉
#[tauri::command]
fn app_exit(app: tauri::AppHandle) {
    app.exit(0);
}

/// 用资源管理器/默认关联程序打开一个已存在的文件
fn open_with_default(path: &std::path::Path) -> Result<(), String> {
    if !path.exists() {
        return Err(format!("文件不存在：{}", path.to_string_lossy()));
    }
    std::process::Command::new("explorer")
        .arg(path)
        .spawn()
        .map_err(|e| format!("打开失败：{e}"))?;
    Ok(())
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

/// 底部状态栏要的两句数字：库里一共多少封（不含已删除/垃圾/已发/草稿）、其中未读几封
#[derive(serde::Serialize)]
struct MailStats {
    total: i64,
    unread: i64,
}

/// 侧栏快捷视图右端的小数字（普通版每条后面都有未读数/封数）
#[derive(serde::Serialize)]
struct ViewCounts {
    inbox: i64,
    unread: i64,
    flagged: i64,
    drafts: i64,
    notes: i64,
    todos: i64,
    snoozed: i64,
    attach: i64,
}

#[tauri::command]
fn view_counts(state: tauri::State<'_, App>) -> Result<ViewCounts, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    let q = |cond: &str| -> i64 {
        conn.query_row(
            &format!(
                "SELECT COUNT(*) FROM messages m JOIN folders f ON f.id = m.folder_id WHERE {cond}"
            ),
            [],
            |r| r.get(0),
        )
        .unwrap_or(0)
    };
    Ok(ViewCounts {
        inbox: q("f.role = 'inbox' AND m.seen = 0"),
        unread: q("m.seen = 0 AND f.role NOT IN ('trash','junk','sent','drafts')"),
        flagged: q("m.flagged = 1 AND f.role NOT IN ('trash','junk','sent','drafts')"),
        drafts: q("f.role = 'drafts'"),
        notes: q("COALESCE(m.note,'') <> '' AND f.role NOT IN ('trash','junk','sent','drafts')"),
        todos: q("m.todo = 1 AND f.role NOT IN ('trash','junk','sent','drafts')"),
        snoozed: q("m.snooze_until > 0 AND f.role NOT IN ('trash','junk','sent','drafts')"),
        attach: q("m.has_attachment = 1 AND f.role NOT IN ('trash','junk','sent','drafts')"),
    })
}

#[tauri::command]
fn mail_stats(state: tauri::State<'_, App>) -> Result<MailStats, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    let total: i64 = conn
        .query_row(
            "SELECT COUNT(*) FROM messages m JOIN folders f ON f.id = m.folder_id
             WHERE f.role NOT IN ('trash','junk','sent','drafts')",
            [],
            |r| r.get(0),
        )
        .map_err(|e| e.to_string())?;
    let unread: i64 = conn
        .query_row(
            "SELECT COUNT(*) FROM messages m JOIN folders f ON f.id = m.folder_id
             WHERE m.seen = 0 AND f.role NOT IN ('trash','junk','sent','drafts')",
            [],
            |r| r.get(0),
        )
        .map_err(|e| e.to_string())?;
    Ok(MailStats { total, unread })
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
            format!("({n}) 奇奇邮 KikiMail · RS版")
        } else {
            "奇奇邮 KikiMail · RS版".to_string()
        };
        let _ = w.set_title(&title);
    }
    if let Some(tray) = app.tray_by_id("main") {
        let tip = if n > 0 { format!("KikiMail RS版 · {n} 封未读") } else { "KikiMail RS版 · 没有未读".to_string() };
        let _ = tray.set_tooltip(Some(&tip));
        // 托盘图标上直接角标未读数（0 就换回原图标）
        if n > 0 {
            if let Some((w, h, px)) = km_core::trayicon::badge(TRAY_BASE, n as u32) {
                let _ = tray.set_icon(Some(tauri::image::Image::new_owned(px, w, h)));
            }
        } else if let Ok(img) = tauri::image::Image::from_bytes(TRAY_BASE) {
            let _ = tray.set_icon(Some(img));
        }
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
/// 两个接口是网络请求（慢的时候十几秒），所以挪进 spawn_blocking，别把界面顶住。
#[tauri::command]
async fn scan_links(app: tauri::AppHandle, text: String) -> Result<Vec<km_core::urlsafe::LinkVerdict>, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let (vt, boce) = {
            let conn = km_core::open_db().map_err(|e| e.to_string())?;
            (
                db::get_setting(&conn, "vt_key").map_err(|e| e.to_string())?.unwrap_or_default(),
                db::get_setting(&conn, "boce_key").map_err(|e| e.to_string())?.unwrap_or_default(),
            )
        };
        Ok(km_core::urlsafe::scan(&text, &vt, &boce))
    })
    .await
    .map_err(|e| e.to_string())?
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

/// 连一下试试（同步命令会占主线程，网络请求一律丢后台）
#[tauri::command]
async fn dav_test(base: String, user: String, pass: String, folder: String) -> Result<String, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let dav = km_core::webdav::WebDav::new(&base, &user, &pass)?;
        let msg = dav.test()?;
        // 顺便把目录建出来，免得第一次上传才发现路径不对
        let f = if folder.trim().is_empty() { "KikiMail".to_string() } else { folder.trim().trim_matches('/').to_string() };
        dav.mkcol(&f)?;
        Ok(format!("{msg}，目录 {f}/ 已就绪"))
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn dav_list(app: tauri::AppHandle) -> Result<Vec<km_core::webdav::DavEntry>, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let conn = km_core::open_db().map_err(|e| e.to_string())?;
        let dav = dav_from_settings(&conn, None)?;
        dav.list_dir(&dav_folder(&conn))
    })
    .await
    .map_err(|e| e.to_string())?
}

/// 云附件空间弹窗一行：上传时间 / 文件 / 大小 / 来自哪封邮件 / 链接
#[derive(Debug, Clone, serde::Serialize)]
pub struct DavRow {
    pub name: String,
    pub is_dir: bool,
    pub size: i64,
    pub modified: String,
    pub origin: String,
    pub url: String,
}

/// 列云端目录，顺手把「来自哪封邮件」按本地附件名对出来，再拼出可下载链接
#[tauri::command]
async fn dav_rows(app: tauri::AppHandle) -> Result<Vec<DavRow>, String> {
    tauri::async_runtime::spawn_blocking(move || {
    let conn = km_core::open_db().map_err(|e| e.to_string())?;
    let dav = dav_from_settings(&conn, None)?;
    let folder = dav_folder(&conn);
    let base = db::get_setting(&conn, "webdav_url")
        .ok()
        .flatten()
        .unwrap_or_default()
        .trim_end_matches('/')
        .to_string();
    let list = dav.list_dir(&folder)?;
    let mut out: Vec<DavRow> = Vec::new();
    for e in list {
        let mut origin = String::new();
        if !e.is_dir {
            let q: Option<(String, String)> = conn
                .query_row(
                    "SELECT COALESCE(m.subject,''), COALESCE(m.from_name, m.from_addr, '')
                       FROM attachments a JOIN messages m ON m.id = a.message_id
                      WHERE a.name = ?1
                      ORDER BY m.date_ts DESC LIMIT 1",
                    [&e.name],
                    |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)),
                )
                .optional()
                .map_err(|x| x.to_string())?;
            if let Some((sub, from)) = q {
                origin = if from.trim().is_empty() {
                    sub
                } else if sub.trim().is_empty() {
                    from
                } else {
                    format!("{sub} · {from}")
                };
            }
        }
        let url = if e.is_dir || base.is_empty() {
            String::new()
        } else {
            format!("{}/{}/{}", base, folder, e.name)
        };
        out.push(DavRow {
            url,
            origin,
            name: e.name,
            is_dir: e.is_dir,
            size: e.size,
            modified: e.modified,
        });
    }
    Ok(out)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn dav_quota(app: tauri::AppHandle) -> Result<km_core::webdav::DavQuota, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let conn = km_core::open_db().map_err(|e| e.to_string())?;
        let dav = dav_from_settings(&conn, None)?;
        dav.quota(&dav_folder(&conn))
    })
    .await
    .map_err(|e| e.to_string())?
}

/// 把本地文件传上去；远端同名就覆盖
#[tauri::command]
async fn dav_upload(app: tauri::AppHandle, local_path: String, name: Option<String>) -> Result<String, String> {
    tauri::async_runtime::spawn_blocking(move || {
    let conn = km_core::open_db().map_err(|e| e.to_string())?;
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
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn dav_download(app: tauri::AppHandle, name: String, save_to: String) -> Result<String, String> {
    tauri::async_runtime::spawn_blocking(move || {
    let conn = km_core::open_db().map_err(|e| e.to_string())?;
    let dav = dav_from_settings(&conn, None)?;
    let remote = format!("{}/{}", dav_folder(&conn), name.trim_start_matches('/'));
    let bytes = dav.get(&remote)?;
    std::fs::write(&save_to, &bytes).map_err(|e| format!("写文件失败：{e}"))?;
    Ok(format!("已保存到 {save_to}（{}）", size_text(bytes.len() as i64)))
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn dav_delete(app: tauri::AppHandle, name: String) -> Result<(), String> {
    tauri::async_runtime::spawn_blocking(move || {
        let conn = km_core::open_db().map_err(|e| e.to_string())?;
        let dav = dav_from_settings(&conn, None)?;
        dav.delete(&format!("{}/{}", dav_folder(&conn), name.trim_start_matches('/')))
    })
    .await
    .map_err(|e| e.to_string())?
}

/// 把主窗口顶到前面（托盘点一下、菜单「显示主窗口」都用它）
fn focus_main(app: &tauri::AppHandle) {
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.show();
        let _ = w.unminimize();
        let _ = w.set_focus();
    }
}

/// 无系统标题栏的窗口在 Win11 上默认是直角，这里让 DWM 按圆角裁剪
/// （Win10 会直接忽略，退回 CSS 自己画的圆角，不影响使用）
#[cfg(windows)]
fn round_corners(win: &tauri::WebviewWindow) {
    #[link(name = "dwmapi")]
    extern "system" {
        fn DwmSetWindowAttribute(hwnd: isize, attr: u32, pv: *const std::ffi::c_void, cb: u32) -> i32;
    }
    const DWMWA_WINDOW_CORNER_PREFERENCE: u32 = 33;
    const DWMWCP_ROUND: i32 = 2;
    // 无边框窗口在 Win11 上还会被 DWM 画一圈 1px 的边框（颜色取自系统边框色，
    // 亮底下就是一条白边）。这里把它设成「不要边框色」，边缘就只剩 CSS 自己那圈淡描边。
    const DWMWA_BORDER_COLOR: u32 = 34;
    const DWMWA_COLOR_NONE: u32 = 0xFFFF_FFFE;
    if let Ok(h) = win.hwnd() {
        let pref = DWMWCP_ROUND;
        unsafe {
            DwmSetWindowAttribute(
                h.0 as isize,
                DWMWA_WINDOW_CORNER_PREFERENCE,
                &pref as *const i32 as *const std::ffi::c_void,
                std::mem::size_of::<i32>() as u32,
            );
            let none = DWMWA_COLOR_NONE;
            DwmSetWindowAttribute(
                h.0 as isize,
                DWMWA_BORDER_COLOR,
                &none as *const u32 as *const std::ffi::c_void,
                std::mem::size_of::<u32>() as u32,
            );
        }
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
                .tooltip("奇奇邮 KikiMail · RS版")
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
            #[cfg(windows)]
            if let Some(w) = app.get_webview_window("main") {
                round_corners(&w);
            }
            // 授权登录：把用户自己填的客户端 ID 装进 OAuth 模块（留空就用内置）
            {
                let st = app.state::<App>();
                let locked = st.conn.lock();
                if let Ok(conn) = locked {
                    let id = db::get_setting(&conn, "oauth_client_ms").ok().flatten().unwrap_or_default();
                    km_core::oauth::set_ms_client_id(&id);
                }
            }
            // 规则包：启动后静默看一眼（默认 3 天一次，失败也不打扰用户）
            let handle = app.handle().clone();
            tauri::async_runtime::spawn_blocking(move || {
                let state = handle.state::<App>();
                {
                    let locked = state.conn.lock();
                    if let Ok(conn) = locked {
                        km_core::rulepack::auto_sync(&conn);
                    }
                }
            });
            // 自动备份：每 10 分钟看一次到没到点（启动 90 秒后先看一次）
            let handle2 = app.handle().clone();
            tauri::async_runtime::spawn(async move {
                tokio::time::sleep(std::time::Duration::from_secs(90)).await;
                loop {
                    let h = handle2.clone();
                    let _ = tauri::async_runtime::spawn_blocking(move || {
                        let state = h.state::<App>();
                        if let Err(e) = auto_backup_once(&state, false) {
                            if let Ok(conn) = state.conn.lock() {
                                let _ = db::set_setting(&conn, "backup_last_error", &e);
                            }
                        }
                    })
                    .await;
                    tokio::time::sleep(std::time::Duration::from_secs(600)).await;
                }
            });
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
            pinned_accounts,
            set_account_pinned,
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
            attachments_all,
            set_autostart,
            account_update,
            account_update_full,
            account_detail,
            account_delete,
            folder_create,
            folder_delete,
            labels_list,
            label_rename,
            label_delete,
            due_todos,
            clear_recent,
            recent_viewed,
            extract_attachment,
            collect_todo_attachments,
            archive_messages,
            move_messages,
            rules_list,
            save_rule,
            rule_save_full,
            rule_update_full,
            delete_rule,
            toggle_rule,
            update_rule,
            rule_move,
            run_rules_on,
            run_rules_all,
            rulepack_sync,
            rulepack_state,
            rulepack_toggle,
            export_eml,
            eml_name,
            print_mail,
            pin_enabled,
            pin_set,
            pin_check,
            pin_clear,
            contacts_list,
            contact_add,
            contact_delete,
            backup_export,
            backup_peek,
            backup_restore,
            backup_auto_now,
            app_exit,
            push_deletes,
            open_path,
            get_settings,
            set_settings,
            unread_total,
        mail_stats,
      view_counts,
            view_acc_counts,
            sync_title,
            recent_codes,
            scan_links,
            dav_test,
            dav_list,
            dav_rows,
            dav_quota,
            dav_upload,
            dav_download,
            dav_delete,
            attachment_path,
            oauth_start,
            oauth_poll,
            oauth_client_get,
            oauth_client_set,
            open_url
        ])
        .run(tauri::generate_context!())
        .expect("Tauri 启动失败");
}
