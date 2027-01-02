//! KikiMail 的 Tauri 壳：只做「把 km-core 的能力暴露成前端能调的命令」。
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
/// 托盘用透明底的霓虹信封：任务栏是深色时不会出现一块黑色底板
const TRAY_BASE: &[u8] = include_bytes!("../icons/tray.png");

/// 窗口图标（任务栏、Alt-Tab 用它）：深色圆角底 + 信封符号那张
const WIN_ICON: &[u8] = include_bytes!("../icons/128x128.png");

#[derive(Serialize)]
struct Tree {
    accounts: Vec<Account>,
    folders: Vec<Folder>,
}

/// 新邮件卡片里的每一行（右下角那个应用内弹窗 / 桌面小窗）
#[derive(Serialize, serde::Deserialize, Clone)]
struct NoteItem {
    id: i64,
    who: String,
    subject: String,
    /// 这封邮件里抓到的验证码，没抓到就是空串
    code: String,
}

/// 新邮件卡片：标题、封数、要不要弹、要不要响、最多三行，以及主题（桌面小窗按它配色）
#[derive(Serialize, serde::Deserialize, Clone)]
struct NewMailNote {
    title: String,
    count: usize,
    show: bool,
    sound: bool,
    items: Vec<NoteItem>,
    theme: String,
    variant: String,
    /// mail = 新邮件（可标已读、可稍后）；todo = 待办到点（只给「去看看」）
    kind: String,
}

fn note_item(m: &MessageRow) -> NoteItem {
    let who = if m.from_name.trim().is_empty() {
        m.from_addr.clone()
    } else {
        m.from_name.clone()
    };
    let subject = if m.subject.trim().is_empty() {
        "（无主题）".to_string()
    } else {
        m.subject.clone()
    };
    NoteItem { id: m.id, who, subject, code: String::new() }
}

/// 把这一轮抓到的验证码按邮件 id 填进提示里的三行（小窗直接显示出来，不用再点进去抄）
fn attach_codes(items: &mut [NoteItem], hits: &[km_core::codes::CodeHit]) {
    for it in items.iter_mut() {
        if let Some(h) = hits.iter().find(|h| h.message_id == it.id) {
            it.code = h.code.clone();
        }
    }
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

/// 界面显示的版本号唯一来源：Cargo.toml 的 workspace version。
/// 前端不再硬编码版本（曾经 index.html 里写死 "RS 1.3.17"，exe 已经是 1.3.19，
/// 版本号跟实际程序对不上，用户会以为开机自启跑的是旧版）。
#[tauri::command]
fn app_version() -> String {
    env!("CARGO_PKG_VERSION").to_string()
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
    // 侧栏的未读数字读的是 folders.unread 这列缓存。以前的「标为已读」只改 messages.seen、
    // 不重算它，数字会停在旧值（点了已读侧栏不掉数）。取树前先按实际状态对齐一遍，
    // COUNT 走 folder_id 索引，几千封也就几毫秒，换个「永远准确」值。
    if let Ok(all) = db::folders_all(&conn) {
        for f in &all {
            let _ = db::refresh_counts(&conn, f.id);
        }
    }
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
    offset: Option<i64>,
) -> Result<Vec<MessageRow>, String> {
    let Some(fid) = folder_id else { return Ok(Vec::new()) };
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::recent_messages(&conn, fid, limit.unwrap_or(500), offset.unwrap_or(0))
        .map_err(|e| e.to_string())
}

/// 搜索框：按 from:/subject:/has:attachment/is:unread 这类语法在本地库里筛
#[tauri::command]
fn search(
    state: tauri::State<'_, App>,
    folder_id: Option<i64>,
    q: String,
    limit: Option<i64>,
    offset: Option<i64>,
) -> Result<Vec<MessageRow>, String> {
    // 不带 folder_id 就是全库搜：网易邮箱大师那种「在所有邮件里搜」的体验
    let _ = folder_id;
    let off = offset.unwrap_or(0);
    if q.trim().is_empty() {
        let conn = state.conn.lock().map_err(|e| e.to_string())?;
        if let Some(fid) = folder_id {
            return db::recent_messages(&conn, fid, limit.unwrap_or(500), off)
                .map_err(|e| e.to_string());
        }
        return Ok(Vec::new());
    }
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::search_messages(&conn, folder_id, &q, limit.unwrap_or(500), off)
        .map_err(|e| e.to_string())
}

/// 「正在收信」的闸门：定时同步（每分钟一次）和手动「收全部 / 全量收取」很容易撞在一起，
/// 撞上就会叠出好几组并发 IMAP 登录（Gmail 限流、163 直接踢连接、界面也跟着卡）。
/// 谁先进来谁跑，后来的这一轮直接跳过。
static SYNC_BUSY: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

/// 走了就自动放行的占位句柄（`try_enter` 拿到它，离开作用域就解锁）
struct SyncGuard;

impl SyncGuard {
    fn try_enter() -> Option<SyncGuard> {
        use std::sync::atomic::Ordering;
        if SYNC_BUSY
            .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
            .is_ok()
        {
            Some(SyncGuard)
        } else {
            None
        }
    }
}

impl Drop for SyncGuard {
    fn drop(&mut self) {
        SYNC_BUSY.store(false, std::sync::atomic::Ordering::SeqCst);
    }
}

/// 「已读推回服务器」这条链跑在后台线程里、调用处是 `let _ =`，失败本来是静默的。
/// 落一行到 `<数据目录>\logs\push_seen.log`，出问题（token 过期、代理断线、SELECT 被拒）
/// 时能直接看出是哪个账号哪个邮箱、错在哪，不用靠猜。
fn log_push_seen(line: &str) {
    use std::io::Write;
    let home = km_core::logs_dir();
    let _ = std::fs::create_dir_all(&home);
    let path = home.join("push_seen.log");
    if let Ok(meta) = std::fs::metadata(&path) {
        // 别让它无限长：超过 256KB 就从头重来
        if meta.len() > 256 * 1024 {
            let _ = std::fs::remove_file(&path);
        }
    }
    if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(&path) {
        let _ = writeln!(f, "{line}");
    }
}

/// 把「已读 / 未读」推回服务器（后台线程，失败不影响界面）。
///
/// 只改本地的话，下一轮同步会把服务器的「未读」盖回来，小窗就会反复弹同一批信。
fn push_seen_bg(app: tauri::AppHandle, ids: Vec<i64>, seen: bool) {
    if ids.is_empty() {
        return;
    }
    let _ = std::thread::Builder::new()
        .name("km-push-seen".into())
        .spawn(move || {
            let targets = {
                let state = app.state::<App>();
                let Ok(conn) = state.conn.lock() else { return };
                db::seen_targets(&conn, &ids).unwrap_or_default()
            };
            let stamp = chrono::Local::now().format("%m-%d %H:%M:%S");
            if targets.is_empty() {
                log_push_seen(&format!("{stamp} SKIP 没有可推的目标（ids={}）", ids.len()));
                return;
            }
            let mut by_acc: std::collections::HashMap<i64, Vec<(String, u32)>> =
                std::collections::HashMap::new();
            for (acc, folder, uid) in targets {
                by_acc.entry(acc).or_default().push((folder, uid));
            }
            let Ok(rt) = tokio::runtime::Builder::new_current_thread()
                .enable_all()
                .build()
            else {
                log_push_seen(&format!("{stamp} FAIL 建不了 runtime"));
                return;
            };
            for (acc_id, items) in by_acc {
                let acc = {
                    let state = app.state::<App>();
                    let Ok(conn) = state.conn.lock() else { continue };
                    db::account_by_id(&conn, acc_id).ok().flatten()
                };
                let Some(acc) = acc else {
                    log_push_seen(&format!("{stamp} FAIL 账号 {acc_id} 取不到"));
                    continue;
                };
                let cfg = km_core::imap::ImapConfig::from_account(&acc);
                let mut by_folder: std::collections::HashMap<String, Vec<u32>> =
                    std::collections::HashMap::new();
                for (f, u) in items {
                    by_folder.entry(f).or_default().push(u);
                }
                for (fname, uids) in by_folder {
                    match rt.block_on(km_core::imap::push_seen(&cfg, &fname, &uids, seen)) {
                        Ok(n) => {
                            log_push_seen(&format!(
                                "{stamp} OK {} {} {} 封 → 服务器接受 {n} 封",
                                acc.email,
                                fname,
                                uids.len()
                            ));
                            // 服务器已经认了这个已读，本地这一封从此跟着服务器走
                            // （不然网页上标回未读，本机永远停在已读）
                            if seen {
                                let (acc_id, fname2, uids2) = (acc.id, fname.clone(), uids.clone());
                                let _ = app
                                    .state::<App>()
                                    .conn
                                    .lock()
                                    .map(|conn| {
                                        let _ = db::set_seen_local_done_uids(
                                            &conn, acc_id, &fname2, &uids2,
                                        );
                                    });
                            }
                        }
                        Err(e) => log_push_seen(&format!(
                            "{stamp} FAIL {} {} {} 封 → {e:?}",
                            acc.email,
                            fname,
                            uids.len()
                        )),
                    }
                }
            }
        });
}

/// 把「星标」推回服务器（后台线程，跟 push_seen 一套：失败落日志，界面不等它）
fn push_flagged_bg(app: tauri::AppHandle, ids: Vec<i64>, flagged: bool) {
    if ids.is_empty() {
        return;
    }
    let _ = std::thread::Builder::new()
        .name("km-push-flag".into())
        .spawn(move || {
            let targets = {
                let state = app.state::<App>();
                let Ok(conn) = state.conn.lock() else { return };
                db::seen_targets(&conn, &ids).unwrap_or_default()
            };
            let stamp = chrono::Local::now().format("%m-%d %H:%M:%S");
            if targets.is_empty() {
                log_push_seen(&format!("{stamp} SKIP 星标 没有可推的目标（ids={}）", ids.len()));
                return;
            }
            let mut by_acc: std::collections::HashMap<i64, Vec<(String, u32)>> =
                std::collections::HashMap::new();
            for (acc, folder, uid) in targets {
                by_acc.entry(acc).or_default().push((folder, uid));
            }
            let Ok(rt) = tokio::runtime::Builder::new_current_thread()
                .enable_all()
                .build()
            else {
                return;
            };
            for (acc_id, items) in by_acc {
                let acc = {
                    let state = app.state::<App>();
                    let Ok(conn) = state.conn.lock() else { continue };
                    db::account_by_id(&conn, acc_id).ok().flatten()
                };
                let Some(acc) = acc else {
                    log_push_seen(&format!("{stamp} FAIL 星标 账号 {acc_id} 取不到"));
                    continue;
                };
                let cfg = km_core::imap::ImapConfig::from_account(&acc);
                let mut by_folder: std::collections::HashMap<String, Vec<u32>> =
                    std::collections::HashMap::new();
                for (f, u) in items {
                    by_folder.entry(f).or_default().push(u);
                }
                for (fname, uids) in by_folder {
                    match rt.block_on(km_core::imap::push_flag(&cfg, &fname, &uids, flagged)) {
                        Ok(n) => log_push_seen(&format!(
                            "{stamp} OK 星标={flagged} {} {} {} 封 → 服务器接受 {n} 封",
                            acc.email,
                            fname,
                            uids.len()
                        )),
                        Err(e) => log_push_seen(&format!(
                            "{stamp} FAIL 星标={flagged} {} {} {} 封 → {e:?}",
                            acc.email,
                            fname,
                            uids.len()
                        )),
                    }
                }
            }
        });
}

/// 批量标记已读/未读
#[tauri::command]
fn mark_seen(
    app: tauri::AppHandle,
    state: tauri::State<'_, App>,
    ids: Vec<i64>,
    seen: bool,
) -> Result<usize, String> {
    let n = {
        let conn = state.conn.lock().map_err(|e| e.to_string())?;
        db::set_seen_many(&conn, &ids, seen).map_err(|e| e.to_string())?
    };
    // 服务器那侧也要标上，否则下次同步又回到未读
    push_seen_bg(app.clone(), ids.clone(), seen);
    let _ = app.emit("km-mails-changed", ());
    show_unread(&app);
    Ok(n)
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

/// 每个文件夹一次收多少封：读设置里的「每次收取」，0 表示全量（从第 1 封到最后）。
fn sync_limit(conn: &Connection) -> u32 {
    let raw = db::get_setting(conn, "sync_limit")
        .ok()
        .flatten()
        .unwrap_or_default();
    match raw.trim().parse::<u32>() {
        Ok(0) => 0,                       // 0 = 全部
        Ok(n) if n > 100_000 => 100_000,  // 别让人手滑填个天文数字
        Ok(n) => n,
        Err(_) => 50,                     // 空着或填了非数字，按默认 50
    }
}

/// 收信：把某个文件夹按设置里的「每次收取」拉进本地库（0 = 全量）
///
/// 读库是同步的、拉网络是异步的，所以整段丢给 spawn_blocking，在阻塞线程里
/// 建一个单线程 Runtime 跑 async 部分：Connection 不跨 await，也不用把
/// MutexGuard 带进异步执行器。
#[tauri::command]
async fn sync_folder(app: tauri::AppHandle, folder_id: i64) -> Result<String, String> {
    let handle = app.clone();
    tauri::async_runtime::spawn_blocking(move || sync_folder_blocking(&handle, folder_id))
        .await
        .map_err(|e| e.to_string())?
}

/// 收一个文件夹 + 处理「新邮件」提示的同步实现；手动收信、定时同步、IDLE 秒级推送都走这里。
fn sync_folder_blocking(app: &tauri::AppHandle, folder_id: i64) -> Result<String, String> {
    {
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
        let limit = sync_limit(&conn);
        let report = rt
            .block_on(sync::sync_folder(&conn, &account, &folder.name, limit))
            .map_err(|e| e.to_string())?;

        // 有新邮件就顺带看看里面有没有验证码，抓到就写进小窗那几行里（小窗没弹出来时才单独弹卡片）
        // 垃圾邮件 / 已删除夹里新收的信只落库：不算「新邮件」，不弹小窗、不响铃、不推验证码卡片
        let junkish = folder.role == "junk" || folder.role == "trash";
        let mut codes_note = String::new();
        if report.inserted > 0 && !junkish {
            let hits = km_core::codes::recent(&conn, 1800, 5);
            if !hits.is_empty() {
                codes_note = format!("，{} 封带验证码", hits.len());
            }

            // 新邮件提示：优先弹「桌面右下角的小窗」（独立无边框窗口，置顶、不进任务栏，
            // 样式跟主界面同一套），不弹 Windows 系统通知——系统会把它挂到宿主进程名下
            // （从脚本起就是「Windows PowerShell」），名字图标都不归程序管。
            let latest = db::recent_messages(&conn, folder_id, 40, 0).unwrap_or_default();
            let get = |k: &str| db::get_setting(&conn, k).ok().flatten();
            let notify_on = get("notify_new_mail").as_deref() != Some("0");
            let only_inbox = get("notify_only_inbox").as_deref() == Some("1");
            let quiet = km_core::notify::in_quiet(
                &get("quiet_from").unwrap_or_default(),
                &get("quiet_to").unwrap_or_default(),
                km_core::notify::local_minutes(),
            );
            let dnd = get("dnd").as_deref() == Some("1");
            let want = notify_on && (!only_inbox || folder.role == "inbox") && !quiet && !dnd;
            // 卡片里只列这一轮真新到的（最多 3 行），别把文件夹里最近的老信都算进来
            let mut items: Vec<NoteItem> = latest
                .iter()
                .filter(|m| report.new_ids.contains(&m.id))
                .take(3)
                .map(note_item)
                .collect();
            if items.is_empty() {
                items = latest.iter().take(report.inserted.min(3)).map(note_item).collect();
            }
            attach_codes(&mut items, &hits);
            let mut payload = NewMailNote {
                title: format!("{} · {} 封新邮件", folder.display, report.inserted),
                count: report.inserted,
                sound: want && get("notify_sound").as_deref() != Some("0"),
                show: false,
                items,
                theme: get("theme").unwrap_or_else(|| "system".to_string()),
                variant: get("theme_variant").unwrap_or_else(|| "classic".to_string()),
                kind: "mail".to_string(),
            };
            // 桌面小窗弹不出来（极少见）才退回主窗口里的那张卡片
            let desktop = want && pop_desktop_note(&app, &payload);
            if want && !desktop {
                payload.show = true;
            }
            // 验证码已经画在小窗里就不用再弹一张应用内卡片；小窗没弹出来才补一张
            if !hits.is_empty() && !desktop {
                let _ = app.emit("km-codes", &hits);
            }
            if payload.sound {
                play_notify_sound(&get("notify_sound_name").unwrap_or_default());
            }
            let _ = app.emit("km-newmail", &payload);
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
    }
}

/* ------------------------------------------------------ 即时收取（IMAP IDLE） */

/// IDLE 线程发现某个收件箱有新信，就把 folder_id 丢进来，交给收信线程去收（同一个夹只排一次）
static IDLE_PENDING: Mutex<Vec<i64>> = Mutex::new(Vec::new());
/// 总控只启动一次
static IDLE_STARTED: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);
/// 测速互斥：手动点「测一下各通道速度」和后台自动测速不能同时打接口，
/// 两边一起冲只会把免费通道打进限流。
static BENCH_BUSY: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);
/// 自动测速总控只启动一次
static BENCH_LOOP_STARTED: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

/// 拿到测速权，用完（包括提前 return / 出错）自动还回去
struct BenchLease;
impl BenchLease {
    fn try_take() -> Option<BenchLease> {
        if BENCH_BUSY.swap(true, std::sync::atomic::Ordering::SeqCst) {
            None
        } else {
            Some(BenchLease)
        }
    }
}
impl Drop for BenchLease {
    fn drop(&mut self) {
        BENCH_BUSY.store(false, std::sync::atomic::Ordering::SeqCst);
    }
}

fn idle_push_on() -> bool {
    km_core::open_db()
        .ok()
        .and_then(|c| db::get_setting(&c, "idle_push").ok().flatten())
        .map(|v| v != "0")
        .unwrap_or(true)
}

fn idle_mark(folder_id: i64) {
    if let Ok(mut q) = IDLE_PENDING.lock() {
        if !q.contains(&folder_id) {
            q.push(folder_id);
        }
    }
}

fn idle_take() -> Option<i64> {
    let mut q = IDLE_PENDING.lock().ok()?;
    if q.is_empty() {
        None
    } else {
        Some(q.remove(0))
    }
}

/// 一条 IDLE 长连接盯住某个收件箱。断了就退避重连；服务器明说不支持 IDLE 就直接收工。
fn spawn_idle_watch(account: Account, folder_id: i64, stop: std::sync::Arc<std::sync::atomic::AtomicBool>) {
    std::thread::spawn(move || {
        use std::sync::atomic::Ordering;
        let mut delay = 5u64;
        log_push_seen(&format!("即时收取：开始盯 {} 的收件箱（folder {}）", account.email, folder_id));
        while !stop.load(Ordering::SeqCst) {
            if !idle_push_on() {
                std::thread::sleep(std::time::Duration::from_secs(20));
                continue;
            }
            let cfg = km_core::imap::ImapConfig::from_account(&account);
            let rt = match tokio::runtime::Builder::new_current_thread().enable_all().build() {
                Ok(rt) => rt,
                Err(_) => return,
            };
            // 挂上之前先要一次同步：断线那段时间到的信，服务器重连后只会告诉我们「现在一共几封」，
            // 不会再补一个「新信」事件，靠这一手把漏的补回来（已有邮件 inserted=0，不会重复弹）。
            idle_mark(folder_id);
            let r = rt.block_on(km_core::idle::watch(&cfg, "INBOX", || idle_mark(folder_id)));
            match r {
                Ok(()) => {
                    delay = 5;
                    std::thread::sleep(std::time::Duration::from_secs(3));
                }
                Err(e) => {
                    let msg = e.to_string();
                    if msg.contains("不支持 IDLE") {
                        log_push_seen(&format!("{} 的收件箱不支持 IDLE，继续用轮询：{msg}", account.email));
                        return;
                    }
                    log_push_seen(&format!("{} 的即时收取断线，{delay}s 后重连：{msg}", account.email));
                    // 退避别睡死，设置里关掉时能及时收手
                    for _ in 0..delay {
                        if stop.load(Ordering::SeqCst) || !idle_push_on() {
                            break;
                        }
                        std::thread::sleep(std::time::Duration::from_secs(1));
                    }
                    delay = (delay * 2).min(300);
                }
            }
        }
    });
}

/// 即时收取总控：
/// 1) 管理线程每 30 秒对一次「★ 常用账户的收件箱」，缺谁补谁、账号删了就把连接收掉；
/// 2) 收信线程从队列里取 folder_id 去收，跟定时同步共用闸门，撞车就把事件放回去等两秒。
fn start_idle_push(app: tauri::AppHandle) {
    if IDLE_STARTED.swap(true, std::sync::atomic::Ordering::SeqCst) {
        return;
    }
    log_push_seen("即时收取：总控已启动");
    {
        let app = app.clone();
        std::thread::spawn(move || {
            use std::sync::atomic::{AtomicBool, Ordering};
            let mut watched: std::collections::HashMap<i64, (std::sync::Arc<AtomicBool>, i64)> =
                std::collections::HashMap::new();
            loop {
                let conn = km_core::open_db();
                let (pinned, accounts, folders) = match &conn {
                    Ok(c) => (
                        db::pinned_accounts(c).unwrap_or_default(),
                        db::accounts(c).unwrap_or_default(),
                        db::folders_all(c).unwrap_or_default(),
                    ),
                    Err(_) => (Vec::new(), Vec::new(), Vec::new()),
                };
                drop(conn);
                // 关掉开关：把所有连接收掉（线程自己会因为 stop 立刻退出）
                if !idle_push_on() {
                    for (_, (stop, _)) in watched.iter() {
                        stop.store(true, Ordering::SeqCst);
                    }
                    watched.clear();
                    std::thread::sleep(std::time::Duration::from_secs(20));
                    continue;
                }
                // 账号取消常用 / 被删掉：收掉它的连接
                let alive: Vec<i64> = accounts.iter().map(|a| a.id).collect();
                let drop_ids: Vec<i64> = watched
                    .keys()
                    .copied()
                    .filter(|id| !pinned.contains(id) || !alive.contains(id))
                    .collect();
                for id in drop_ids {
                    if let Some((stop, _)) = watched.remove(&id) {
                        stop.store(true, Ordering::SeqCst);
                    }
                }
                for a in accounts.into_iter().filter(|a| pinned.contains(&a.id)) {
                    if watched.contains_key(&a.id) {
                        continue;
                    }
                    if let Some(f) = folders.iter().find(|f| f.account_id == a.id && f.role == "inbox") {
                        let stop = std::sync::Arc::new(AtomicBool::new(false));
                        watched.insert(a.id, (stop.clone(), f.id));
                        spawn_idle_watch(a, f.id, stop);
                    }
                }
                std::thread::sleep(std::time::Duration::from_secs(30));
            }
        });
    }
    {
        let app = app.clone();
        std::thread::spawn(move || loop {
            let Some(folder_id) = idle_take() else {
                std::thread::sleep(std::time::Duration::from_millis(400));
                continue;
            };
            if !idle_push_on() {
                continue;
            }
            match SyncGuard::try_enter() {
                Some(_busy) => {
                    // 收信会弹「N 封新邮件」，跟手动/定时收信完全同一条路
                    let _ = sync_folder_blocking(&app, folder_id);
                }
                None => {
                    idle_mark(folder_id);
                    std::thread::sleep(std::time::Duration::from_secs(2));
                }
            }
        });
    }
}

/// 侧栏视图（未读/红旗/草稿/收件箱全部/已发送/已删除）：跨账号查询
#[tauri::command]
fn view(
    state: tauri::State<'_, App>,
    kind: String,
    account_id: Option<i64>,
    limit: Option<i64>,
    offset: Option<i64>,
) -> Result<Vec<MessageRow>, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::view_messages(&conn, &kind, account_id, limit.unwrap_or(500), offset.unwrap_or(0))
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
    // 只删本地 + 记墓碑（下一轮同步不会再拉回来）。
    // 服务器那边交给「同步删除到服务器」那条手动命令：它走的是 \Deleted + EXPUNGE，
    // 在 Gmail 上等于永久删除（绕过垃圾箱），不能挂在每次删除上自动跑。
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::delete_messages(&conn, &ids).map_err(|e| e.to_string())
}

