//! 一次性诊断：把某账号某邮箱里的一封 uid 标成已读/未读，然后回读服务器 FLAGS 验证。
//!
//! 用法（在仓库根）：
//!   cargo run --release --example push_seen_probe -- "<db 路径>" <账号 id> <邮箱名> <uid> [seen|unseen]
//!
//! 输出 OK <条数> 表示服务器接受；ERR ... 会把 IMAP 的原始错误打出来
//! （主程序里这条链是后台线程 + `let _ =`，失败是静默的，所以要靠这个探针看原因）。
//! 最后一行 `server seen=...` 是回读服务器后的真实标记。

use km_core::db;
use km_core::imap::{fetch_newest, push_seen, ImapConfig};

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args.len() < 5 {
        eprintln!("usage: push_seen_probe <db> <account_id> <mailbox> <uid> [seen|unseen]");
        return;
    }
    let path = std::path::Path::new(&args[1]);
    let conn = match db::open(path) {
        Ok(c) => c,
        Err(e) => {
            println!("ERR open db: {e:?}");
            return;
        }
    };
    let acc_id: i64 = args[2].parse().expect("account id");
    let acc = match db::account_by_id(&conn, acc_id) {
        Ok(Some(a)) => a,
        Ok(None) => {
            println!("ERR account {acc_id} not found");
            return;
        }
        Err(e) => {
            println!("ERR query account: {e:?}");
            return;
        }
    };
    let mailbox = args[3].clone();
    let uid: u32 = args[4].parse().expect("uid");
    let seen = match args.get(5).map(|s| s.as_str()) {
        Some("unseen") => false,
        _ => true,
    };
    let cfg = ImapConfig::from_account(&acc);
    println!(
        "acc={} host={}:{} mailbox={} uid={} seen={} oauth={} proxy={:?}",
        acc.email,
        cfg.host,
        cfg.port,
        mailbox,
        uid,
        seen,
        cfg.refresh.is_some(),
        cfg.proxy
    );
    let rt = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .expect("runtime");
    match rt.block_on(push_seen(&cfg, &mailbox, &[uid], seen)) {
        Ok(n) => println!("OK {n}"),
        Err(e) => println!("ERR {e:?}"),
    }
    // 回读：服务器上这封现在到底是什么状态
    match rt.block_on(fetch_newest(&cfg, &mailbox, 80)) {
        Ok(list) => {
            let hit = list.iter().find(|m| m.uid == uid);
            match hit {
                Some(m) => println!("server uid={} seen={} flagged={}", m.uid, m.seen, m.flagged),
                None => println!("server uid={uid} 不在最近 80 封里，没法回读"),
            }
        }
        Err(e) => println!("ERR refetch: {e:?}"),
    }
}
