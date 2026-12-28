//! km —— KikiMail Rust 版的命令行入口。
//!
//! 这一步不做界面，先把核心层跑通、能对着真账号验证：
//!   km init
//!   km account add you@gmail.com            # 密码读环境变量 KM_PASS（不写进命令行、不落盘明文）
//!   km account list
//!   km folders you@gmail.com
//!   km sync you@gmail.com --folder INBOX --limit 50
//!   km list you@gmail.com --folder INBOX -n 20
//!   km read you@gmail.com --id 12

use std::process::ExitCode;

use anyhow::{bail, Context, Result};
use km_core::{db, imap::ImapConfig, model::Account, sync};

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    match run(args) {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("出错：{e:#}");
            ExitCode::FAILURE
        }
    }
}

fn run(args: Vec<String>) -> Result<()> {
    let head = args.first().map(String::as_str).unwrap_or("help");
    match head {
        "init" => cmd_init(),
        "account" => cmd_account(&args[1..]),
        "folders" => cmd_folders(&args[1..]),
        "sync" => cmd_sync(&args[1..]),
        "list" => cmd_list(&args[1..]),
        "read" => cmd_read(&args[1..]),
        "seed-demo" => cmd_seed_demo(),
        "help" | "-h" | "--help" => {
            print_help();
            Ok(())
        }
        other => bail!("不认识这个命令：{other}（用 km help 看用法）"),
    }
}

fn print_help() {
    println!(
        "KikiMail Rust 版（km）— 核心层验证工具\n\n\
         km init\n\
         km account add <邮箱>             密码从环境变量 KM_PASS 读；可选 --imap-host/--imap-port\n\
         km account list\n\
         km folders <邮箱>\n\
         km sync <邮箱> [--folder INBOX] [--limit 50]\n\
         km list <邮箱> [--folder INBOX] [-n 20]\n\
         km read <邮箱> --id <本地邮件 id>"
    );
}

fn cmd_init() -> Result<()> {
    let path = km_core::db_path();
    let conn = km_core::open_db()?;
    println!("库已就绪：{}", path.display());
    let n = db::accounts(&conn)?.len();
    println!("当前账号数：{n}");
    Ok(())
}

fn take_flag(args: &[String], name: &str) -> Option<String> {
    let mut i = 0;
    while i < args.len() {
        if args[i] == name && i + 1 < args.len() {
            return Some(args[i + 1].clone());
        }
        i += 1;
    }
    None
}

fn positionals(args: &[String]) -> Vec<String> {
    let mut out = Vec::new();
    let mut skip_next = false;
    for a in args {
        if skip_next {
            skip_next = false;
            continue;
        }
        if a.starts_with("--") || a == "-n" {
            skip_next = true;
            continue;
        }
        if a.starts_with('-') {
            continue;
        }
        out.push(a.clone());
    }
    out
}

fn cmd_account(args: &[String]) -> Result<()> {
    let sub = args.first().map(String::as_str).unwrap_or("list");
    match sub {
        "add" => {
            let rest = &args[1..];
            let email = positionals(rest)
                .first()
                .cloned()
                .context("要加账号得给邮箱地址：km account add you@gmail.com")?;
            let pass = std::env::var("KM_PASS").unwrap_or_default();
            if pass.is_empty() {
                bail!("密码从环境变量 KM_PASS 读（例如 $env:KM_PASS='应用专用密码'），不要写进命令行");
            }
            let mut na = km_core::model::NewAccount::with_defaults(&email, &pass);
            if let Some(h) = take_flag(rest, "--imap-host") {
                na.imap_host = h;
            }
            if let Some(p) = take_flag(rest, "--imap-port") {
                na.imap_port = p.parse().context("--imap-port 要是数字")?;
            }
            if let Some(h) = take_flag(rest, "--smtp-host") {
                na.smtp_host = h;
            }
            if let Some(n) = take_flag(rest, "--name") {
                na.display_name = n;
            }
            let conn = km_core::open_db()?;
            let id = db::upsert_account(&conn, &na)?;
            println!("账号已保存：{}（id={id}，IMAP {}:{}）", email, na.imap_host, na.imap_port);
            Ok(())
        }
        "list" | _ => {
            let conn = km_core::open_db()?;
            let list = db::accounts(&conn)?;
            if list.is_empty() {
                println!("还没有账号");
            }
            for a in list {
                println!(
                    "#{:<3} {:<28} IMAP {}:{}  同步 {} 天",
                    a.id, a.email, a.imap_host, a.imap_port, a.sync_days
                );
            }
            Ok(())
        }
    }
}

fn account_or_die(conn: &km_core::rusqlite::Connection, email: &str) -> Result<Account> {
    db::account_by_email(conn, email)?.context(format!("库里没有这个账号：{email}"))
}

