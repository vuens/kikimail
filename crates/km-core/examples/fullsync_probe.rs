//! 临时自检工具：验证「全量补齐」的取信通路（UID SEARCH + UID FETCH 差集）。
//!
//! 只补 `LIMIT` 封（默认 3），不会把几千封历史一次拉下来。
//! 用法：cargo run -p km-core --release --example fullsync_probe

fn main() {
    let limit: u32 = std::env::args()
        .nth(1)
        .and_then(|s| s.parse().ok())
        .unwrap_or(3);
    let conn = match km_core::open_db() {
        Ok(c) => c,
        Err(e) => {
            println!("open_db failed: {e}");
            return;
        }
    };
    let accs = match km_core::db::accounts(&conn) {
        Ok(a) => a,
        Err(e) => {
            println!("accounts failed: {e}");
            return;
        }
    };
    let Some(acc) = accs.first() else {
        println!("no account");
        return;
    };
    println!("account={} id={}", acc.email, acc.id);
    let rt = match tokio::runtime::Builder::new_current_thread().enable_all().build() {
        Ok(r) => r,
        Err(e) => {
            println!("runtime failed: {e}");
            return;
        }
    };
    let t = std::time::Instant::now();
    match rt.block_on(km_core::sync::sync_folder_full(&conn, acc, "INBOX", limit, |f, n| {
        println!("  progress fetched={f} inserted={n} t={:?}", t.elapsed());
    })) {
        Ok(rep) => println!(
            "OK folder={} fetched={} inserted={} failed={} tombstone={} elapsed={:?}",
            rep.folder,
            rep.fetched,
            rep.inserted,
            rep.failed,
            rep.skipped_tombstone,
            t.elapsed()
        ),
        Err(e) => println!("ERR {e}  elapsed={:?}", t.elapsed()),
    }
}
