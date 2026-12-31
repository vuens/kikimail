//! RS 版自检汇总探针（只读为主，唯一的写操作是 `seen` 子命令的 FLAGS 往返）。
//!
//! 用法（仓库根，注意先 `cargo build --release --examples`）：
//!   selftest_probe flags  <db> <acc> <mailbox> <uid>[,<uid>...]
//!   selftest_probe seen   <db> <acc> <mailbox> <uid> [seen|unseen]   # push 后回读
//!   selftest_probe sync   <db> <acc> <mailbox> <limit>               # 增量同步一轮
//!   selftest_probe full   <db> <acc> <mailbox> <limit>               # 全量补齐一轮
//!   selftest_probe gap    <db> <acc> <mailbox>                       # 服务器 vs 本地 uid 差集
//!   selftest_probe gaps   <db>                                      # 全账号漏收扫描
//!   selftest_probe incr   <db>                                      # 全账号收件箱增量一轮（看 inserted）

use km_core::db;
use km_core::imap::{all_uids, fetch_flags, push_seen, ImapConfig};
use std::collections::HashSet;

fn rt() -> tokio::runtime::Runtime {
    tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .expect("runtime")
}

fn acc_of(conn: &rusqlite::Connection, id: i64) -> Option<km_core::model::Account> {
    match db::account_by_id(conn, id) {
        Ok(Some(a)) => Some(a),
        _ => {
            println!("ERR account {id}");
            None
        }
    }
}

