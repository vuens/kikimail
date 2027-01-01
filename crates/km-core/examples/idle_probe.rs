//! 探针：拿本机库里的某个账号试挂 IMAP IDLE。
//!
//! cargo run --release --example idle_probe -- 11            只挂着看能不能连
//! cargo run --release --example idle_probe -- 11 append     挂着的同时塞一封测试信，量推送延迟

use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Arc;

fn main() {
    let id: i64 = std::env::args().nth(1).and_then(|s| s.parse().ok()).unwrap_or(11);
    let mode = std::env::args().nth(2).unwrap_or_default();
    let do_append = mode == "append";
    let send_only = mode == "send";
    let subject = std::env::args().nth(3).unwrap_or_else(|| "IDLE 推送测试".to_string());
    let rt = tokio::runtime::Builder::new_current_thread().enable_all().build().unwrap();
    let conn = km_core::open_db().unwrap();
    let accs = km_core::db::accounts(&conn).unwrap();
    println!("账号：");
    for a in &accs {
        println!("  {}  id={} host={}:{}", a.email, a.id, a.imap_host, a.imap_port);
    }
    let Some(a) = accs.into_iter().find(|a| a.id == id) else {
        println!("没有 id={id} 的账号");
        return;
    };
    let cfg = km_core::imap::ImapConfig::from_account(&a);
    println!("试连 {}:{}  proxy={:?}  append={}", cfg.host, cfg.port, cfg.proxy, do_append);

    rt.block_on(async {
        if send_only {
            let mark = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_millis();
            println!("塞测试信（只塞不挂线）…");
            match km_core::idle::test_append(&cfg, "INBOX", &subject, "探针塞进来的测试信，用来量推送延迟。").await {
                Ok(()) => println!("APPEND 完成 t={mark}"),
                Err(e) => println!("APPEND 失败：{e}"),
            }
            return;
        }
        let t0 = Arc::new(AtomicU64::new(0));
        let t0w = t0.clone();
        let watch = async {
            let started = std::time::Instant::now();
            let r = km_core::idle::watch(&cfg, "INBOX", move || {
                let back = t0w.load(Ordering::SeqCst);
                let ms = if back > 0 { (std::time::Instant::now().duration_since(started).as_millis() as u64).saturating_sub(back) } else { 0 };
                println!(">>> 服务器推了新信！回调时距全程开始 {} 毫秒", ms);
            })
            .await;
            match r {
                Ok(()) => println!("watch 正常收手"),
                Err(e) => println!("watch 报错：{e}"),
            }
        };
        let w = tokio::time::timeout(std::time::Duration::from_secs(if do_append { 70 } else { 45 }), watch);
        if !do_append {
            match w.await {
                Ok(()) => {}
                Err(_) => println!("45 秒内没断：IDLE 挂住了"),
            }
            return;
        }
        let t0c = t0.clone();
        let cfg2 = cfg.clone();
        let feeder = async {
            tokio::time::sleep(std::time::Duration::from_secs(10)).await;
            let mark = std::time::Instant::now();
            println!("塞测试信…");
            match km_core::idle::test_append(&cfg2, "INBOX", "IDLE 推送测试", "这封是探针塞进去的，用来量推送延迟。").await {
                Ok(()) => println!("APPEND 完成，等着看回调"),
                Err(e) => println!("APPEND 失败：{e}"),
            }
            let _ = mark;
            let _ = t0c;
        };
        tokio::join!(w, feeder);
    });
}