/// 批量旗标（星标）
#[tauri::command]
fn set_flagged(
    app: tauri::AppHandle,
    state: tauri::State<'_, App>,
    ids: Vec<i64>,
    flagged: bool,
) -> Result<usize, String> {
    let n = {
        let conn = state.conn.lock().map_err(|e| e.to_string())?;
        db::set_flagged_many(&conn, &ids, flagged).map_err(|e| e.to_string())?
    };
    // 星标也得推回服务器：不推的话，下一轮同步会拿服务器的 flags 盖回来，星标等于白点
    push_flagged_bg(app.clone(), ids.clone(), flagged);
    let _ = app.emit("km-mails-changed", ());
    Ok(n)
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
    app: tauri::AppHandle,
    state: tauri::State<'_, App>,
    email: String,
    secret: String,
    display_name: Option<String>,
    imap_host: Option<String>,
    imap_port: Option<u16>,
    smtp_host: Option<String>,
    smtp_port: Option<u16>,
    oauth_refresh: Option<String>,
    proxy: Option<String>,
) -> Result<i64, String> {
    let email = email.trim().to_string();
    let mut na = km_core::model::NewAccount::with_defaults(&email, secret.trim());
    if let Some(p) = proxy {
        na.proxy = p.trim().to_string();
    }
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
    // 是「新添的一个邮箱」还是「改已有账号的设置」：只有前者才自动全量收取
    let is_new = db::accounts(&conn)
        .map(|list| !list.iter().any(|a| a.email.eq_ignore_ascii_case(&email)))
        .unwrap_or(false);
    let id = db::upsert_account(&conn, &na).map_err(|e| e.to_string())?;
    if let Some(rt) = oauth_refresh {
        if !rt.trim().is_empty() {
            db::set_account_oauth(&conn, id, rt.trim()).map_err(|e| e.to_string())?;
        }
    }
    // 新邮箱默认直接把历史邮件全收进来（只收 inbox/sent/archive/drafts，
    // 只拉本地缺的），设置里 new_account_full_sync=0 可以关掉
    let auto_full = db::get_setting(&conn, "new_account_full_sync")
        .ok()
        .flatten()
        .as_deref()
        != Some("0");
    drop(conn);
    if is_new && auto_full {
        // 后台线程跑，不占界面这把锁，添加账户的弹窗立刻就能关掉
        let handle = app.clone();
        std::thread::spawn(move || {
            // 这一轮的结果得让用户看见：失败也要说出来，别只显示「拉取完了」却是 0 封
            let msg = run_full_sync(&handle, Some(id));
            let _ = handle.emit(
                "km-acct-fullsync",
                serde_json::json!({ "accountId": id, "msg": msg }),
            );
        });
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

/// 打开 Windows「默认应用」设置页（用户要手动把「邮件」改成 KikiMail 时用）
#[tauri::command]
fn open_default_apps() -> Result<(), String> {
    std::process::Command::new("cmd")
        .args(["/c", "start", "", "ms-settings:defaultapps"])
        .spawn()
        .map_err(|e| format!("打不开设置页：{e}"))?;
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

/// 测试连接：拿界面里刚填的那几个值真连一次 IMAP（只列文件夹，不落库、不建账号）
#[tauri::command]
async fn probe_imap(
    email: String,
    secret: String,
    imap_host: String,
    imap_port: Option<u16>,
    proxy: Option<String>,
) -> Result<String, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let host = imap_host.trim().to_string();
        if host.is_empty() {
            return Err("先填 IMAP 服务器".to_string());
        }
        let email = email.trim().to_string();
        if email.is_empty() {
            return Err("先填邮箱地址".to_string());
        }
        if secret.trim().is_empty() {
            return Err("先填密码 / 授权码".to_string());
        }
        // 造一个不落库的临时账号，走跟正常收信完全同一条连接路径
        let acc = km_core::model::Account {
            id: 0,
            display_name: email.clone(),
            email: email.clone(),
            provider: String::new(),
            imap_host: host.clone(),
            imap_port: imap_port.unwrap_or(993),
            smtp_host: String::new(),
            smtp_port: 465,
            smtp_ssl: true,
            starttls: false,
            username: email,
            secret: secret.trim().to_string(),
            oauth: String::new(),
            oauth_secret: String::new(),
            color: String::new(),
            signature: String::new(),
            sync_days: 30,
            proxy: proxy.unwrap_or_default().trim().to_string(),
        };
        let cfg = km_core::imap::ImapConfig::from_account(&acc);
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .map_err(|e| e.to_string())?;
        let remote = rt
            .block_on(km_core::imap::list_folders(&cfg))
            .map_err(|e| format!("{e}"))?;
        let names: Vec<String> = remote.iter().take(5).map(|f| f.name.clone()).collect();
        Ok(format!(
            "连上了：{} 个文件夹（{}）",
            remote.len(),
            if names.is_empty() {
                "没有可列出的文件夹".to_string()
            } else {
                names.join("、")
            }
        ))
    })
    .await
    .map_err(|e| e.to_string())?
}

