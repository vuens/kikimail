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
    let rows = db::recent_messages(&conn, folder.id, n, 0)?;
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

/// 一封演示邮件的定义（写起来比十几个参数的函数调用清楚）
struct DemoMail {
    acc: i64,
    folder: i64,
    seq: u32,
    from_name: &'static str,
    from_addr: &'static str,
    to: &'static str,
    subject: &'static str,
    snippet: &'static str,
    /// 纯文本正文；空就用 snippet 拼一段
    text: &'static str,
    html: &'static str,
    ts: i64,
    seen: bool,
    flagged: bool,
    labels: &'static str,
    /// (文件名, MIME 类型, 文本内容)——演示用的假文件，只为了让附件条和图标有东西显示
    attach: &'static [(&'static str, &'static str, &'static str)],
}

fn demo_add(conn: &km_core::rusqlite::Connection, m: &DemoMail) -> Result<i64> {
    use km_core::model::{AttachmentRow, ParsedMail};

    let body_text = if m.text.is_empty() {
        format!("你好：\n\n{}\n\n—— 本邮件由演示数据生成，仅用于界面预览。", m.snippet)
    } else {
        m.text.to_string()
    };
    let body_html = if m.html.is_empty() {
        format!(
            "<div style=\"font:14px/1.75 -apple-system,'Segoe UI',sans-serif;color:#333\">\
             <p>你好：</p><p>{}</p>\
             <p style=\"color:#999;font-size:13px\">—— 本邮件由演示数据生成，仅用于界面预览。</p></div>",
            m.snippet
        )
    } else {
        m.html.to_string()
    };
    let names: Vec<&str> = m.attach.iter().map(|a| a.0).collect();
    let p = ParsedMail {
        subject: m.subject.into(),
        from_name: m.from_name.into(),
        from_addr: m.from_addr.into(),
        to_addrs: m.to.into(),
        cc_addrs: String::new(),
        message_id: format!("demo-{}-{}@kikimail.local", m.acc, m.seq),
        date_ts: m.ts,
        snippet: m.snippet.into(),
        body_text,
        body_html,
        attach_names: names.join(", "),
        attach_count: m.attach.len(),
        attachments: Vec::new(),
    };
    let mid = km_core::db::upsert_message(
        conn,
        m.acc,
        m.folder,
        m.seq,
        p.body_text.len().min(u32::MAX as usize) as u32,
        m.seen,
        m.flagged,
        &p,
    )?;
    if !m.labels.is_empty() {
        km_core::db::set_labels(conn, mid, m.labels)?;
    }
    if m.attach.is_empty() {
        km_core::db::replace_attachments(conn, mid, &[])?;
        return Ok(mid);
    }
    // 附件真写一份到 attachments 目录：界面上「打开/另存」才有东西可点
    let dir = km_core::home_dir()
        .join("attachments")
        .join(m.acc.to_string())
        .join(m.seq.to_string());
    std::fs::create_dir_all(&dir)?;
    let mut rows = Vec::new();
    for (i, (name, ctype, content)) in m.attach.iter().enumerate() {
        let path = dir.join(format!("{}-{}", i + 1, name));
        std::fs::write(&path, content.as_bytes())?;
        rows.push(AttachmentRow {
            id: 0,
            message_id: 0,
            name: (*name).into(),
            ctype: (*ctype).into(),
            size: content.len() as i64,
            path: path.to_string_lossy().to_string(),
        });
    }
    km_core::db::replace_attachments(conn, mid, &rows)?;
    Ok(mid)
}