fn cmd_folders(args: &[String]) -> Result<()> {
    let email = positionals(args).first().cloned().context("用法：km folders <邮箱>")?;
    let conn = km_core::open_db()?;
    let account = account_or_die(&conn, &email)?;
    let cfg = ImapConfig::from_account(&account);
    let rt = tokio::runtime::Runtime::new()?;
    let remote = rt.block_on(km_core::imap::list_folders(&cfg))?;
    for f in &remote {
        db::upsert_folder(&conn, account.id, f)?;
        println!("{:<28} {:<10} → {}", f.name, f.role, f.display);
    }
    println!("共 {} 个文件夹，已同步到本地库", remote.len());
    Ok(())
}

fn cmd_sync(args: &[String]) -> Result<()> {
    let pos = positionals(args);
    let email = pos.first().cloned().context("用法：km sync <邮箱> [--folder INBOX] [--limit 50]")?;
    let folder = take_flag(args, "--folder").unwrap_or_else(|| "INBOX".into());
    let limit: u32 = take_flag(args, "--limit")
        .unwrap_or_else(|| "50".into())
        .parse()
        .context("--limit 要是数字")?;

    let conn = km_core::open_db()?;
    let account = account_or_die(&conn, &email)?;
    let rt = tokio::runtime::Runtime::new()?;
    println!("同步 {} 的 {folder}，最多 {limit} 封……", account.email);
    let report = rt.block_on(sync::sync_folder(&conn, &account, &folder, limit))?;
    println!(
        "文件夹 {} ｜ 服务器共 {} 个文件夹 ｜ 取回 {} 封 ｜ 落库 {} 封 ｜ 墓碑跳过 {} ｜ 解析失败 {}",
        report.folder,
        report.folders_found,
        report.fetched,
        report.inserted,
        report.skipped_tombstone,
        report.failed
    );
    Ok(())
}

fn cmd_list(args: &[String]) -> Result<()> {
    let pos = positionals(args);
    let email = pos.first().cloned().context("用法：km list <邮箱> [--folder INBOX] [-n 20]")?;
    let folder_name = take_flag(args, "--folder").unwrap_or_else(|| "INBOX".into());
    let n: i64 = take_flag(args, "-n").unwrap_or_else(|| "20".into()).parse().context("-n 要是数字")?;

    let conn = km_core::open_db()?;
    let account = account_or_die(&conn, &email)?;
    let folder = db::folders(&conn, account.id)?
        .into_iter()
        .find(|f| f.name == folder_name || f.display == folder_name)
        .context(format!("本地还没有文件夹：{folder_name}（先跑 km sync）"))?;
    let rows = db::recent_messages(&conn, folder.id, n)?;
    println!("{} / {} ｜ 未读 {} / 共 {}", account.email, folder.display, folder.unread, folder.total);
    for r in rows {
        let pin = if r.has_attachment { "📎" } else { "  " };
        let star = if r.flagged { "★" } else { " " };
        let dot = if r.seen { " " } else { "●" };
        let when = chrono::DateTime::from_timestamp(r.date_ts, 0)
            .map(|d| d.with_timezone(&chrono::Local).format("%m-%d %H:%M").to_string())
            .unwrap_or_else(|| "----".into());
        let from = if r.from_name.is_empty() { r.from_addr.clone() } else { r.from_name.clone() };
        println!("{dot}{star}{pin} [{:<4}] {:<18} {:<44} {}", r.id, from, truncate(&r.subject, 44), when);
        if !r.snippet.is_empty() {
            println!("           {}", truncate(&r.snippet, 80));
        }
    }
    Ok(())
}

fn cmd_read(args: &[String]) -> Result<()> {
    let pos = positionals(args);
    let email = pos.first().cloned().context("用法：km read <邮箱> --id <本地邮件 id>")?;
    let id: i64 = take_flag(args, "--id")
        .context("要指定 --id（用 km list 看 id）")?
        .parse()
        .context("--id 要是数字")?;
    let conn = km_core::open_db()?;
    let account = account_or_die(&conn, &email)?;
    let (text, html) = db::message_body(&conn, id)?;
    println!("账号：{}", account.email);
    println!("纯文本 {} 字 / HTML {} 字", text.chars().count(), html.chars().count());
    println!("---- 正文（纯文本）----");
    println!("{}", text);
    if html.is_empty() {
        println!("（这封没有 HTML 正文）");
    }
    Ok(())
}