/// 测试代理：只介质代理能不能打通到这台邮箱的 IMAP 端口（不登录、不建连接池）。
/// 填了代理却连不上，用户一眼就知道是代理的问题还是账号的问题。
#[tauri::command]
async fn probe_proxy(proxy: String, host: String, port: Option<u16>) -> Result<String, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let p = proxy.trim().to_string();
        if p.is_empty() {
            return Err("先填代理地址，比如 http://127.0.0.1:7890".to_string());
        }
        if km_core::proxyconn::split_proxy(&p).is_none() {
            return Err(format!("地址看不懂：{p}（写成 http://主机:端口，只支持 HTTP 代理）"));
        }
        let host = if host.trim().is_empty() { "imap.gmail.com".to_string() } else { host.trim().to_string() };
        let port = port.unwrap_or(993);
        let t0 = std::time::Instant::now();
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .map_err(|e| e.to_string())?;
        match rt.block_on(km_core::proxyconn::open(
            Some(&p),
            &host,
            port,
            std::time::Duration::from_secs(12),
        )) {
            Ok(_) => Ok(format!(
                "代理能用：经 {p} 连到了 {host}:{port}（{} ms）",
                t0.elapsed().as_millis()
            )),
            Err(e) => Err(format!("代理连不上：{e}")),
        }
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
    let rows = db::attachments(&conn, message_id).map_err(|e| e.to_string())?;
    // 读到附件就顺手把邮件上的「有附件」补齐，修掉老版本抓完文件没打标记的那些
    if !rows.is_empty() {
        let _ = km_core::attfetch::mark_attached(&conn, message_id);
    }
    Ok(rows)
}

/// 这封邮件里 `cid:` 内嵌图（正文引用的图片附件）：读成 data URL 给 iframe 用
#[tauri::command]
fn message_images(
    state: tauri::State<'_, App>,
    message_id: i64,
) -> Result<Vec<km_core::inlineimg::InlineImage>, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    km_core::inlineimg::inline_images(&conn, message_id).map_err(|e| e.to_string())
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

#[derive(Serialize)]
struct SaveAllResult {
    dir: String,
    ok: usize,
    fail: usize,
}

/// 系统「下载」目录；没有就退回用户主目录
#[tauri::command]
fn download_dir() -> String {
    let home = std::env::var("USERPROFILE").unwrap_or_else(|_| ".".into());
    let dl = std::path::PathBuf::from(&home).join("Downloads");
    if dl.is_dir() {
        dl.to_string_lossy().to_string()
    } else if std::path::Path::new(&home).is_dir() {
        home
    } else {
        std::env::temp_dir().to_string_lossy().to_string()
    }
}

/// 全部下载：把这封邮件的附件一次拷到某个文件夹（不传 dir 就存到「下载」）
#[tauri::command]
fn save_attachments_to_dir(
    state: tauri::State<'_, App>,
    message_id: i64,
    dir: Option<String>,
) -> Result<SaveAllResult, String> {
    let dir = match dir.filter(|d| !d.trim().is_empty()) {
        Some(d) => d,
        None => download_dir(),
    };
    let base = std::path::PathBuf::from(&dir);
    std::fs::create_dir_all(&base).map_err(|e| format!("这个文件夹建不出来：{e}"))?;
    let rows: Vec<(String, String)> = {
        let conn = state.conn.lock().map_err(|e| e.to_string())?;
        let mut stmt = conn
            .prepare("SELECT name, path FROM attachments WHERE message_id=?1 ORDER BY id")
            .map_err(|e| e.to_string())?;
        let v = stmt
            .query_map([message_id], |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)))
            .map_err(|e| e.to_string())?
            .collect::<std::result::Result<Vec<_>, _>>()
            .map_err(|e| e.to_string())?;
        v
    };
    if rows.is_empty() {
        return Err("这封邮件没有能下载的附件".into());
    }
    let mut ok = 0usize;
    let mut fail = 0usize;
    for (name, path) in rows {
        let src = std::path::Path::new(&path);
        if !src.exists() {
            fail += 1;
            continue;
        }
        let mut dest = base.join(&name);
        // 重名就加 (1)(2)，别把先下的那批覆盖掉
        if dest.exists() {
            let stem = std::path::Path::new(&name)
                .file_stem()
                .and_then(|s| s.to_str())
                .unwrap_or("file")
                .to_string();
            let ext = std::path::Path::new(&name)
                .extension()
                .and_then(|s| s.to_str())
                .map(|e| format!(".{e}"))
                .unwrap_or_default();
            for i in 1..500 {
                let cand = base.join(format!("{stem} ({i}){ext}"));
                if !cand.exists() {
                    dest = cand;
                    break;
                }
            }
        }
        match std::fs::copy(src, &dest) {
            Ok(_) => ok += 1,
            Err(_) => fail += 1,
        }
    }
    Ok(SaveAllResult { dir, ok, fail })
}

#[derive(Serialize)]
struct FetchFilesResult {
    added: Vec<km_core::model::AttachmentRow>,
    note: String,
}

/// 「获取」：把正文里的下载链接抓下来，变成这封邮件的附件。
/// 分三段跑：直链抓取（要数据库锁，很快）→ 网页里点下载（十几秒，不占锁，界面不卡）→ 入库。
#[tauri::command]
async fn fetch_mail_files(app: tauri::AppHandle, message_id: i64) -> Result<FetchFilesResult, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<App>();
        let (mut out, pages) = {
            let conn = state.conn.lock().map_err(|e| e.to_string())?;
            km_core::attfetch::fetch_static(&conn, message_id).map_err(|e| e.to_string())?
        };
        if !pages.is_empty() {
            // 这段开着无头浏览器点下载，绝不能攥着数据库锁
            let files = km_core::attfetch::grab_pages(message_id, &pages);
            let got = {
                let conn = state.conn.lock().map_err(|e| e.to_string())?;
                km_core::attfetch::save_pages(&conn, message_id, files).map_err(|e| e.to_string())?
            };
            if !got.is_empty() {
                out.note = if out.note.is_empty() {
                    format!("{} 个是从网页里点下载拿到的", got.len())
                } else {
                    format!("{}，{} 个是从网页里点下载拿到的", out.note, got.len())
                };
                out.added.extend(got);
            }
        }
        Ok::<FetchFilesResult, String>(FetchFilesResult { added: out.added, note: out.note })
    })
    .await
    .map_err(|e| format!("下载线程挂了：{e}"))?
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
                .join("KikiMail-extract")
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
    let base = km_core::todo_dir();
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
        let route = km_core::translate::route_from_settings(&conn);
        km_core::translate::translate_mail_ex(&conn, id, &lang.unwrap_or_default(), &route)
            .map_err(|e| e.to_string())
    })
    .await
    .map_err(|e| e.to_string())?
}

/// 一次算好「每个聚合组多少封」，设置页几十上百条规则也只走一次
#[derive(serde::Deserialize)]
struct AggItemIn {
    kind: String,
    kw: String,
}

#[tauri::command]
async fn agg_counts(
    app: tauri::AppHandle,
    account_id: Option<i64>,
    folder_id: Option<i64>,
    groups: Vec<Vec<AggItemIn>>,
) -> Result<Vec<i64>, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<App>();
        let conn = state.conn.lock().map_err(|e| e.to_string())?;
        let gs: Vec<Vec<(String, String)>> = groups
            .into_iter()
            .map(|g| g.into_iter().map(|i| (i.kind, i.kw)).collect())
            .collect();
        km_core::db::agg_group_counts(&conn, account_id, folder_id, &gs).map_err(|e| e.to_string())
    })
    .await
    .map_err(|e| e.to_string())?
}

/// 一条聚合规则到底命中多少封（不受列表已经加载了几页影响）
#[tauri::command]
async fn agg_rows(
    app: tauri::AppHandle,
    account_id: Option<i64>,
    folder_id: Option<i64>,
    kind: String,
    kw: String,
    limit: Option<i64>,
) -> Result<Vec<km_core::model::MessageRow>, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<App>();
        let conn = state.conn.lock().map_err(|e| e.to_string())?;
        km_core::db::agg_messages(
            &conn,
            account_id,
            folder_id,
            &kind,
            &kw,
            limit.unwrap_or(200_000),
        )
        .map_err(|e| e.to_string())
    })
    .await
    .map_err(|e| e.to_string())?
}

/// 译一段文字。「翻译直接落在原文位置」是一段一段改的，所以单独开一个按段翻的入口；
/// 某一段翻不了就留着原文，不会整封失败。
#[tauri::command]
async fn translate_text(app: tauri::AppHandle, text: String, lang: Option<String>) -> Result<String, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let want = lang.unwrap_or_default();
        let target = km_core::translate::pick_target(&text, &want);
        let state = app.state::<App>();
        let route = {
            let conn = state.conn.lock().map_err(|e| e.to_string())?;
            km_core::translate::route_from_settings(&conn)
        };
        km_core::translate::translate_text_ex(&text, &target, &route).map_err(|e| e.to_string())
    })
    .await
    .map_err(|e| e.to_string())?
}

/// 真跑一遍测速：界面点按钮、后台定时两边共用。跑完顺手把结果和时间写进设置表，
/// 翻译通道选「最快通道」时就是按这张表从快到慢挑的。
fn run_bench(state: &App, lang: Option<String>) -> Result<Vec<km_core::translate::BenchRow>, String> {
    let route = {
        let conn = state.conn.lock().map_err(|e| e.to_string())?;
        km_core::translate::route_from_settings(&conn)
    };
    let probe = "Good morning. This is a translation speed test.";
    let target = km_core::translate::pick_target(probe, &lang.unwrap_or_default());
    let rows = km_core::translate::bench(&route, &target);
    if let Ok(json) = serde_json::to_string(&rows) {
        if let Ok(conn) = state.conn.lock() {
            let _ = km_core::db::set_setting(&conn, "translate_bench", &json);
            let at = std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|d| d.as_secs())
                .unwrap_or(0);
            let _ = km_core::db::set_setting(&conn, "translate_bench_at", &at.to_string());
        }
    }
    Ok(rows)
}

/// 设置表里存的上一份测速结果
fn cached_bench(state: &App) -> Option<Vec<km_core::translate::BenchRow>> {
    let conn = state.conn.lock().ok()?;
    let json = km_core::db::get_setting(&conn, "translate_bench").ok().flatten()?;
    let rows: Vec<km_core::translate::BenchRow> = serde_json::from_str(&json).ok()?;
    if rows.is_empty() { None } else { Some(rows) }
}

/// 逐个通道测速：设置 → 翻译页点「测速」用。同时并发试一句，回每个通道的可用性与耗时。
#[tauri::command]
async fn translate_bench(app: tauri::AppHandle, lang: Option<String>) -> Result<Vec<km_core::translate::BenchRow>, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<App>();
        // 后台自动测速可能正好在跑（一次十几秒到半分钟）：等它测完，把那份结果交给界面。
        // 两边各测一遍只会把免费通道一起打成限流。
        for _ in 0..70 {
            if let Some(_lease) = BenchLease::try_take() {
                return run_bench(&state, lang.clone());
            }
            std::thread::sleep(std::time::Duration::from_millis(500));
            if let Some(rows) = cached_bench(&state) {
                return Ok(rows);
            }
        }
        cached_bench(&state).ok_or_else(|| "后台自动测速还没跑完，十几秒后再点一次".to_string())
    })
    .await
    .map_err(|e| e.to_string())?
}