/// 往库里塞一整套演示数据：3 个账户、5 类文件夹、20 多封虚构邮件，外加聚合规则、演示设置。
/// 专给 README 截图和界面调试用——不连网、不碰真实账号（密码是假的，IMAP 指向本机空端口）。
fn cmd_seed_demo() -> Result<()> {
    use km_core::model::{NewAccount, RemoteFolder};

    let conn = km_core::open_db()?;
    for t in [
        "messages",
        "attachments",
        "folders",
        "accounts",
        "settings",
        "rules",
        "translations",
        "deleted_uids",
        "pending_ops",
        "cloud_files",
        "contacts",
    ] {
        let _ = conn.execute(&format!("DELETE FROM {t}"), []);
    }
    let _ = conn.execute("DELETE FROM sqlite_sequence", []);

    let now = chrono::Local::now().timestamp();
    let hour = 3600i64;
    let day = 86400i64;

    // ---------------- 账户 ----------------
    let mk = |email: &str, name: &str| -> NewAccount {
        let mut a = NewAccount::with_defaults(email, "demo-only");
        a.display_name = name.to_string();
        a.provider = "custom".into();
        a.imap_host = "127.0.0.1".into();
        a.imap_port = 9; // discard 端口，收信只会失败，绝不会碰到真实服务器
        a.smtp_host = "127.0.0.1".into();
        a.smtp_port = 9;
        a.username = email.to_string();
        a
    };
    let inbox_mail = mk("demo@example.com", "demo@example.com");
    let a1 = km_core::db::upsert_account(&conn, &inbox_mail)?;
    let work_mail = mk("work@example.org", "项目部 张明");
    let a2 = km_core::db::upsert_account(&conn, &work_mail)?;
    let side_mail = mk("me@example.net", "me@example.net");
    let a3 = km_core::db::upsert_account(&conn, &side_mail)?;
    {
        use km_core::rusqlite::params;
        conn.execute(
            "UPDATE accounts SET color=?1, signature=?2, sync_days=?3 WHERE id=?4",
            params!["#2f6fed", "张明 · 项目部\n138****0000", 90i64, a1],
        )?;
        conn.execute(
            "UPDATE accounts SET color=?1, signature=?2, sync_days=?3 WHERE id=?4",
            params!["#12b7f5", "张明 | 工程部\n内线 8666", 60i64, a2],
        )?;
        conn.execute(
            "UPDATE accounts SET color=?1, sync_days=?2 WHERE id=?3",
            params!["#d93025", 30i64, a3],
        )?;
    }
    km_core::db::set_account_pinned(&conn, a1, true)?;
    km_core::db::set_account_pinned(&conn, a2, true)?;
    km_core::db::set_account_order(&conn, &[a1, a2, a3])?;

    // ---------------- 文件夹 ----------------
    let mut fold = std::collections::HashMap::<String, i64>::new();
    for (acc, tag) in [(a1, "a1"), (a2, "a2"), (a3, "a3")] {
        for (name, display, role) in [
            ("INBOX", "收件箱", "inbox"),
            ("Sent", "已发送", "sent"),
            ("Drafts", "草稿", "drafts"),
            ("Junk", "垃圾邮件", "junk"),
            ("Trash", "已删除", "trash"),
        ] {
            let id = km_core::db::upsert_folder(
                &conn,
                acc,
                &RemoteFolder {
                    name: name.into(),
                    display: display.into(),
                    role: role.into(),
                },
            )?;
            fold.insert(format!("{tag}/{name}"), id);
        }
    }
    let f = |k: &str| -> i64 { *fold.get(k).unwrap_or(&0) };

    // ---------------- 邮件 ----------------
    let mails: Vec<DemoMail> = vec![
        // —— 常用收件箱（demo@example.com）——
        DemoMail {
            acc: a1, folder: f("a1/INBOX"), seq: 1001,
            from_name: "阿里云", from_addr: "system@example-aliyun.com",
            to: "demo@example.com",
            subject: "【阿里云】登录验证码",
            snippet: "您的验证码是 739201，5 分钟内有效，请勿转发给他人。",
            text: "", html: "", ts: now - 6 * 60,
            seen: false, flagged: false, labels: "", attach: &[],
        },
        DemoMail {
            acc: a1, folder: f("a1/INBOX"), seq: 1002,
            from_name: "阿里云", from_addr: "system@example-aliyun.com",
            to: "demo@example.com",
            subject: "【续费提醒】您有 1 台云服务器将在 7 天后到期",
            snippet: "实例 i-demo8x2k 将于 7 天后到期，为避免业务中断请及时续费。",
            text: "你好：\n\n实例 i-demo8x2k（2 核 4G，华东 1）将于 7 天后到期。\n到期后实例会先停机保留 15 天，之后释放磁盘快照。\n\n续费入口：控制台 → 实例列表 → 续费。\n\n—— 本邮件由演示数据生成，仅用于界面预览。",
            html: "<div style=\"font:14px/1.8 -apple-system,'Segoe UI',sans-serif;color:#333\">\
                   <p>你好：</p>\
                   <p>实例 <b>i-demo8x2k</b>（2 核 4G，华东 1）将于 <b style=\"color:#d93025\">7 天后到期</b>。</p>\
                   <p>到期后实例会先停机保留 15 天，之后释放磁盘与快照。</p>\
                   <table cellpadding=\"8\" cellspacing=\"0\" style=\"border-collapse:collapse;font-size:13px;margin:12px 0\">\
                   <tr style=\"background:#f5f7fa\"><th align=\"left\" style=\"border:1px solid #e5e8ee\">实例</th>\
                   <th align=\"left\" style=\"border:1px solid #e5e8ee\">规格</th>\
                   <th align=\"left\" style=\"border:1px solid #e5e8ee\">到期日</th></tr>\
                   <tr><td style=\"border:1px solid #e5e8ee\">i-demo8x2k</td>\
                   <td style=\"border:1px solid #e5e8ee\">2 核 4G / 40G 高效云盘</td>\
                   <td style=\"border:1px solid #e5e8ee\">2027-01-09</td></tr></table>\
                   <p><a href=\"https://example.com/renew\" style=\"display:inline-block;padding:8px 18px;background:#2f6fed;color:#fff;border-radius:6px;text-decoration:none\">去续费</a></p>\
                   <p style=\"color:#999;font-size:13px\">—— 本邮件由演示数据生成，仅用于界面预览。</p></div>",
            ts: now - 52 * 60,
            seen: false, flagged: false, labels: "", attach: &[],
        },
        DemoMail {
            acc: a1, folder: f("a1/INBOX"), seq: 1003,
            from_name: "中国石化", from_addr: "service@example-sinopec.com",
            to: "demo@example.com",
            subject: "加油卡对账单（2026 年 12 月）",
            snippet: "12 月共加油 8 笔、合计 3 286.40 元，对账单与积分明细见附件。",
            text: "尊敬的客户：\n\n2026 年 12 月加油卡对账单已生成：\n共 8 笔，合计 3 286.40 元，积分 3 286 分。\n\n明细见附件。\n\n—— 本邮件由演示数据生成，仅用于界面预览。",
            html: "", ts: now - 3 * hour,
            seen: false, flagged: false, labels: "账单",
            attach: &[
                ("加油卡对账单-2026-12.pdf", "application/pdf", "%PDF-1.4 演示用对账单文件（非真实 PDF）"),
            ],
        },
        DemoMail {
            acc: a1, folder: f("a1/INBOX"), seq: 1004,
            from_name: "中国石化", from_addr: "service@example-sinopec.com",
            to: "demo@example.com",
            subject: "电子发票已开具：2026-12-30 购油",
            snippet: "您的电子发票已开具，价税合计 486.00 元，可在附件中下载。",
            text: "", html: "", ts: now - day,
            seen: true, flagged: false, labels: "账单",
            attach: &[("电子发票-20261230.pdf", "application/pdf", "%PDF-1.4 演示用发票文件（非真实 PDF）")],
        },
        DemoMail {
            acc: a1, folder: f("a1/INBOX"), seq: 1005,
            from_name: "中国石化", from_addr: "service@example-sinopec.com",
            to: "demo@example.com",
            subject: "周末站点优惠：加 200 减 15",
            snippet: "本周末指定站点加油满 200 元立减 15 元，每位客户限用一次。",
            text: "", html: "", ts: now - 2 * day,
            seen: true, flagged: false, labels: "", attach: &[],
        },
        DemoMail {
            acc: a1, folder: f("a1/INBOX"), seq: 1006,
            from_name: "京东", from_addr: "order@example-jd.com",
            to: "demo@example.com",
            subject: "您的订单已发货：固态硬盘 1TB",
            snippet: "订单 8xxxxxx 已由顺丰发出，运单号 SF0000000000000，预计明天送达。",
            text: "", html: "", ts: now - 4 * hour,
            seen: false, flagged: false, labels: "",
            attach: &[("发货单.png", "image/png", "演示用图片占位（非真实 PNG）")],
        },
        DemoMail {
            acc: a1, folder: f("a1/INBOX"), seq: 1007,
            from_name: "京东", from_addr: "order@example-jd.com",
            to: "demo@example.com",
            subject: "发票已开具：订单 8xxxxxx",
            snippet: "电子普通发票已开具，金额 649.00 元，下载后可用于报销。",
            text: "", html: "", ts: now - 3 * day,
            seen: true, flagged: false, labels: "账单",
            attach: &[("invoice-2026-12.pdf", "application/pdf", "%PDF-1.4 演示用发票（非真实 PDF）")],
        },
        DemoMail {
            acc: a1, folder: f("a1/INBOX"), seq: 1008,
            from_name: "王工", from_addr: "wang.gong@example.org",
            to: "demo@example.com",
            subject: "OTN 环网割接窗口确认",
            snippet: "老张，机房的割接窗口批下来了，周三凌晨 0 点到 4 点。",
            text: "老张：\n\n机房的割接窗口批下来了，周三 00:00–04:00，影响 A/B 两个环。\n割接顺序、退网清单和回退脚本都在附件里，麻烦提前过一遍。\n\n王工\n—— 本邮件由演示数据生成，仅用于界面预览。",
            html: "", ts: now - 70 * 60,
            seen: false, flagged: false, labels: "",
            attach: &[
                ("割接窗口说明.txt", "text/plain", "OTN 环网割接窗口\n\n时间：本周三 00:00 - 04:00\n范围：A 环 / B 环互联段\n回退：见脚本 cutover-rollback.txt\n联系人：王工\n"),
                ("割接清单.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "演示用表格占位（非真实 xlsx）"),
                ("拓扑示意.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "演示用文档占位（非真实 docx）"),
            ],
        },
        DemoMail {
            acc: a1, folder: f("a1/INBOX"), seq: 1009,
            from_name: "中国移动", from_addr: "notice@example-10086.cn",
            to: "demo@example.com",
            subject: "【北京移动】您的 2026 年 11 月话费账单已送达",
            snippet: "客户姓名 张*，手机号码 138****0000，本期应缴 128.00 元。",
            text: "", html: "", ts: now - 4 * day,
            seen: true, flagged: false, labels: "账单", attach: &[],
        },
        DemoMail {
            acc: a1, folder: f("a1/INBOX"), seq: 1010,
            from_name: "财务部", from_addr: "finance@example.org",
            to: "demo@example.com",
            subject: "12 月报销单据本周五截止",
            snippet: "请把 12 月的差旅与采购单据在周五 17:00 前交到财务，模板见附件。",
            text: "各位：\n\n12 月报销单据请在本周五 17:00 前提交，逾期并入下月。\n发票抬头、税号、行程单缺一不可，模板见附件。\n\n财务部\n—— 本邮件由演示数据生成，仅用于界面预览。",
            html: "", ts: now - 5 * hour,
            seen: false, flagged: false, labels: "",
            attach: &[
                ("报销模板.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "演示用表格占位（非真实 xlsx）"),
                ("差旅标准.pdf", "application/pdf", "%PDF-1.4 演示用制度文件（非真实 PDF）"),
            ],
        },
        DemoMail {
            acc: a1, folder: f("a1/INBOX"), seq: 1011,
            from_name: "GitHub", from_addr: "notifications@example-github.com",
            to: "demo@example.com",
            subject: "[demo/repo] Dependabot alert: openssl has a known vulnerability",
            snippet: "Dependabot found a vulnerability in openssl 3.0.2 used by your project.",
            text: "Hi there,\n\nDependabot has found a security vulnerability in one of your dependencies.\n\nPackage: openssl\nInstalled version: 3.0.2\nPatched version: 3.0.13\nSeverity: high\n\nThe vulnerability allows a remote attacker to trigger a denial of service.\nPlease update the dependency as soon as possible.\n\n— 本邮件由演示数据生成，仅用于界面预览。",
            html: "", ts: now - 8 * hour,
            seen: false, flagged: false, labels: "订阅", attach: &[],
        },
        DemoMail {
            acc: a1, folder: f("a1/INBOX"), seq: 1012,
            from_name: "项目部", from_addr: "pm@example.org",
            to: "demo@example.com",
            subject: "第 52 周项目周报（含元旦值班安排）",
            snippet: "本周完成传输网割接 3 处、机房巡检 12 次，元旦期间安排 2 人值班。",
            text: "第 52 周项目周报\n\n一、本周完成\n1. 传输网割接 3 处，其中 A 环 2 处、B 环 1 处，均按窗口完成，无业务中断。\n2. 机房巡检 12 次，发现并处理空调高温告警 2 次、UPS 电池组落后 1 组。\n3. 完成新建站点的光缆验收 6 个，资料已归档。\n\n二、下周计划\n1. 元旦期间安排 2 人值班，重点保障核心机房供电与温控。\n2. 推进 B 环剩余 2 处割接的方案评审。\n3. 整理 2026 年全年故障台账，输出年度分析。\n\n三、需要协调\nB 环割接需要厂家工程师到场，请采购确认合同流程。\n\n—— 本邮件由演示数据生成，仅用于界面预览。",
            html: "", ts: now - 2 * day - 3 * hour,
            seen: true, flagged: false, labels: "", attach: &[],
        },
        DemoMail {
            acc: a1, folder: f("a1/INBOX"), seq: 1013,
            from_name: "运维值班", from_addr: "duty@example.org",
            to: "demo@example.com",
            subject: "下周值班表（1/5 - 1/11）",
            snippet: "下周你排在周三、周五夜班，交接班时间 20:00。",
            text: "", html: "", ts: now - 6 * hour,
            seen: true, flagged: false, labels: "", attach: &[],
        },
        DemoMail {
            acc: a1, folder: f("a1/INBOX"), seq: 1014,
            from_name: "李主任", from_addr: "li@example.org",
            to: "demo@example.com",
            subject: "关于机房空调改造的批复",
            snippet: "同意按方案二实施，预算控制在 12 万以内，春节前完工。",
            text: "张明：\n\n同意按方案二实施，预算控制在 12 万以内，春节前完工。\n施工期间注意不影响在用设备，夜间作业要报备。\n\n李\n—— 本邮件由演示数据生成，仅用于界面预览。",
            html: "", ts: now - 3 * day - 2 * hour,
            seen: true, flagged: true, labels: "", attach: &[],
        },
        // —— work@example.org ——
        DemoMail {
            acc: a2, folder: f("a2/INBOX"), seq: 2001,
            from_name: "供应商", from_addr: "sales@example-vendor.com",
            to: "work@example.org",
            subject: "合同扫描件与报价单（2027 年度）",
            snippet: "附上盖章版合同扫描件与 2027 年度报价单，请查收。",
            text: "", html: "", ts: now - 5 * hour,
            seen: false, flagged: false, labels: "",
            attach: &[
                ("合同扫描件.pdf", "application/pdf", "%PDF-1.4 演示用合同（非真实 PDF）"),
                ("报价单-2027.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "演示用表格占位"),
            ],
        },
        DemoMail {
            acc: a2, folder: f("a2/INBOX"), seq: 2002,
            from_name: "会务组", from_addr: "meeting@example.org",
            to: "work@example.org",
            subject: "1 月 6 日传输网例会（线上）",
            snippet: "会议改到 1 月 6 日上午 9:30，线上会议号 123 456 789。",
            text: "", html: "", ts: now - day - hour,
            seen: false, flagged: false, labels: "", attach: &[],
        },
        DemoMail {
            acc: a2, folder: f("a2/INBOX"), seq: 2003,
            from_name: "同事 小赵", from_addr: "zhao@example.org",
            to: "work@example.org",
            subject: "机房温控曲线导出方法",
            snippet: "你说的那个温控曲线，在网管里按「历史性能 → 环境量」导出就行。",
            text: "", html: "", ts: now - 2 * day, seen: true, flagged: false, labels: "", attach: &[],
        },
        DemoMail {
            acc: a2, folder: f("a2/INBOX"), seq: 2004,
            from_name: "采购部", from_addr: "buy@example.org",
            to: "work@example.org",
            subject: "请补充三家比价材料",
            snippet: "空调改造的比价还差一家，麻烦本周内补齐。",
            text: "", html: "", ts: now - 4 * day, seen: true, flagged: false, labels: "", attach: &[],
        },
        // —— me@example.net ——
        DemoMail {
            acc: a3, folder: f("a3/INBOX"), seq: 3001,
            from_name: "技术周刊", from_addr: "weekly@example-news.com",
            to: "me@example.net",
            subject: "本周技术周刊：自建服务的成本与取舍",
            snippet: "这期聊自建翻译 / 图床 / 备份的成本账，附三份实测表格。",
            text: "", html: "", ts: now - 9 * hour, seen: false, flagged: false, labels: "订阅", attach: &[],
        },
        DemoMail {
            acc: a3, folder: f("a3/INBOX"), seq: 3002,
            from_name: "宽带客服", from_addr: "service@example-isp.com",
            to: "me@example.net",
            subject: "12 月宽带账单",
            snippet: "本期费用 99.00 元，已于 12 月 28 日自动扣款。",
            text: "", html: "", ts: now - 5 * day, seen: true, flagged: false, labels: "账单", attach: &[],
        },
        DemoMail {
            acc: a3, folder: f("a3/INBOX"), seq: 3003,
            from_name: "读书会", from_addr: "club@example.org",
            to: "me@example.net",
            subject: "一月共读书目投票",
            snippet: "三本书选一本，投票截止周日晚上。",
            text: "", html: "", ts: now - 6 * day, seen: true, flagged: false, labels: "", attach: &[],
        },
        // —— 已发送 ——
        DemoMail {
            acc: a1, folder: f("a1/Sent"), seq: 1101,
            from_name: "demo@example.com", from_addr: "demo@example.com",
            to: "wang.gong@example.org",
            subject: "Re: OTN 环网割接窗口确认",
            snippet: "收到，清单我过完了，周三晚我值班，回退脚本再补一条链路。",
            text: "", html: "", ts: now - 55 * 60, seen: true, flagged: false, labels: "", attach: &[],
        },
        DemoMail {
            acc: a1, folder: f("a1/Sent"), seq: 1102,
            from_name: "demo@example.com", from_addr: "demo@example.com",
            to: "finance@example.org",
            subject: "12 月报销单据（3 份）",
            snippet: "附件是三份单据，发票与行程单都齐了。",
            text: "", html: "", ts: now - 3 * day, seen: true, flagged: false, labels: "",
            attach: &[("报销-12月.zip", "application/zip", "演示用压缩包占位（非真实 zip）")],
        },
        // —— 草稿 ——
        DemoMail {
            acc: a1, folder: f("a1/Drafts"), seq: 1201,
            from_name: "demo@example.com", from_addr: "demo@example.com",
            to: "pm@example.org",
            subject: "关于 B 环割接方案的几点意见",
            snippet: "方案整体可行，但回退时间窗口偏紧，建议……",
            text: "", html: "", ts: now - 40 * 60, seen: true, flagged: false, labels: "", attach: &[],
        },
        // —— 垃圾邮件 ——
        DemoMail {
            acc: a1, folder: f("a1/Junk"), seq: 1301,
            from_name: "会员中心", from_addr: "promo@example-spam.com",
            to: "demo@example.com",
            subject: "限时特惠：全场满减，仅剩 3 小时",
            snippet: "满 300 减 80，退订请回复 TD。",
            text: "", html: "", ts: now - 7 * hour, seen: false, flagged: false, labels: "推广", attach: &[],
        },
        DemoMail {
            acc: a1, folder: f("a1/Junk"), seq: 1302,
            from_name: "账户安全", from_addr: "notice@example-phish.com",
            to: "demo@example.com",
            subject: "账户已冻结，请点击链接解冻",
            snippet: "您的账户存在异常登录，24 小时内未验证将停用。",
            text: "", html: "", ts: now - day - 2 * hour, seen: false, flagged: false, labels: "", attach: &[],
        },
        // —— 已删除 ——
        DemoMail {
            acc: a1, folder: f("a1/Trash"), seq: 1401,
            from_name: "旧订阅", from_addr: "old@example-news.com",
            to: "demo@example.com",
            subject: "2025 年度回顾",
            snippet: "这是 2025 年的年度回顾，已归档。",
            text: "", html: "", ts: now - 10 * day, seen: true, flagged: false, labels: "", attach: &[],
        },
    ];

    let mut by_seq = std::collections::HashMap::<u32, i64>::new();
    for m in &mails {
        let mid = demo_add(&conn, m)?;
        by_seq.insert(m.seq, mid);
    }

    // 待办 / 稍后处理 / 最近查看：给「待办」「稍后」两个视图各来一条
    if let Some(&id) = by_seq.get(&1010) {
        km_core::db::set_todo(&conn, id, true, now + day)?;
    }
    if let Some(&id) = by_seq.get(&1013) {
        km_core::db::set_snooze(&conn, id, now + 20 * hour)?;
    }
    for seq in [1002u32, 1008, 1012] {
        if let Some(&id) = by_seq.get(&seq) {
            km_core::db::touch_viewed(&conn, id)?;
        }
    }

    // 文件夹计数（未读 / 总数）
    for id in fold.values() {
        km_core::db::refresh_counts(&conn, *id)?;
    }

    // ---------------- 演示设置 ----------------
    let s = |k: &str, v: &str| {
        let _ = km_core::db::set_setting(&conn, k, v);
    };
    s("theme", "light");
    s("theme_variant", "classic");
    s("font_size", "14");
    s("page_size", "500");
    s("sync_on_start", "0"); // 演示库不联网：假账号连本机空端口只会失败
    s("idle_push", "0");
    s("sync_every", "1");
    s("quick_sync_every", "0.5");
    s("close_to_tray", "1");
    s("remember_win", "1");
    s("notify_new_mail", "1");
    s("notify_only_inbox", "1");
    s("notify_sound", "1");
    s("send_sound", "1");
    s("show_images", "1");
    s("reply_quote", "1");
    s("undo_seconds", "10");
    s("backup_keep", "5");
    s("backup_every_hours", "24");
    s("webdav_folder", "KikiMail");
    s("webdav_cloud_folder", "cloud");
    s("translate_channel", "fast");
    s("translate_bench_auto", "1");
    s("translate_bench_every", "30");
    s("translate_bench_at", &now.to_string());
    // 测速结果用演示值（不含任何真实服务地址和密钥）
    s(
        "translate_bench",
        "[{\"name\":\"微软\",\"kind\":\"free\",\"id\":\"free:0\",\"ok\":true,\"ms\":420,\"note\":\"\"},\
          {\"name\":\"火山\",\"kind\":\"free\",\"id\":\"free:1\",\"ok\":true,\"ms\":610,\"note\":\"长段落会原样返回，自动跳过\"},\
          {\"name\":\"必应\",\"kind\":\"free\",\"id\":\"free:2\",\"ok\":true,\"ms\":980,\"note\":\"\"},\
          {\"name\":\"Yandex\",\"kind\":\"free\",\"id\":\"free:3\",\"ok\":true,\"ms\":1340,\"note\":\"\"},\
          {\"name\":\"LibreTranslate\",\"kind\":\"free\",\"id\":\"free:5\",\"ok\":false,\"ms\":0,\"note\":\"公共实例连不上\"},\
          {\"name\":\"MyMemory\",\"kind\":\"free\",\"id\":\"free:4\",\"ok\":false,\"ms\":0,\"note\":\"当日额度已用完\"}]",
    );
    for acc in [a1, a2, a3] {
        s(
            &format!("agg_rules.{acc}"),
            "[{\"kind\":\"any\",\"kw\":\"中国石化\",\"group\":\"中国石化\"},\
              {\"kind\":\"any\",\"kw\":\"京东\",\"group\":\"京东\"},\
              {\"kind\":\"from\",\"kw\":\"阿里云\",\"group\":\"阿里云\"}]",
        );
    }

    // 两条演示规则：验证码加星、账单加标签
    km_core::db::save_rule_full(
        &conn,
        "验证码 / 安全提醒（加星）",
        true,
        false,
        20,
        None,
        r#"[{"field":"subject","op":"contains","value":"验证码"},{"field":"subject","op":"contains","value":"安全提醒"}]"#,
        r#"[{"type":"star"}]"#,
    )?;
    km_core::db::save_rule_full(
        &conn,
        "账单 / 发票（加标签）",
        true,
        false,
        40,
        None,
        r#"[{"field":"subject","op":"contains","value":"账单"},{"field":"subject","op":"contains","value":"发票"}]"#,
        r#"[{"type":"label","value":"账单"}]"#,
    )?;

    let total: i64 = conn
        .query_row("SELECT COUNT(*) FROM messages", [], |r| r.get(0))
        .unwrap_or(0);
    println!(
        "演示数据已写入 {}（3 个账户，{} 封邮件）",
        km_core::db_path().display(),
        total
    );
    Ok(())
}

fn truncate(s: &str, n: usize) -> String {    let count = s.chars().count();
    if count <= n {
        return s.to_string();
    }
    format!("{}…", s.chars().take(n).collect::<String>())
}