/// 往本版的库里塞一批演示邮件，专门给界面开发看效果用（不连网、不碰 Python 版的库）
fn cmd_seed_demo() -> Result<()> {
    use km_core::model::{NewAccount, ParsedMail, RemoteFolder};

    let conn = km_core::open_db()?;
    // 演示数据要干净：顺手把设置表清空，免得上次调试留下的「启动自动收信」连不上真实服务器
    let _ = conn.execute("DELETE FROM settings", []);
    let mut na = NewAccount::with_defaults("demo@example.com", "demo-only");
    na.display_name = "demo@example.com".into();
    let acc = db::upsert_account(&conn, &na)?;
    let inbox = db::upsert_folder(
        &conn,
        acc,
        &RemoteFolder {
            name: "INBOX".into(),
            display: "收件箱".into(),
            role: "inbox".into(),
        },
    )?;
    db::upsert_folder(
        &conn,
        acc,
        &RemoteFolder {
            name: "Sent".into(),
            display: "已发送".into(),
            role: "sent".into(),
        },
    )?;
    db::upsert_folder(
        &conn,
        acc,
        &RemoteFolder {
            name: "Trash".into(),
            display: "已删除".into(),
            role: "trash".into(),
        },
    )?;

    // (from_name, from_addr, subject, snippet, 时间, 已读?, 附件名)
    let demo: Vec<(&str, &str, &str, &str, i64, bool, &str)> = vec![
        ("阿里云", "system@aliyun.com", "【续费提醒】您有 1 台云服务器将于 7 天后到期",
         "实例 i-2ze8kq9x 将于 7 天后到期，为避免业务中断请及时续费。", 1798431000, false, ""),
        ("阿里云", "system@aliyun.com", "【账单】2026 年 12 月账单已出，共 128.40 元",
         "本期账单已生成，金额 128.40 元，将于 3 日后自动扣款，可在费用中心查看明细。", 1798340000, true, ""),
        ("阿里云", "system@aliyun.com", "安全提醒：账号在新设备上登录",
         "检测到您的账号在河北联通（新设备）登录，若非本人操作请立即修改口令并排查密钥。", 1798250000, true, ""),
        ("阿里云", "system@aliyun.com", "您的域名还有 15 天到期，请及时续费",
         "域名 demo.cc 将于 15 天后到期，到期后 30 天内仍可赎回，但解析会暂停。", 1798160000, true, ""),
        ("王工", "wang.gong@example.com", "OTN 环网割接窗口确认",
         "老用户，机房的割接窗口批下来了，周三凌晨 0 点到 4 点。", 1798400000, false, "割接窗口说明.txt"),
        ("中国移动", "notice@10086.cn", "【北京移动】您的 2026 年 11 月话费账单已送达",
         "客户姓名 张*，手机号码 138****0000。", 1798060000, true, ""),
        // 刚收到的验证码邮件：时间用「现在」，这样右下角的验证码气泡能立刻演示出来
        ("阿里云", "system@aliyun.com", "【阿里云】登录验证码",
         "您的验证码是 739201，5 分钟内有效，请勿转发给他人。", chrono::Utc::now().timestamp(), false, ""),
    ];

    for (i, (from_name, from_addr, subject, snippet, ts, seen, attach)) in demo.iter().enumerate() {
        let body_text = format!("你好：\n\n{snippet}\n\n—— 本邮件由演示数据生成，仅用于界面预览。");
        let body_html = format!(
            "<div style=\"font:14px/1.7 sans-serif\"><p>你好：</p><p>{snippet}</p>\
             <p style=\"color:#888\">—— 本邮件由演示数据生成，仅用于界面预览。</p></div>"
        );
        let p = ParsedMail {
            subject: (*subject).into(),
            from_name: (*from_name).into(),
            from_addr: (*from_addr).into(),
            to_addrs: "demo@example.com".into(),
            cc_addrs: String::new(),
            message_id: format!("demo-{i}@kikimail.local"),
            date_ts: *ts,
            snippet: (*snippet).into(),
            body_text,
            body_html,
            attach_names: (*attach).into(),
            attach_count: if attach.is_empty() { 0 } else { 1 },
            attachments: Vec::new(),
        };
        let mid = db::upsert_message(&conn, acc, inbox, 1000 + i as u32, 35000, *seen, false, &p)?;

        // 带附件的那封：真写一个文件到 attachments 目录，界面上的「打开/另存」才有东西可点
        if !attach.is_empty() {
            let dir = km_core::home_dir()
                .join("attachments")
                .join(acc.to_string())
                .join((1000 + i).to_string());
            std::fs::create_dir_all(&dir)?;
            let path = dir.join(format!("1-{attach}"));
            let body = "OTN 环网割接窗口确认\n\n时间：本周三 00:00 – 04:00\n范围：联通-移动互联段\n联系人：王工\n";
            std::fs::write(&path, body)?;
            let row = km_core::model::AttachmentRow {
                id: 0,
                message_id: 0,
                name: (*attach).into(),
                ctype: "text/plain".into(),
                size: body.len() as i64,
                path: path.to_string_lossy().to_string(),
            };
            db::replace_attachments(&conn, mid, &[row])?;
        } else {
            db::replace_attachments(&conn, mid, &[])?;
        }
    }
    db::refresh_counts(&conn, inbox)?;
    println!(
        "演示数据已写入 {}（账号 {}，收件箱 {} 封）",
        km_core::db_path().display(),
        na.email,
        demo.len()
    );
    Ok(())
}

fn truncate(s: &str, n: usize) -> String {    let count = s.chars().count();
    if count <= n {
        return s.to_string();
    }
    format!("{}…", s.chars().take(n).collect::<String>())
}