/// 「每 x 分钟自动测速」：每 60 秒醒一次看是否到点，到点就跑一遍 bench 写回设置表。
/// 「最快通道」完全按这张表排序，所以必须让它自己更新，否则用户永远在用第一次测的那份分量。
fn start_bench_loop(app: tauri::AppHandle) {
    if BENCH_LOOP_STARTED.swap(true, std::sync::atomic::Ordering::SeqCst) {
        return;
    }
    let _ = std::thread::Builder::new().name("km-bench-loop".into()).spawn(move || loop {
        std::thread::sleep(std::time::Duration::from_secs(60));
        // 自己开一条连接读写，别占着主连接（设置窗可能正开着）
        let Ok(conn) = km_core::open_db() else { continue };
        let get = |k: &str| km_core::db::get_setting(&conn, k).ok().flatten().unwrap_or_default();
        if get("translate_bench_auto") == "0" {
            continue;
        }
        let every: u64 = get("translate_bench_every").trim().parse::<u64>().unwrap_or(30).clamp(1, 720);
        let last: u64 = get("translate_bench_at").trim().parse::<u64>().unwrap_or(0);
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_secs())
            .unwrap_or(0);
        // 上次测过且还没到点：什么也不做
        if last > 0 && now.saturating_sub(last) < every * 60 {
            continue;
        }
        let Some(_lease) = BenchLease::try_take() else { continue };
        let route = km_core::translate::route_from_settings(&conn);
        let probe = "Good morning. This is a translation speed test.";
        let target = km_core::translate::pick_target(probe, "");
        let rows = km_core::translate::bench(&route, &target);
        if rows.is_empty() {
            continue;
        }
        if let Ok(json) = serde_json::to_string(&rows) {
            let _ = km_core::db::set_setting(&conn, "translate_bench", &json);
            let _ = km_core::db::set_setting(&conn, "translate_bench_at", &now.to_string());
        }
        drop(conn);
        // 设置窗正开着的话，界面能立刻看到「上次」和排序变了
        let _ = app.emit("km-bench", &rows);
    });
}

/// 这几种错基本都是一下子过去的事：TLS 握手、连接被掐、超时。
/// 收信线程遇到它们先歇一秒再来一次，别直接报「失败」打扰用户。
fn transient_net_error(msg: &str) -> bool {
    [
        "TLS 握手失败",
        "连接被关掉",
        "连不上",
        "timed out",
        "超时",
        "eof",
        "EOF",
        "reset",
        "connection closed",
    ]
    .iter()
    .any(|k| msg.contains(k))
}

/// 收全部：所有账号、所有常规文件夹并发收一遍（多线程同步收取）
///
/// 每个线程自己开一条库连接 + 一条单线程 Runtime，互不排队；163/QQ 这类服务器
/// 对单账号并发连接有上限，这里最多 4 路。标签视图（[Gmail]/所有邮件 之类）跳过，
/// 同一封邮件会同时出现在多个视图里，按视图收会互相搬走。
#[tauri::command]
async fn sync_all(app: tauri::AppHandle) -> Result<String, String> {
    sync_impl(app, false).await
}

/// 只收「★ 设为常用」那几个账户的收件箱：给「常用收件箱」单独设的短间隔用。
#[tauri::command]
async fn sync_quick(app: tauri::AppHandle) -> Result<String, String> {
    sync_impl(app, true).await
}

/// 定时收信的公共实现。`pinned_inbox_only` 为 true 时只收常用账户的 inbox，
/// 为 false 时收全部账户的六类角色文件夹（原来 sync_all 的行为）。
async fn sync_impl(app: tauri::AppHandle, pinned_inbox_only: bool) -> Result<String, String> {
    tauri::async_runtime::spawn_blocking(move || {
        const ROLES: [&str; 6] = ["inbox", "sent", "drafts", "junk", "trash", "archive"];
        // 上一轮还没收完（大邮箱一次要一分多钟）：这一轮直接跳过，别叠并发连接
        let _busy = match SyncGuard::try_enter() {
            Some(g) => g,
            None => return Ok("正在收取中，这一轮先跳过".to_string()),
        };
        let conn = km_core::open_db().map_err(|e| e.to_string())?;
        let folders = db::folders_all(&conn).map_err(|e| e.to_string())?;
        // 常用收件箱模式：先取 ★ 设为常用的账户 id
        let pinned = if pinned_inbox_only {
            db::pinned_accounts(&conn).map_err(|e| e.to_string())?
        } else {
            Vec::new()
        };
        drop(conn);

        // 第四个元素是 role：垃圾邮件 / 已删除夹里新收的信只落库、不弹「新邮件」提示
        let jobs: Vec<(i64, i64, String, String)> = folders
            .into_iter()
            .filter(|f| ROLES.contains(&f.role.as_str()))
            .filter(|f| !f.name.starts_with("[Gmail]") && !f.name.starts_with("[Google Mail]"))
            .filter(|f| !pinned_inbox_only || (pinned.contains(&f.account_id) && f.role == "inbox"))
            .map(|f| (f.account_id, f.id, f.name, f.role))
            .collect();
        if jobs.is_empty() {
            if pinned_inbox_only {
                return Ok("常用收件箱没有要收的：先把邮箱 ★ 设为常用，或本机还没开始收信".to_string());
            }
            return Ok("没有可收取的文件夹".to_string());
        }
        let total_folders = jobs.len();
        let queue = std::sync::Arc::new(std::sync::Mutex::new(jobs));
        // (拉取数, 正常夹新增数, 垃圾/已删除夹新增数, 错误)
        let stats = std::sync::Arc::new(std::sync::Mutex::new((
            0usize,
            0usize,
            0usize,
            Vec::<String>::new(),
            Vec::<i64>::new(),
        )));
        let threads = std::cmp::min(4, total_folders);

        let mut handles = Vec::new();
        for _ in 0..threads {
            let queue = queue.clone();
            let stats = stats.clone();
            handles.push(std::thread::spawn(move || {
                let rt = match tokio::runtime::Builder::new_current_thread().enable_all().build() {
                    Ok(rt) => rt,
                    Err(_) => return,
                };
                let conn = match km_core::open_db() {
                    Ok(c) => c,
                    Err(_) => return,
                };
                let limit = sync_limit(&conn);   // 0 = 该文件夹全量
                loop {
                    let job = {
                        let mut q = queue.lock().unwrap();
                        q.pop()
                    };
                    let Some((account_id, _folder_id, folder_name, role)) = job else { break };
                    let account = db::accounts(&conn)
                        .ok()
                        .and_then(|list| list.into_iter().find(|a| a.id == account_id));
                    let Some(account) = account else {
                        stats.lock().unwrap().3.push(format!("账号 {account_id} 不见了"));
                        continue;
                    };
                    // 偶发的 TLS 握手失败 / 连接被掐（境外服务器在并发收信时比较常见）
                    // 重试一次就基本能过；两次都失败才记成真失败
                    let mut rep = rt
                        .block_on(sync::sync_folder(&conn, &account, &folder_name, limit))
                        .map_err(|e| e.to_string());
                    if let Err(ref e) = rep {
                        if transient_net_error(e) {
                            std::thread::sleep(std::time::Duration::from_millis(1500));
                            rep = rt
                                .block_on(sync::sync_folder(&conn, &account, &folder_name, limit))
                                .map_err(|e| e.to_string());
                        }
                    }
                    match rep {
                        Ok(rep) => {
                            let junkish = role == "junk" || role == "trash";
                            let mut s = stats.lock().unwrap();
                            s.0 += rep.fetched;
                            s.4.extend(rep.new_ids.iter().copied());
                            if junkish {
                                s.2 += rep.inserted;
                            } else {
                                s.1 += rep.inserted;
                            }
                        }
                        Err(e) => {
                            stats.lock().unwrap().3.push(format!("{folder_name}：{e}"));
                        }
                    }
                }
            }));
        }
        for h in handles {
            let _ = h.join();
        }

        let (fetched, inserted, noise, errors, new_ids) = {
            let s = stats.lock().unwrap();
            (s.0, s.1, s.2, s.3.clone(), s.4.clone())
        };
        // 收完了给一次托盘/角标刷新；有验证码就一并推给前端弹窗
        show_unread(&app);
        if inserted > 0 {
            if let Ok(conn) = km_core::open_db() {
                let hits = km_core::codes::recent(&conn, 1800, 5);
                let get = |k: &str| db::get_setting(&conn, k).ok().flatten();
                let show = get("notify_new_mail").as_deref() != Some("0")
                    && get("dnd").as_deref() != Some("1")
                    && !km_core::notify::in_quiet(
                        &get("quiet_from").unwrap_or_default(),
                        &get("quiet_to").unwrap_or_default(),
                        km_core::notify::local_minutes(),
                    );
                let latest = db::view_messages(&conn, "inbox_all", None, 40, 0).unwrap_or_default();
                // 只列这一轮新到的（最多 3 行）；一封都没有（比如全是垃圾夹的）就退回旧的取最近几封
                let mut items: Vec<NoteItem> = latest
                    .iter()
                    .filter(|m| new_ids.contains(&m.id))
                    .take(3)
                    .map(note_item)
                    .collect();
                if items.is_empty() {
                    items = latest.iter().take(inserted.min(3)).map(note_item).collect();
                }
                attach_codes(&mut items, &hits);
                let mut note = NewMailNote {
                    title: format!(
                        "{} · {inserted} 封新邮件",
                        if pinned_inbox_only { "常用收件箱" } else { "全部邮箱" }
                    ),
                    count: inserted,
                    show: false,
                    sound: show && get("notify_sound").as_deref() != Some("0"),
                    items,
                    theme: get("theme").unwrap_or_else(|| "system".to_string()),
                    variant: get("theme_variant").unwrap_or_else(|| "classic".to_string()),
                    kind: "mail".to_string(),
                };
                let desktop = show && pop_desktop_note(&app, &note);
                if show && !desktop {
                    note.show = true;
                }
                // 小窗里已经显示过验证码，就不必再单独弹一张应用内卡片
                if !hits.is_empty() && !desktop {
                    let _ = app.emit("km-codes", &hits);
                }
                if note.sound {
                    play_notify_sound(&get("notify_sound_name").unwrap_or_default());
                }
                let _ = app.emit("km-newmail", &note);
            }
        }
        let mut msg = format!("{total_folders} 个文件夹并发收取：拉取 {fetched} 封，新增 {inserted} 封");
        if noise > 0 {
            msg.push_str(&format!("；垃圾/已删除另有 {noise} 封，不提醒"));
        }
        if !errors.is_empty() {
            msg.push_str(&format!("；{} 个夹子失败（{}）", errors.len(), errors.join("；")));
        }
        Ok(msg)
    })
    .await
    .map_err(|e| e.to_string())?
}

/// 全量收取的公共实现：把每个文件夹里「服务器上有、本地还没有」的邮件全拉下来。
///
/// `only_account` 为 Some 时只收那一个账号（新加账号后的自动全量就走这里）。
/// 串行收：同账号只开一条连接，Gmail/163 这类服务器对并发连接卡得紧，
/// 抢并发反而容易触发限流；进度通过 `km-sync-progress` 事件推给界面。
fn run_full_sync(app: &tauri::AppHandle, only_account: Option<i64>) -> String {
    // 跟定时同步互斥：几千封的全量收取正跑着，别再叠一轮并发登录
    let _busy = match SyncGuard::try_enter() {
        Some(g) => g,
        None => return "正在收取中（等这一轮收完再点全量）".to_string(),
    };
    // 垃圾箱 / 已删除 / 垃圾邮件不收：几万封没有留存价值，还特别拖时间。
    // 其余全收 —— 包括自建的「我的文件夹」。原来只认 inbox/sent/archive/drafts 四类，
    // 自定义文件夹里的历史邮件永远进不来，搜索出来就比别的客户端少一截（用户报的）。
    let folders = match km_core::open_db() {
        Ok(conn) => db::folders_all(&conn).unwrap_or_default(),
        Err(e) => return format!("打不开库：{e}"),
    };
    let jobs: Vec<(i64, String)> = folders
        .into_iter()
        .filter(|f| f.role != "trash" && f.role != "junk")
        .filter(|f| {
            let n = f.name.to_lowercase();
            !(n.contains("已删除") || n.contains("垃圾") || n.contains("trash") || n.contains("junk") || n.contains("deleted"))
        })
        .filter(|f| !f.name.starts_with("[Gmail]") && !f.name.starts_with("[Google Mail]"))
        .filter(|f| only_account.map_or(true, |id| f.account_id == id))
        .map(|f| (f.account_id, f.name))
        .collect();
    if jobs.is_empty() {
        return "没有可收取的文件夹".to_string();
    }
    let total = jobs.len();
    let rt = match tokio::runtime::Builder::new_current_thread().enable_all().build() {
        Ok(rt) => rt,
        Err(e) => return format!("起不了运行时：{e}"),
    };
    let conn = match km_core::open_db() {
        Ok(c) => c,
        Err(e) => return format!("打不开库：{e}"),
    };
    let mut fetched = 0usize;
    let mut inserted = 0usize;
    let mut purged = 0usize;
    let mut errors: Vec<String> = Vec::new();

    for (i, (account_id, folder_name)) in jobs.iter().enumerate() {
        let account = db::accounts(&conn)
            .ok()
            .and_then(|list| list.into_iter().find(|a| a.id == *account_id));
        let Some(account) = account else {
            errors.push(format!("账号 {account_id} 不见了"));
            continue;
        };
        // 开收之前先推一次：界面靠它把「正在收取 X」写出来
        let _ = app.emit(
            "km-sync-progress",
            serde_json::json!({
                "done": i, "total": total, "folder": folder_name,
                "fetched": fetched, "inserted": inserted, "running": true,
            }),
        );
        // 同一夹子跑两次也安全（只拉本地缺的），所以碰上偶发断连就歇一秒重来
        let run = |rt: &tokio::runtime::Runtime, base_f: usize, base_i: usize| {
            rt.block_on(sync::sync_folder_full(&conn, &account, folder_name, 0, |f, n| {
                // 每 200 封报一次：文件夹级的进度 + 这个夹子已经拉了多少
                let _ = app.emit(
                    "km-sync-progress",
                    serde_json::json!({
                        "done": i, "total": total, "folder": folder_name,
                        "fetched": base_f + f, "inserted": base_i + n, "running": true,
                    }),
                );
            }))
            .map_err(|e| e.to_string())
        };
        let mut rep = run(&rt, fetched, inserted);
        if let Err(ref e) = rep {
            if transient_net_error(e) {
                std::thread::sleep(std::time::Duration::from_millis(1500));
                rep = run(&rt, fetched, inserted);
            }
        }
        match rep {
            Ok(rep) => {
                fetched += rep.fetched;
                inserted += rep.inserted;
                purged += rep.purged;
            }
            Err(e) => errors.push(format!("{folder_name}：{e}")),
        }
        let _ = app.emit(
            "km-sync-progress",
            serde_json::json!({
                "done": i + 1, "total": total, "folder": folder_name,
                "fetched": fetched, "inserted": inserted, "running": i + 1 < total,
            }),
        );
    }
    drop(conn);

    // 全量补历史不弹「N 封新邮件」小窗：几千封老信一起弹会炸屏，只刷角标和列表
    show_unread(app);
    let _ = app.emit(
        "km-sync-done",
        serde_json::json!({"full": true, "fetched": fetched, "inserted": inserted}),
    );
    let mut msg = format!("全量收取：{total} 个文件夹，拉取 {fetched} 封，新增 {inserted} 封");
    if purged > 0 {
        msg.push_str(&format!("，清掉 {purged} 封服务器上已删除的"));
    }
    if !errors.is_empty() {
        msg.push_str(&format!("；{} 个夹子失败（{}）", errors.len(), errors.join("；")));
    }
    msg
}

