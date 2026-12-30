//! 调试用：拿库里某个 OAuth 账号跑一次 list_folders，把错误原样打出来。
//! 用法：cargo run --release -p km-core --example ms_imap -- <db路径> <account_id>
use std::env;

fn main() {
    let db = env::args().nth(1).expect("db path");
    let aid: i64 = env::args().nth(2).expect("account id").parse().unwrap();
    let conn = rusqlite::Connection::open(db).expect("open db");
    let acc = km_core::db::account_by_id(&conn, aid).expect("query").expect("no such account");
    println!("account {} oauth={} secret_len={}", acc.email, acc.oauth, acc.oauth_secret.len());
    let cfg = km_core::imap::ImapConfig::from_account(&acc);
    println!("cfg host={} port={} user={} refresh={:?} proxy={:?}",
        cfg.host, cfg.port, cfg.user,
        cfg.refresh.as_ref().map(|r| r.chars().rev().take(8).collect::<String>()),
        cfg.proxy);
    let rt = tokio::runtime::Builder::new_current_thread().enable_all().build().unwrap();
    match rt.block_on(km_core::imap::list_folders(&cfg)) {
        Ok(list) => println!("ok {} folders: {:?}", list.len(),
            list.iter().take(8).map(|f| f.name.as_str()).collect::<Vec<_>>()),
        Err(e) => println!("ERR: {e}"),
    }
}