fn main() {
    let a: Vec<String> = std::env::args().collect();
    if a.len() < 3 {
        eprintln!("usage: selftest_probe <cmd> <db> ...");
        return;
    }
    let cmd = a[1].as_str();
    let path = std::path::Path::new(&a[2]);
    let conn = match db::open(path) {
        Ok(c) => c,
        Err(e) => {
            println!("ERR open db: {e:?}");
            return;
        }
    };
    let r = rt();

    match cmd {
        "flags" => {
            let acc_id: i64 = a[3].parse().unwrap();
            let mailbox = a[4].clone();
            let uids: Vec<u32> = a[5].split(',').filter_map(|s| s.parse().ok()).collect();
            let Some(acc) = acc_of(&conn, acc_id) else { return };
            let cfg = ImapConfig::from_account(&acc);
            match r.block_on(fetch_flags(&cfg, &mailbox, &uids)) {
                Ok(list) => {
                    println!("server {} files={}", mailbox, list.len());
                    for (uid, seen, flagged) in &list {
                        println!("  uid={uid} seen={seen} flagged={flagged}");
                    }
                    let got: HashSet<u32> = list.iter().map(|(u, _, _)| *u).collect();
                    let miss: Vec<_> = uids.iter().filter(|u| !got.contains(u)).collect();
                    if !miss.is_empty() {
                        println!("  NOT-ON-SERVER: {miss:?}");
                    }
                }
                Err(e) => println!("ERR {e:?}"),
            }
        }
        "seen" => {
            let acc_id: i64 = a[3].parse().unwrap();
            let mailbox = a[4].clone();
            let uid: u32 = a[5].parse().unwrap();
            let seen = a.get(6).map(|s| s.as_str()) != Some("unseen");
            let Some(acc) = acc_of(&conn, acc_id) else { return };
            let cfg = ImapConfig::from_account(&acc);
            println!("acc={} mailbox={mailbox} uid={uid} set_seen={seen}", acc.email);
            match r.block_on(push_seen(&cfg, &mailbox, &[uid], seen)) {
                Ok(n) => println!("push OK {n}"),
                Err(e) => println!("push ERR {e:?}"),
            }
            match r.block_on(fetch_flags(&cfg, &mailbox, &[uid])) {
                Ok(list) => {
                    for (u, s, f) in list {
                        println!("  server uid={u} seen={s} flagged={f}");
                    }
                }
                Err(e) => println!("  refetch ERR {e:?}"),
            }
        }
        "sync" => {
            let acc_id: i64 = a[3].parse().unwrap();
            let mailbox = a[4].clone();
            let limit: u32 = a[5].parse().unwrap();
            let Some(acc) = acc_of(&conn, acc_id) else { return };
            let t = std::time::Instant::now();
            match r.block_on(km_core::sync::sync_folder(&conn, &acc, &mailbox, limit)) {
                Ok(rep) => println!(
                    "OK sync {} fetched={} inserted={} failed={} tomb={} rules={:?} elapsed={:?}",
                    rep.folder, rep.fetched, rep.inserted, rep.failed, rep.skipped_tombstone, rep.rules_hit, t.elapsed()
                ),
                Err(e) => println!("ERR {e:?} elapsed={:?}", t.elapsed()),
            }
        }
        "full" => {
            let acc_id: i64 = a[3].parse().unwrap();
            let mailbox = a[4].clone();
            let limit: u32 = a[5].parse().unwrap();
            let Some(acc) = acc_of(&conn, acc_id) else { return };
            let t = std::time::Instant::now();
            match r.block_on(km_core::sync::sync_folder_full(&conn, &acc, &mailbox, limit, |f, n| {
                println!("  progress fetched={f} inserted={n}");
            })) {
                Ok(rep) => println!(
                    "OK full {} fetched={} inserted={} failed={} tomb={} elapsed={:?}",
                    rep.folder, rep.fetched, rep.inserted, rep.failed, rep.skipped_tombstone, t.elapsed()
                ),
                Err(e) => println!("ERR {e:?} elapsed={:?}", t.elapsed()),
            }
        }
        "gap" => {
            let acc_id: i64 = a[3].parse().unwrap();
            let mailbox = a[4].clone();
            let Some(acc) = acc_of(&conn, acc_id) else { return };
            gap_one(&conn, &r, &acc, &mailbox);
        }
        "gaps" => {
            let folders = db::folders_all(&conn).unwrap_or_default();
            let mut accs: Vec<i64> = folders.iter().map(|f| f.account_id).collect();
            accs.sort_unstable();
            accs.dedup();
            for acc_id in accs {
                let Some(acc) = acc_of(&conn, acc_id) else { continue };
                println!("== {} (#{}) ==", acc.email, acc.id);
                let mut targets: Vec<&km_core::model::Folder> = folders
                    .iter()
                    .filter(|f| f.account_id == acc_id && (f.total > 0 || f.role == "inbox"))
                    .collect();
                targets.sort_by_key(|f| f.id);
                for f in targets {
                    gap_one(&conn, &r, &acc, &f.name);
                }
            }
        }
        "incr" => {
            let accs = db::accounts(&conn).unwrap_or_default();
            for acc in accs {
                let t = std::time::Instant::now();
                match r.block_on(km_core::sync::sync_folder(&conn, &acc, "INBOX", 100)) {
                    Ok(rep) => println!(
                        "{} INBOX fetched={} inserted={} failed={} elapsed={:?}",
                        acc.email, rep.fetched, rep.inserted, rep.failed, t.elapsed()
                    ),
                    Err(e) => println!("{} INBOX ERR {e:?}", acc.email),
                }
            }
        }
        _ => eprintln!("unknown cmd {cmd}"),
    }
}

fn gap_one(conn: &rusqlite::Connection, r: &tokio::runtime::Runtime, acc: &km_core::model::Account, mailbox: &str) {
    let folders = db::folders_all(conn).unwrap_or_default();
    let Some(f) = folders.iter().find(|f| f.account_id == acc.id && f.name == mailbox) else {
        println!("  {mailbox}: 本地没有这个文件夹");
        return;
    };
    let mut known = db::folder_uids(conn, f.id).unwrap_or_default();
    if let Ok(td) = db::tombstones(conn, acc.id, mailbox) {
        known.extend(td);
    }
    let cfg = ImapConfig::from_account(acc);
    match r.block_on(all_uids(&cfg, mailbox)) {
        Ok(server) => {
            let server_set: HashSet<u32> = server.iter().copied().collect();
            let missing: Vec<u32> = server_set.difference(&known).copied().collect();
            let local_only = known.difference(&server_set).count();
            let mut sample = missing.clone();
            sample.sort_unstable();
            sample.truncate(12);
            println!(
                "  {mailbox}: server={} local={} missing={} local_only={} sample_missing={:?}",
                server.len(),
                known.len(),
                missing.len(),
                local_only,
                sample
            );
        }
        Err(e) => println!("  {mailbox}: ERR {e:?}"),
    }
}