/// 全量收取（菜单里的「全量收取（全部历史邮件）」）：不受「每次收取 N 封」限制
#[tauri::command]
async fn sync_full(app: tauri::AppHandle, account_id: Option<i64>) -> Result<String, String> {
    tauri::async_runtime::spawn_blocking(move || run_full_sync(&app, account_id))
        .await
        .map_err(|e| e.to_string())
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

/// 朗读进程还活着吗：前端靠它知道「念完了」，把按钮复位成 🔊
#[tauri::command]
fn speak_running(state: tauri::State<'_, App>) -> Result<bool, String> {
    let mut slot = state.speaking.lock().map_err(|e| e.to_string())?;
    match slot.as_mut() {
        None => Ok(false),
        Some(child) => match child.try_wait() {
            Ok(None) => Ok(true),           // 还在念
            Ok(Some(_)) => {                // 已经念完，收掉，别留着一个僵尸句柄
                *slot = None;
                Ok(false)
            }
            Err(_) => {
                *slot = None;
                Ok(false)
            }
        },
    }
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
    let (targets, add, remove) = {
        let conn = state.conn.lock().map_err(|e| e.to_string())?;
        let before = db::message_labels(&conn, id).map_err(|e| e.to_string())?;
        let split = |s: &str| -> Vec<String> {
            s.split(',').map(|x| x.trim().to_string()).filter(|x| !x.is_empty()).collect()
        };
        let old = split(&before);
        let new = split(&labels);
        db::set_labels(&conn, id, &labels).map_err(|e| e.to_string())?;
        let add: Vec<String> = new.iter().filter(|x| !old.contains(x)).cloned().collect();
        let remove: Vec<String> = old.iter().filter(|x| !new.contains(x)).cloned().collect();
        let targets = db::label_targets(&conn, &[id]).map_err(|e| e.to_string())?;
        (targets, add, remove)
    };
    spawn_push_labels(targets, add, remove);
    Ok(())
}

/// 标签推送（后台跑，界面不等）：按「账号 + 邮箱」分组，一组开一次连接。
fn spawn_push_labels(targets: Vec<(i64, String, u32)>, add: Vec<String>, remove: Vec<String>) {
    if targets.is_empty() || (add.is_empty() && remove.is_empty()) {
        return;
    }
    tauri::async_runtime::spawn(async move {
        let _ = tauri::async_runtime::spawn_blocking(move || {
            let mut groups: std::collections::HashMap<(i64, String), Vec<u32>> =
                std::collections::HashMap::new();
            for (acc, mailbox, uid) in targets {
                groups.entry((acc, mailbox)).or_default().push(uid);
            }
            let Ok(conn) = km_core::open_db() else { return };
            for ((acc_id, mailbox), uids) in groups {
                let Ok(Some(account)) = db::account_by_id(&conn, acc_id) else { continue };
                let cfg = km_core::imap::ImapConfig::from_account(&account);
                let Ok(rt) = tokio::runtime::Builder::new_current_thread().enable_all().build()
                else { continue };
                let _ = rt.block_on(km_core::imap::push_labels(&cfg, &mailbox, &uids, &add, &remove));
            }
        })
        .await;
    });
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
    proxy: Option<String>,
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
    .map_err(|e| e.to_string())?;
    // 代理单独存：界面里留空就是「不走这个账户自己的代理」
    if let Some(p) = proxy {
        db::set_account_proxy(&conn, id, &p).map_err(|e| e.to_string())?;
    }
    Ok(())
}

/// 账户当前完整配置（邮箱设置窗要回填连接参数和加密方式）
#[tauri::command]
fn account_detail(state: tauri::State<'_, App>, id: i64) -> Result<serde_json::Value, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    conn.query_row(
        "SELECT email, display_name, color, signature, sync_days,
                imap_host, imap_port, smtp_host, smtp_port, smtp_ssl, starttls, oauth,
                COALESCE(proxy,'')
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
                "proxy": r.get::<_, String>(12)?,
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
        let del = rt.block_on(km_core::imap::delete_folder(&cfg, &folder.name));
        if let Err(e) = del {
            let es = e.to_string();
            let low = es.to_lowercase();
            // 服务器上本来就没了（别的客户端删过 / 只是本地残留行）：本地这行照样得能清掉
            if !(low.contains("nonexistent") || low.contains("unknown folder")) {
                return Err(es);
            }
        }
        db::remove_folder(&conn, folder_id).map_err(|e| e.to_string())
    })
    .await
    .map_err(|e| e.to_string())?
}

/// 改文件夹名：先服务器 RENAME，成了再改本地（子夹前缀也一起换）
#[tauri::command]
async fn folder_rename(app: tauri::AppHandle, folder_id: i64, new_name: String) -> Result<String, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let conn = km_core::open_db().map_err(|e| e.to_string())?;
        let folder = db::folder_by_id(&conn, folder_id)
            .map_err(|e| e.to_string())?
            .ok_or_else(|| "找不到这个文件夹".to_string())?;
        if matches!(folder.role.as_str(), "inbox" | "sent" | "drafts" | "trash" | "junk") {
            return Err("系统文件夹不能改名".into());
        }
        let leaf = new_name.trim().to_string();
        if leaf.is_empty() || leaf.contains('/') || leaf.contains('\\') {
            return Err("名字不能为空，也不能带斜杠".into());
        }
        let mut parts: Vec<String> = folder.name.split(['/', '\\']).map(|x| x.to_string()).filter(|x| !x.is_empty()).collect();
        if parts.is_empty() {
            parts.push(leaf.clone());
        } else {
            let last = parts.len() - 1;
            parts[last] = leaf.clone();
        }
        let sep = if folder.name.contains('\\') && !folder.name.contains('/') { "\\" } else { "/" };
        let target = parts.join(sep);
        let shown = parts.join(" / ");
        if target != folder.name {
            let account = db::account_by_id(&conn, folder.account_id)
                .map_err(|e| e.to_string())?
                .ok_or_else(|| "找不到这个账号".to_string())?;
            let cfg = km_core::imap::ImapConfig::from_account(&account);
            let rt = tokio::runtime::Builder::new_current_thread()
                .enable_all()
                .build()
                .map_err(|e| e.to_string())?;
            rt.block_on(km_core::imap::rename_folder(&cfg, &folder.name, &target))
                .map_err(|e| e.to_string())?;
        }
        db::rename_folder_local(&conn, folder_id, &target, &shown).map_err(|e| e.to_string())?;
        Ok(shown)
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

/// 现在是不是本程序在接管 mailto:（设置面板打开时用来决定勾不勾）
#[tauri::command]
fn default_mail_state() -> serde_json::Value {
    let registered = match std::env::current_exe() {
        Ok(exe) => km_core::mailto::enabled(&exe.to_string_lossy()),
        Err(_) => false,
    };
    let current = km_core::mailto::user_choice().unwrap_or_default();
    let ours = current.eq_ignore_ascii_case(km_core::mailto::PROG_ID);
    serde_json::json!({ "registered": registered, "current": current, "ours": ours })
}

/// 设为 / 取消默认邮箱客户端：写 mailto: 协议与 Capabilities（HKCU，不用管理员）
#[tauri::command]
fn set_default_mail(on: bool) -> Result<serde_json::Value, String> {
    let exe = std::env::current_exe().map_err(|e| e.to_string())?;
    let r = km_core::mailto::apply(&exe.to_string_lossy(), on).map_err(|e| format!("{e}"))?;
    Ok(serde_json::json!({ "needs_confirm": r.needs_confirm, "current": r.current }))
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

/// 标签管理：所有标签及用量（带 accountId 就只统计这个账户的）
#[tauri::command]
fn labels_list(
    state: tauri::State<'_, App>,
    account_id: Option<i64>,
) -> Result<Vec<LabelCount>, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    db::labels_summary_of(&conn, account_id).map_err(|e| e.to_string())
}

/// 标签改名（to 为空＝删除这个标签）。改完顺手把服务器上的也改/摘掉。
#[tauri::command]
fn label_rename(
    state: tauri::State<'_, App>,
    from: String,
    to: Option<String>,
) -> Result<usize, String> {
    let new = to.unwrap_or_default();
    let (changed, targets, add, remove) = {
        let conn = state.conn.lock().map_err(|e| e.to_string())?;
        let ids = db::ids_with_label(&conn, &from).map_err(|e| e.to_string())?;
        let n = db::rename_label(&conn, &from, &new).map_err(|e| e.to_string())?;
        let targets = db::label_targets(&conn, &ids).map_err(|e| e.to_string())?;
        let add = if new.trim().is_empty() { Vec::new() } else { vec![new.trim().to_string()] };
        (n, targets, add, vec![from.trim().to_string()])
    };
    spawn_push_labels(targets, add, remove);
    Ok(changed)
}

#[tauri::command]
fn label_delete(state: tauri::State<'_, App>, name: String) -> Result<usize, String> {
    let (changed, targets) = {
        let conn = state.conn.lock().map_err(|e| e.to_string())?;
        let ids = db::ids_with_label(&conn, &name).map_err(|e| e.to_string())?;
        let n = db::delete_label(&conn, &name).map_err(|e| e.to_string())?;
        let targets = db::label_targets(&conn, &ids).map_err(|e| e.to_string())?;
        (n, targets)
    };
    spawn_push_labels(targets, Vec::new(), vec![name.trim().to_string()]);
    Ok(changed)
}

/// 把这个账号在本地用过的标签整体推到服务器（侧栏「标签」右键里点）
#[tauri::command]
fn labels_sync(state: tauri::State<'_, App>, account_id: i64) -> Result<usize, String> {
    let (targets, plan) = {
        let conn = state.conn.lock().map_err(|e| e.to_string())?;
        let ids = db::ids_with_any_label(&conn, account_id).map_err(|e| e.to_string())?;
        let mut plan: Vec<(i64, String, u32, String)> = Vec::new();
        for id in &ids {
            let labels = db::message_labels(&conn, *id).map_err(|e| e.to_string())?;
            if let Some((acc, mailbox, uid)) = db::label_targets(&conn, &[*id])
                .map_err(|e| e.to_string())?
                .into_iter()
                .next()
            {
                plan.push((acc, mailbox, uid, labels));
            }
        }
        (ids.len(), plan)
    };
    if targets == 0 {
        return Ok(0);
    }
    tauri::async_runtime::spawn(async move {
        let _ = tauri::async_runtime::spawn_blocking(move || {
            let Ok(conn) = km_core::open_db() else { return };
            // 同一封的标签集合一样就合成一次 STORE，少开几个连接
            let mut by_set: std::collections::HashMap<(i64, String, String), Vec<u32>> =
                std::collections::HashMap::new();
            for (acc, mailbox, uid, labels) in plan {
                by_set.entry((acc, mailbox, labels)).or_default().push(uid);
            }
            for ((acc_id, mailbox, labels), uids) in by_set {
                let Ok(Some(account)) = db::account_by_id(&conn, acc_id) else { continue };
                let cfg = km_core::imap::ImapConfig::from_account(&account);
                let Ok(rt) = tokio::runtime::Builder::new_current_thread().enable_all().build()
                else { continue };
                let add: Vec<String> = labels
                    .split(',')
                    .map(|x| x.trim().to_string())
                    .filter(|x| !x.is_empty())
                    .collect();
                let _ = rt.block_on(km_core::imap::push_labels(&cfg, &mailbox, &uids, &add, &[]));
            }
        })
        .await;
    });
    Ok(targets)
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
fn view_extra(
    state: tauri::State<'_, App>,
    kind: String,
    limit: Option<i64>,
    offset: Option<i64>,
) -> Result<Vec<MessageRow>, String> {
    let conn = state.conn.lock().map_err(|e| e.to_string())?;
    if kind == "recent" {
        return db::recent_viewed(&conn, limit.unwrap_or(60)).map_err(|e| e.to_string());
    }
    db::view_extra(&conn, &kind, limit.unwrap_or(500), offset.unwrap_or(0))
        .map_err(|e| e.to_string())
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
        let dir = std::env::temp_dir().join("KikiMail-print");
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
    let tmp = std::env::temp_dir().join("KikiMail-backup");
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
            .filter(|e| !e.is_dir && e.name.starts_with("KikiMail-") && e.name.ends_with(".zip"))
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

/// 右侧阅读栏开合时把窗口宽度一起调：
/// 展开＝窗口往右长（中栏宽度不动），收起＝缩回去；
/// 屏幕装不下就把右栏压到放得下为止，最大化时窗口已经是满屏，右栏只能吃剩下的地方。
/// 前端传的是 CSS 像素，`dpr` 是页面上的 devicePixelRatio —— 这台机器的窗口
/// 实际是按物理像素摆的（150% 缩放时 CSS 826 = 物理 1239），所以这里按物理像素算。
/// 窗口所在显示器的工作区，物理像素：(x, y, 宽, 高)。
/// 不能拿页面报的 screen.avail* 当物理值用：WebView2 报的是 CSS 逻辑像素，
/// 这台机器 150% 缩放下报 2560×1392，真实物理是 3840×2088 —— 用它居中，
/// 窗口会明显偏到左上（左边 584、右边 1863），用户看着就是「不是屏幕中央」。
/// 顺便按窗口「所在那块屏」算，多屏时也不会把窗口居中到主屏去。
#[cfg(windows)]
fn monitor_work_area(win: &tauri::WebviewWindow) -> Option<(f64, f64, f64, f64)> {
    #[link(name = "user32")]
    extern "system" {
        fn MonitorFromWindow(hwnd: isize, flags: u32) -> isize;
        fn GetMonitorInfoW(mon: isize, mi: *mut MONITORINFO) -> i32;
    }
    #[repr(C)]
    #[derive(Default)]
    struct RECT {
        left: i32,
        top: i32,
        right: i32,
        bottom: i32,
    }
    #[repr(C)]
    #[derive(Default)]
    struct MONITORINFO {
        cb_size: u32,
        rc_monitor: RECT,
        rc_work: RECT,
        dw_flags: u32,
    }
    const MONITOR_DEFAULTTONEAREST: u32 = 2;
    let h = win.hwnd().ok()?;
    unsafe {
        let mon = MonitorFromWindow(h.0 as isize, MONITOR_DEFAULTTONEAREST);
        if mon == 0 {
            return None;
        }
        let mut mi = MONITORINFO {
            cb_size: std::mem::size_of::<MONITORINFO>() as u32,
            ..Default::default()
        };
        if GetMonitorInfoW(mon, &mut mi) == 0 {
            return None;
        }
        Some((
            mi.rc_work.left as f64,
            mi.rc_work.top as f64,
            (mi.rc_work.right - mi.rc_work.left) as f64,
            (mi.rc_work.bottom - mi.rc_work.top) as f64,
        ))
    }
}

#[cfg(not(windows))]
fn monitor_work_area(_win: &tauri::WebviewWindow) -> Option<(f64, f64, f64, f64)> {
    None
}

/// 返回「实际给了右栏多少 CSS 宽」，前端拿它设 --rw。
#[tauri::command]
fn layout_panes(
    window: tauri::WebviewWindow,
    open: bool,
    sw: f64,
    lw: f64,
    rw: f64,
    dpr: f64,
    ch: f64,
    scr_w: f64,
    scr_h: f64,
) -> Result<f64, String> {
    let dpr = if dpr > 0.5 && dpr < 4.0 { dpr } else { 1.0 };
    let cur = window.inner_size().map_err(|e| e.to_string())?;
    let cur_w = cur.width as f64;
    let _ = cur.height;
    // 最大化/全屏时没有「往右长」的余地，右栏就吃窗口里剩下的宽度
    if window.is_maximized().unwrap_or(false) || window.is_fullscreen().unwrap_or(false) {
        return Ok(if open { (cur_w / dpr - sw - lw).max(0.0) } else { 0.0 });
    }
    let mut want_rw = if open { rw.max(200.0) } else { 0.0 };
    let mut target = ((sw + lw + want_rw) * dpr).round();
    // 高度：沿用页面当前的 CSS 高（用户自己拉过就保持），换算成物理值。
    // 不换算就会被 150% 缩放放大 1.5 倍长到屏幕外（实测 1360 逻辑摆成 2040 物理）
    let mut height = if ch >= 400.0 && ch <= 2400.0 {
        (ch * dpr).round()
    } else {
        (900.0 * dpr).round()
    };
    // 屏幕边界：优先用窗口所在显示器的工作区（Win32 拿的物理像素，最准）；
    // 拿不到才退回页面报的 screen.avail*（逻辑像素，只当兜底）
    let area = monitor_work_area(&window);
    let (area_x, area_y, area_w, area_h) = match area {
        Some((x, y, w, h)) if w > 200.0 && h > 200.0 => (x, y, w, h),
        _ => {
            let w = if scr_w > 0.0 { scr_w } else { target + 40.0 };
            let h = if scr_h > 0.0 { scr_h } else { height + 80.0 };
            (0.0, 0.0, w, h)
        }
    };
    let mut max_w = area_w - 40.0;
    let mut max_h = area_h - 80.0;
    if max_w > 400.0 && target > max_w {
        target = max_w;
        want_rw = (target / dpr - sw - lw).max(0.0);
    }
    if max_h > 400.0 && height > max_h {
        height = max_h;
    }
    if target < 400.0 {
        target = 400.0;
    }
    // 直接摆到目标尺寸（左上角不动＝往右长）；同尺寸重复设置是无害的
    window
        .set_size(tauri::PhysicalSize::new(
            target.max(1.0) as u32,
            height.max(1.0) as u32,
        ))
        .map_err(|e| e.to_string())?;
    // 摆完尺寸后把整个窗口重新居中：不再用「左上角不动、往右长」的做法 ——
    // 那样展开右栏时窗口一路向右长，屏幕上看就像整块飘走，靠右边还会长出屏幕。
    // 居中基准用上面拿到的「窗口所在显示器工作区」（物理像素），不是页面逻辑像素。
    let nx = area_x + ((area_w - target) / 2.0).max(0.0);
    let ny = area_y + ((area_h - height) / 2.0).max(0.0);
    if let Ok(pos) = window.outer_position() {
        if (nx - pos.x as f64).abs() > 0.5 || (ny - pos.y as f64).abs() > 0.5 {
            window
                .set_position(tauri::PhysicalPosition::new(nx.round() as i32, ny.round() as i32))
                .map_err(|e| e.to_string())?;
        }
    }
    Ok(want_rw)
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
        // 口径必须跟侧栏账号行的未读角标、「所有未读」视图完全一致：
        // 除已删除 / 已发送 / 草稿 / 垃圾邮件之外的未读都算。
        // 垃圾邮件不算（用户口径：垃圾邮件夹里的未读不算「等你去看的信」，
        // 普通版也按这个来），归档、自建夹照样算。
        "SELECT COUNT(1) FROM messages m JOIN folders f ON f.id = m.folder_id
          WHERE m.seen = 0 AND f.role NOT IN ('trash','junk','sent','drafts')",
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
    // 总数＝除「已删除」之外所有文件夹（含已发送、草稿、垃圾、星标之类）；
    // 未读＝除已删除 / 已发送 / 草稿之外的未读，跟托盘角标、侧栏账号角标、
    // 「所有未读」视图用的是同一个条件，四处永远同一个数字。
    let total: i64 = conn
        .query_row(
            "SELECT COUNT(*) FROM messages m JOIN folders f ON f.id = m.folder_id
             WHERE f.role <> 'trash'",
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
            format!("({n}) 奇奇邮 KikiMail")
        } else {
            "奇奇邮 KikiMail".to_string()
        };
        let _ = w.set_title(&title);
    }
    if let Some(tray) = app.tray_by_id("main") {
        let tip = if n > 0 { format!("KikiMail · {n} 封未读") } else { "KikiMail · 没有未读".to_string() };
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

// ------------------------------------------------ 默认邮箱客户端（mailto:）
/// 启动时 / 第二个实例递过来的 mailto 链接。前端页面 ready 后自己来取，
/// 免得链接比页面先到就丢了。
static PENDING_MAILTO: std::sync::Mutex<Option<String>> = std::sync::Mutex::new(None);

fn mailto_from_args_in(args: &[String]) -> Option<String> {
    let mut it = args.iter();
    while let Some(a) = it.next() {
        if a.eq_ignore_ascii_case("--mailto") {
            let next = it.next().cloned().unwrap_or_default();
            return Some(if next.trim().is_empty() {
                "mailto:".to_string()
            } else {
                next
            });
        }
        if a.to_lowercase().starts_with("mailto:") {
            return Some(a.clone());
        }
    }
    None
}

fn mailto_from_args() -> Option<String> {
    let args: Vec<String> = std::env::args().collect();
    mailto_from_args_in(&args)
}

fn stash_mailto(uri: String) {
    if let Ok(mut slot) = PENDING_MAILTO.lock() {
        *slot = Some(uri);
    }
}

/// 前端 ready 后取一次还没消费的 mailto 链接
#[tauri::command]
fn take_pending_mailto() -> Option<String> {
    PENDING_MAILTO.lock().ok().and_then(|mut slot| slot.take())
}

/// 把 mailto 链接拆成写信窗口的字段（收件人 / 抄送 / 主题 / 正文）
#[tauri::command]
fn parse_mailto(uri: String) -> serde_json::Value {
    let d = km_core::mailto::parse(&uri);
    serde_json::json!({ "to": d.to, "cc": d.cc, "subject": d.subject, "body": d.body })
}


// ------------------------------------------------ 桌面右下角的新邮件小窗
/// 每弹一次提示就 +1；自动收起前比对一下，期间来了新提示就别收
static NOTE_SEQ: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);

/// 最后一条提示的内容（JSON）。小窗页面还没加载完就先存这里，页面一 ready 自己来取。
static LAST_NOTE: std::sync::Mutex<Option<String>> = std::sync::Mutex::new(None);

/// 桌面右下角那个提示窗：无边框、透明底、置顶、不进任务栏、不抢焦点。
/// 页面是 app/toast.html，只调 toast_open / toast_hide 两个命令。
fn toast_window(app: &tauri::AppHandle) -> Option<tauri::WebviewWindow> {
    if let Some(w) = app.get_webview_window("km-toast") {
        return Some(w);
    }
    tauri::WebviewWindowBuilder::new(app, "km-toast", tauri::WebviewUrl::App("toast.html".into()))
        .title("KikiMail")
        .inner_size(392.0, 198.0)
        .decorations(false)
        .transparent(true)
        .shadow(false)
        .always_on_top(true)
        .skip_taskbar(true)
        .resizable(false)
        .focused(false)
        .visible(false)
        .build()
        .ok()
}

/// 摆到「当前屏幕工作区」的右下角（工作区不含任务栏，所以不会压在任务栏底下）
fn place_bottom_right(win: &tauri::WebviewWindow) -> bool {
    let mon = win
        .current_monitor()
        .ok()
        .flatten()
        .or_else(|| win.primary_monitor().ok().flatten());
    let mon = match mon {
        Some(m) => m,
        None => return false,
    };
    // 窗口还没 show 过时 outer_size 可能取不到，退回 inner_size，别因此摆不上位置
    let size = match win.outer_size().or_else(|_| win.inner_size()) {
        Ok(s) => s,
        Err(_) => return false,
    };
    let sf = mon.scale_factor();
    let wa = mon.work_area();
    let margin = (18.0 * sf) as i32;
    let x = wa.position.x + wa.size.width as i32 - size.width as i32 - margin;
    let y = wa.position.y + wa.size.height as i32 - size.height as i32 - margin;
    win.set_position(tauri::PhysicalPosition::new(x, y)).is_ok()
}

/// 弹一次桌面小窗；成功了返回 true（调用方就不用再走应用内卡片了）
fn pop_desktop_note(app: &tauri::AppHandle, note: &NewMailNote) -> bool {
    let win = match toast_window(app) {
        Some(w) => w,
        None => return false,
    };
    // 高度跟着内容走：带了验证码就多留一行，否则压回紧凑尺寸
    let has_code = note.items.iter().any(|i| !i.code.trim().is_empty());
    let height = if has_code { 250.0 } else { 206.0 };
    let _ = win.set_size(tauri::LogicalSize::new(396.0, height));
    if !place_bottom_right(&win) {
        return false;
    }
    let json = match serde_json::to_string(note) {
        Ok(s) => s,
        Err(_) => return false,
    };
    // 页面可能还没加载完：先存一份，toast.html 一 ready 就调 toast_note 自己取
    if let Ok(mut slot) = LAST_NOTE.lock() {
        *slot = Some(json.clone());
    }
    let _ = win.eval(format!("window.kmRender && window.kmRender({json})"));
    let _ = win.show();
    let _ = win.set_always_on_top(true);
    // 11 秒没人理就自己收起来；这期间又来了新邮件（seq 变了）就留给新的那条。
    // 鼠标还停在小窗上（人在看）就一秒钟看一次、一直等下去，最多再留 10 分钟，
    // 免得「正看到一半自己没了」。
    let seq = NOTE_SEQ.fetch_add(1, std::sync::atomic::Ordering::SeqCst) + 1;
    let w = win.clone();
    std::thread::spawn(move || {
        let start = std::time::Instant::now();
        loop {
            std::thread::sleep(std::time::Duration::from_millis(600));
            if NOTE_SEQ.load(std::sync::atomic::Ordering::SeqCst) != seq {
                return;   // 已经有新的一条顶上来，交给它管
            }
            let secs = start.elapsed().as_secs();
            if secs < 11 {
                continue;
            }
            if secs > 11 + 600 {
                let _ = w.hide();
                return;
            }
            if cursor_over_window(&w) {
                continue;   // 鼠标还在小窗上，继续留着
            }
            let _ = w.hide();
            return;
        }
    });
    true
}

/// 鼠标是不是正停在这个窗口上（四周各放宽 6 像素，贴边也算按在上面）
#[cfg(windows)]
fn cursor_over_window(win: &tauri::WebviewWindow) -> bool {
    #[link(name = "user32")]
    extern "system" {
        fn GetCursorPos(p: *mut POINT) -> i32;
        fn GetWindowRect(hwnd: isize, r: *mut RECT) -> i32;
    }
    #[repr(C)]
    #[derive(Default)]
    struct POINT {
        x: i32,
        y: i32,
    }
    #[repr(C)]
    #[derive(Default)]
    struct RECT {
        left: i32,
        top: i32,
        right: i32,
        bottom: i32,
    }
    let Ok(h) = win.hwnd() else { return false };
    unsafe {
        let mut p = POINT::default();
        if GetCursorPos(&mut p) == 0 {
            return false;
        }
        let mut r = RECT::default();
        if GetWindowRect(h.0 as isize, &mut r) == 0 {
            return false;
        }
        p.x >= r.left - 6 && p.x <= r.right + 6 && p.y >= r.top - 6 && p.y <= r.bottom + 6
    }
}

#[cfg(not(windows))]
fn cursor_over_window(_win: &tauri::WebviewWindow) -> bool {
    false
}

/// 点小窗里的某一封 / 点「去看看」：收起小窗，把主窗口叫到前面再让前端切过去
#[tauri::command]
fn toast_open(app: tauri::AppHandle, id: Option<i64>) {
    NOTE_SEQ.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
    if let Some(w) = app.get_webview_window("km-toast") {
        let _ = w.hide();
    }
    focus_main(&app);
    match id {
        Some(i) => {
            let _ = app.emit("km-open-mail", i);
        }
        None => {
            let _ = app.emit("km-open-inbox", ());
        }
    }
}

#[tauri::command]
fn toast_hide(app: tauri::AppHandle) {
    // 序号往前走一格：正在等鼠标离开的那个计时线程一看序号变了就自己退出，
    // 不会过一会儿又把窗口藏一次
    NOTE_SEQ.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
    if let Some(w) = app.get_webview_window("km-toast") {
        let _ = w.hide();
    }
}

/// 小窗页面加载完自己来取最后一条提示（窗口是提前建好藏着的，页面 ready 可能晚于第一次弹）
#[tauri::command]
fn toast_note() -> Option<String> {
    LAST_NOTE.lock().ok().and_then(|s| s.clone())
}

/// 待办到点：同样用程序自己的右下角小窗（Windows 系统通知会挂成宿主进程名「Windows PowerShell」）
#[tauri::command]
fn toast_todo(app: tauri::AppHandle, state: tauri::State<'_, App>, items: Vec<NoteItem>) {
    if items.is_empty() {
        return;
    }
    let (theme, variant, sound, sound_name) = {
        let Ok(conn) = state.conn.lock() else { return };
        let get = |k: &str| db::get_setting(&conn, k).ok().flatten();
        let dnd = get("dnd").as_deref() == Some("1");
        // 待办提示音可以单独选：自己选了就用自己的那一声（也不再受新邮件提示音开关管），
        // 留空＝跟新邮件提示音，那就连「新邮件提示音」的总开关一起跟
        let own = get("todo_sound_name").unwrap_or_default().trim().to_string();
        let inherit = own.is_empty();
        (
            get("theme").unwrap_or_else(|| "system".to_string()),
            get("theme_variant").unwrap_or_else(|| "classic".to_string()),
            !dnd && (!inherit || get("notify_sound").as_deref() != Some("0")),
            if inherit {
                get("notify_sound_name").unwrap_or_default()
            } else {
                own
            },
        )
    };
    let note = NewMailNote {
        title: format!("待办到点 · {} 项", items.len()),
        count: items.len(),
        show: true,
        sound,
        items,
        theme,
        variant,
        kind: "todo".to_string(),
    };
    let _ = pop_desktop_note(&app, &note);
    if note.sound {
        play_notify_sound(&sound_name);
    }
}

/// 小窗里点「去看看」（待办版）：收起小窗，主窗口切到侧栏的「待办」
#[tauri::command]
fn toast_open_todo(app: tauri::AppHandle) {
    NOTE_SEQ.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
    if let Some(w) = app.get_webview_window("km-toast") {
        let _ = w.hide();
    }
    focus_main(&app);
    let _ = app.emit("km-open-todo", ());
}

/// 小窗里点某封行尾的「已读」：标这一封，并把主界面的列表/角标刷新一遍
#[tauri::command]
fn toast_seen(app: tauri::AppHandle, state: tauri::State<'_, App>, ids: Vec<i64>) -> Result<usize, String> {
    let changed = {
        let conn = state.conn.lock().map_err(|e| e.to_string())?;
        db::set_seen_many(&conn, &ids, true).map_err(|e| e.to_string())?
    };
    // 小窗里点过的那几封也要在服务器上标已读，否则下次同步又变回未读、又弹一次
    push_seen_bg(app.clone(), ids.clone(), true);
    let _ = app.emit("km-mails-changed", ());
    show_unread(&app);
    Ok(changed)
}

/// 小窗里点「稍后处理」：先收起来，到点把同一批邮件原样再弹一次
#[tauri::command]
fn toast_snooze(app: tauri::AppHandle, minutes: i64) {
    NOTE_SEQ.fetch_add(1, std::sync::atomic::Ordering::SeqCst);   // 让等在鼠标离开的那个线程收工
    if let Some(w) = app.get_webview_window("km-toast") {
        let _ = w.hide();
    }
    let saved = LAST_NOTE.lock().ok().and_then(|s| s.clone());
    let Some(json) = saved else { return };
    let handle = app.clone();
    let wait = minutes.clamp(1, 24 * 60) as u64 * 60;
    std::thread::spawn(move || {
        std::thread::sleep(std::time::Duration::from_secs(wait));
        if let Ok(note) = serde_json::from_str::<NewMailNote>(&json) {
            let _ = pop_desktop_note(&handle, &note);
        }
    });
}

// ---------------- 桌面右下角的验证码卡 ----------------
static CODE_SEQ: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
static LAST_CODE: std::sync::Mutex<Option<String>> = std::sync::Mutex::new(None);

/// 验证码专用小窗：独立窗口，摆到系统右下角。
/// 以前这张卡画在主窗口里，主窗口一被挡住或缩到角落就看不见了。
fn codepop_window(app: &tauri::AppHandle) -> Option<tauri::WebviewWindow> {
    if let Some(w) = app.get_webview_window("km-codepop") {
        return Some(w);
    }
    tauri::WebviewWindowBuilder::new(app, "km-codepop", tauri::WebviewUrl::App("codepop.html".into()))
        .title("KikiMail")
        .inner_size(330.0, 156.0)
        .decorations(false)
        .transparent(true)
        .shadow(false)
        .always_on_top(true)
        .skip_taskbar(true)
        .resizable(false)
        .focused(false)
        .visible(false)
        .build()
        .ok()
}

/// 弹一张验证码卡到系统右下角；返回 false 表示桌面小窗弹不出来（调用方退回主窗口里那张）
/// 注意：这里必须是 async —— 同步命令跑在主线程上，主线程里建窗会把自己锁死（第一次弹卡就卡住）。
#[tauri::command]
async fn code_pop(
    app: tauri::AppHandle,
    state: tauri::State<'_, App>,
    code: String,
    from: Option<String>,
    subject: Option<String>,
    id: Option<i64>,
) -> Result<bool, String> {
    let code = code.trim().to_string();
    if code.is_empty() {
        return Ok(false);
    }
    let win = match codepop_window(&app) {
        Some(w) => w,
        None => return Ok(false),
    };
    let (theme, variant) = {
        let Ok(conn) = state.conn.lock() else { return Ok(false) };
        let get = |k: &str| db::get_setting(&conn, k).ok().flatten();
        (
            get("theme").unwrap_or_else(|| "system".to_string()),
            get("theme_variant").unwrap_or_else(|| "classic".to_string()),
        )
    };
    let payload = serde_json::json!({
        "code": code,
        "from": from.unwrap_or_default(),
        "subject": subject.unwrap_or_default(),
        "id": id.unwrap_or(0),
        "theme": theme,
        "variant": variant,
    });
    if !place_bottom_right(&win) {
        return Ok(false);
    }
    let json = payload.to_string();
    if let Ok(mut slot) = LAST_CODE.lock() {
        *slot = Some(json.clone());
    }
    let _ = win.eval(format!("window.kmCode && window.kmCode({json})"));
    let _ = win.show();
    // 这个窗是照 CSS 像素设计的（页面里 330×156），高 DPI 屏上必须换算成物理像素再设一次，
    // 否则 WebView 按 DIP 排版、窗口却只有 CSS 那么多物理像素，卡片右下角会被裁掉。
    let sf = win.scale_factor().unwrap_or(1.0);
    let _ = win.set_size(tauri::PhysicalSize::new(
        (330.0 * sf) as u32,
        (156.0 * sf) as u32,
    ));
    let _ = place_bottom_right(&win);
    let _ = win.set_always_on_top(true);
    // 12 秒没人理就收起来；鼠标压在上面就一直留着（最多再留 10 分钟）
    let seq = CODE_SEQ.fetch_add(1, std::sync::atomic::Ordering::SeqCst) + 1;
    let w = win.clone();
    std::thread::spawn(move || {
        let start = std::time::Instant::now();
        loop {
            std::thread::sleep(std::time::Duration::from_millis(600));
            if CODE_SEQ.load(std::sync::atomic::Ordering::SeqCst) != seq {
                return;
            }
            let secs = start.elapsed().as_secs();
            if secs < 12 {
                continue;
            }
            if secs > 12 + 600 {
                let _ = w.hide();
                return;
            }
            if cursor_over_window(&w) {
                continue;
            }
            let _ = w.hide();
            return;
        }
    });
    Ok(true)
}

/// 小窗页面加载完自己来取最后一张验证码（窗口提前建好藏着的，页面 ready 可能晚于第一次弹）
#[tauri::command]
fn code_pop_note() -> Option<String> {
    LAST_CODE.lock().ok().and_then(|s| s.clone())
}

#[tauri::command]
fn code_pop_hide(app: tauri::AppHandle) {
    CODE_SEQ.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
    if let Some(w) = app.get_webview_window("km-codepop") {
        let _ = w.hide();
    }
}

/// 小窗里点「看这封邮件」：收起小窗，把主窗口叫到前面并打开这封
#[tauri::command]
fn code_pop_open(app: tauri::AppHandle, id: i64) {
    CODE_SEQ.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
    if let Some(w) = app.get_webview_window("km-codepop") {
        let _ = w.hide();
    }
    focus_main(&app);
    let _ = app.emit("km-open-mail", id);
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

/// 把 exe 里的应用图标同时设成窗口的「大图标」和「小图标」。
/// tauri 的 set_icon 只落到 ICON_SMALL，任务栏按钮要的是 ICON_BIG（48/64px），
/// 缺了这张就会退回 exe 图标缓存 —— 换图标后任务栏还是旧的，原因就在这。
#[cfg(windows)]
fn set_big_icons(win: &tauri::WebviewWindow) {
    #[link(name = "user32")]
    extern "system" {
        fn LoadImageW(hinst: isize, name: *const u16, typ: u32, cx: i32, cy: i32, fu: u32) -> isize;
        fn SendMessageW(hwnd: isize, msg: u32, wp: isize, lp: isize) -> isize;
        fn GetModuleHandleW(name: *const u16) -> isize;
    }
    const IMAGE_ICON: u32 = 1;
    const LR_SHARED: u32 = 0x8000;
    const WM_SETICON: u32 = 0x0080;
    const ICON_SMALL: isize = 0;
    const ICON_BIG: isize = 1;
    if let Ok(h) = win.hwnd() {
        unsafe {
            let inst = GetModuleHandleW(std::ptr::null());
            // 图标组在 exe 里的资源 ID 是 32512（IDI_APPLICATION 那个槽位），
            // 少数工具链会写成 1，两个都试一遍，命中就用
            for (slot, size) in [(ICON_BIG, 64i32), (ICON_SMALL, 16i32)] {
                let mut hicon = 0isize;
                for id in [32512usize, 1] {
                    hicon = LoadImageW(inst, id as *const u16, IMAGE_ICON, size, size, LR_SHARED);
                    if hicon != 0 {
                        break;
                    }
                }
                if hicon != 0 {
                    SendMessageW(h.0 as isize, WM_SETICON, slot, hicon);
                }
            }
        }
    }
}

#[cfg(not(windows))]
fn set_big_icons(_win: &tauri::WebviewWindow) {}

/// 给进程定一个自己的 AppUserModelID。/// 不设的话 Windows 会把跟这个 exe 相关的通知、任务栏归组挂到启动它的宿主进程名下
/// （从命令行/脚本起就是「Windows PowerShell」），名字和图标都不归程序管。
#[cfg(windows)]
fn set_app_id() {
    #[link(name = "shell32")]
    extern "system" {
        fn SetCurrentProcessExplicitAppUserModelID(app_id: *const u16) -> i32;
    }
    let id: Vec<u16> = "KikiMail.RS.App\0".encode_utf16().collect();
    unsafe {
        SetCurrentProcessExplicitAppUserModelID(id.as_ptr());
    }
}

#[cfg(not(windows))]
fn set_app_id() {}

// ------------------------------------------------ 提示音 / 勿扰（托盘与设置页共用）
/// 读一个「开关型」设置：没什么值时用 default_on（跟界面上的默认勾选一致）
fn tray_flag(app: &tauri::AppHandle, key: &str, default_on: bool) -> bool {
    let state = app.state::<App>();
    let guard = state.conn.lock();
    let got = match guard {
        Ok(conn) => db::get_setting(&conn, key).ok().flatten(),
        Err(_) => None,
    };
    match got {
        Some(v) => v == "1",
        None => default_on,
    }
}

fn toggle_tray_flag(app: &tauri::AppHandle, key: &str, default_on: bool) {
    let now = tray_flag(app, key, default_on);
    let state = app.state::<App>();
    let guard = state.conn.lock();
    if let Ok(conn) = guard {
        let _ = db::set_setting(&conn, key, if now { "0" } else { "1" });
    }
}

/// 托盘菜单按当前设置重建一次：勾选状态跟着变
fn rebuild_tray_menu(app: &tauri::AppHandle) {
    use tauri::menu::{CheckMenuItem, Menu, MenuItem};
    let built = (|| -> tauri::Result<()> {
        let show = MenuItem::with_id(app, "show", "显示主窗口", true, None::<&str>)?;
        let sync_item = MenuItem::with_id(app, "sync", "收取收件箱", true, None::<&str>)?;
        let sound = CheckMenuItem::with_id(
            app, "sound", "新邮件提示音", true, tray_flag(app, "notify_sound", true), None::<&str>,
        )?;
        let dnd = CheckMenuItem::with_id(
            app, "dnd", "勿扰模式", true, tray_flag(app, "dnd", false), None::<&str>,
        )?;
        let quit = MenuItem::with_id(app, "quit", "退出", true, None::<&str>)?;
        let menu = Menu::with_items(app, &[&show, &sync_item, &sound, &dnd, &quit])?;
        if let Some(tray) = app.tray_by_id("main") {
            let _ = tray.set_menu(Some(menu));
        }
        Ok(())
    })();
    let _ = built;
}

/// 提示音清单：key → C:\Windows\Media 里的文件名。
/// 界面上的下拉菜单就是这几项，名字在 app.js 里也照这个顺序列一遍。
const SOUND_FILES: &[(&str, &str)] = &[
    ("email", "Windows Notify Email.wav"),
    ("notify", "Windows Notify.wav"),
    ("messaging", "Windows Notify Messaging.wav"),
    ("calendar", "Windows Notify Calendar.wav"),
    ("generic", "Windows Notify System Generic.wav"),
    ("ding", "Windows Ding.wav"),
    ("chord", "chord.wav"),
    ("chime", "chimes.wav"),
];

fn sound_file_of(key: &str) -> &'static str {
    SOUND_FILES
        .iter()
        .find(|(k, _)| *k == key.trim())
        .map(|(_, f)| *f)
        .unwrap_or("Windows Notify Email.wav")
}

/// 新邮件提示音：从设置的 notify_sound_name 里取那一声，直接放 Windows Media 里的 wav
/// （SND_ASYNC 不阻塞收取）。放音放在 Rust 这边，不依赖网页能不能出声。
fn play_notify_sound(key: &str) {
    #[cfg(windows)]
    {
        use std::os::windows::ffi::OsStrExt;
        #[link(name = "winmm")]
        extern "system" {
            fn PlaySoundW(name: *const u16, module: isize, flags: u32) -> i32;
        }
        const SND_FILENAME: u32 = 0x0002_0000;
        const SND_ALIAS: u32 = 0x0001_0000;
        const SND_ASYNC: u32 = 0x0000_0001;
        const SND_NODEFAULT: u32 = 0x0000_0002;

        let root = std::env::var("SystemRoot").unwrap_or_else(|_| "C:\\Windows".to_string());
        let media = std::path::Path::new(&root).join("Media");
        // 先按用户选的那一声放；文件不在（精简过系统的机器）再顺着退到别的
        let mut played = false;
        let first = sound_file_of(key);
        for name in [first, "Windows Notify Email.wav", "Windows Notify.wav", "notify.wav", "Windows Ding.wav"] {
            let path = media.join(name);
            if !path.exists() {
                continue;
            }
            let wide: Vec<u16> = path.as_os_str().encode_wide().chain(std::iter::once(0)).collect();
            unsafe {
                PlaySoundW(wide.as_ptr(), 0, SND_FILENAME | SND_ASYNC | SND_NODEFAULT);
            }
            played = true;
            break;
        }
        if !played {
            let alias: Vec<u16> = "SystemNotification\0".encode_utf16().collect();
            unsafe {
                PlaySoundW(alias.as_ptr(), 0, SND_ALIAS | SND_ASYNC | SND_NODEFAULT);
            }
        }
    }
    #[cfg(not(windows))]
    {
        let _ = key;
    }
}

/// 设置里「试听」按钮：按名字放一次，不写任何设置
#[tauri::command]
fn preview_sound(name: String) {
    play_notify_sound(&name);
}

/// 托盘小气泡/卡片用的一组「最近未读」（点托盘时弹的那张）
fn unread_note_of(app: &tauri::AppHandle) -> Option<NewMailNote> {
    let state = app.state::<App>();
    let conn = state.conn.lock().ok()?;
    let n = unread_of(&conn);
    if n <= 0 {
        return None;
    }
    let rows = db::view_messages(&conn, "unread_all", None, 3, 0).unwrap_or_default();
    let items: Vec<NoteItem> = rows.iter().take(3).map(note_item).collect();
    let get = |k: &str| db::get_setting(&conn, k).ok().flatten();
    Some(NewMailNote {
        title: format!("{n} 封未读"),
        count: n as usize,
        sound: false,   // 点托盘是用户主动的动作，不用再响一声
        show: true,
        items,
        theme: get("theme").unwrap_or_else(|| "system".to_string()),
        variant: get("theme_variant").unwrap_or_else(|| "classic".to_string()),
        kind: "mail".to_string(),
    })
}

/// 数据目录（库 / 附件 / 日志 / 备份都在它下面），前端拼备份默认路径要用
#[tauri::command]
fn data_dir() -> String {
    km_core::home_dir().to_string_lossy().to_string()
}

fn main() {
    set_app_id();    // 启动时带过来的 mailto:（本进程第一个实例，或者第二个实例转发进来的）
    if let Some(uri) = mailto_from_args() {
        stash_mailto(uri);
    }
    // 老版本的数据（库、附件、日志）堆在 %APPDATA%\KikiMail 根上；现在统一收进程序目录
    // data\ 下按 db/attachments/logs/backups/todo/cache 分好类，第一次启动自动搬一次
    if let Some(msg) = km_core::migrate_layout() {
        eprintln!("{msg}");
    }
    let conn = km_core::open_db().expect("打不开数据库");
    // 程序目录要是被整体挪过（或者老版本路径没跟上），附件路径按新目录自愈一次
    let healed = km_core::heal_attachment_paths(&conn);
    if healed > 0 {
        eprintln!("自愈 {healed} 条附件路径");
    }
    // 一次性：把老邮件里「摘要是一段 CSS」的行按新解析重算一遍。
    // 打过 snippet_fix_v1 标记就不再扫（库几千封，每次启动都全表 LIKE 没必要）
    if db::get_setting(&conn, "snippet_fix_v5").ok().flatten().is_none() {
        let n = db::repair_bad_snippets(&conn).unwrap_or(0);
        let _ = db::set_setting(&conn, "snippet_fix_v5", "1");
        if n > 0 {
            eprintln!("修好 {n} 条 CSS 摘要");
        }
    }
    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, argv, _cwd| {
            // 已经有一个实例在跑：把窗口叫出来，链接递过去，然后这个进程退出
            focus_main(app);
            if let Some(uri) = mailto_from_args_in(&argv) {
                let _ = app.emit("km-mailto", uri.clone());
                stash_mailto(uri);
            }
        }))
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_notification::init())
        // 附件名能按住拖到资源管理器里存下来（真文件拖出，不是走下载）
        .plugin(tauri_plugin_drag::init())
        .manage(App { conn: Mutex::new(conn), speaking: Mutex::new(None) })
        .setup(|app| {
            // 托盘：左键显示主窗口，右键菜单里能收取、开关提示音/勿扰、退出
            use tauri::menu::{CheckMenuItem, Menu, MenuItem};
            use tauri::tray::TrayIconBuilder;

            let show = MenuItem::with_id(app, "show", "显示主窗口", true, None::<&str>)?;
            let sync_item = MenuItem::with_id(app, "sync", "收取收件箱", true, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "退出", true, None::<&str>)?;
            let sound = CheckMenuItem::with_id(app, "sound", "新邮件提示音", true, tray_flag(app.handle(), "notify_sound", true), None::<&str>)?;
            let dnd = CheckMenuItem::with_id(app, "dnd", "勿扰模式", true, tray_flag(app.handle(), "dnd", false), None::<&str>)?;
            let menu = Menu::with_items(app, &[&show, &sync_item, &sound, &dnd, &quit])?;

            let icon = tauri::image::Image::from_bytes(TRAY_BASE)?;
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
                    "sound" => {
                        toggle_tray_flag(app, "notify_sound", true);
                        rebuild_tray_menu(app);
                        let on = tray_flag(app, "notify_sound", true);
                        let _ = app.emit("km-tray-notify", format!("新邮件提示音已{}", if on { "打开" } else { "关闭" }));
                    }
                    "dnd" => {
                        toggle_tray_flag(app, "dnd", false);
                        rebuild_tray_menu(app);
                        let on = tray_flag(app, "dnd", false);
                        let _ = app.emit("km-tray-notify", format!("勿扰模式已{}", if on { "打开" } else { "关闭" }));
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
                        let app = tray.app_handle();
                        // 先把角标 / 图标刷到最新的未读数
                        show_unread(app);
                        match unread_note_of(app) {
                            // 有未读：图标是带角标那张，顺手把右下角那张未读卡片弹出来，
                            // 不把主窗口拽到前台，免得打断手头的事
                            Some(note) => {
                                if !pop_desktop_note(app, &note) {
                                    focus_main(app);
                                }
                            }
                            // 没有未读：老老实实把主窗口叫出来
                            None => focus_main(app),
                        }
                    }
                })
                .build(app)?;

            show_unread(app.handle());
            #[cfg(windows)]
            if let Some(w) = app.get_webview_window("main") {
                // 显式给窗口设一次图标：任务栏、Alt-Tab 直接跟这张走，
                // 不用等 Explorer 把 exe 上的旧图标缓存刷掉
                if let Ok(img) = tauri::image::Image::from_bytes(WIN_ICON) {
                    let _ = w.set_icon(img);
                }
                set_big_icons(&w);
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
            // 桌面提示小窗先建好、藏着：第一封新邮件来时直接往里渲染，省得临时建窗口慢一拍
            let _ = toast_window(app.handle());
            // 即时收取（IMAP IDLE）：常用账户的收件箱挂长连接，服务器有新信就立刻收，不用等下一轮轮询
            start_idle_push(app.handle().clone());
            // 翻译通道自动测速：设置里开着就按间隔在后台跑，「最快通道」的排序跟着换
            start_bench_loop(app.handle().clone());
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
            app_version,
            data_dir,
            tree,
            set_account_order,
            pinned_accounts,
            set_account_pinned,
            messages,
            search,
            mail,
            sync_folder,
            sync_all,
            sync_quick,
            sync_full,
            toast_open,
            toast_hide,
            toast_note,
            toast_seen,
            toast_snooze,
            toast_todo,
            toast_open_todo,
            code_pop,
            code_pop_note,
            code_pop_hide,
            code_pop_open,
            mark_seen,
            view,
            delete_messages,
            set_flagged,
            send_mail,
            add_account,
            probe_imap,
            probe_proxy,
            preview_sound,
            refresh_folders,
            attachments,
            message_images,
            open_attachment,
            save_attachment,
            save_attachments_to_dir,
            download_dir,
            fetch_mail_files,
            save_draft,
            translate_mail,
    translate_text,
    translate_bench,
    agg_rows,
    agg_counts,
            speak_mail,
            stop_speak,
            speak_running,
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
            default_mail_state,
            set_default_mail,
            open_default_apps,
            take_pending_mailto,
            parse_mailto,
            account_update,
            account_update_full,
            account_detail,
            account_delete,
            folder_create,
            folder_delete,
            folder_rename,
            labels_list,
            label_rename,
            label_delete,
            labels_sync,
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
            open_url,
            layout_panes
        ])
        .run(tauri::generate_context!())
        .expect("Tauri 启动失败");
}




// build-touch 2027010409

// build-touch 2027010409

// build-touch 2027010409

// build-touch 2027010409

// build-touch 2027010409
// build-touch 2027010409
// build-touch 2027010409
// build-touch 2027010409
// build-touch 2027010409
// build-touch 2027010409

// build-touch 2027010409

// build-touch 2027010409

// build-touch 2027010409

// build-touch 2027010409

// build-touch 2027010409

// build-touch 2027010409
// build-touch 2027010409

// build-touch 2027010409

// build-touch 2027010409

// build-touch 2027010409

// build-touch 2027010409

// build-touch 2027010409

// build-touch 2027010409

// build-touch 2027010409

// build-touch 2027010409

// build-touch 2027010409

// build-touch 2027010409

// build-touch 2027010409

// build-touch 2027010409

// build-touch 2027010409

// build-touch 2027010409

// build-touch 2027010409

// build-touch 2027010409

// build-touch 2027010409

// build-touch 2027010409

// build-touch 2027010409
