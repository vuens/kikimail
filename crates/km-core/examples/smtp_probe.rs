//! 手工验 SMTP 协议层：`cargo run --example smtp_probe -- <host> <port> <implicit 0|1> <user> <pass>`
//!
//! 不做真实投递（收件人写 invalid@example.invalid），目的是看到哪一步被服务器认下来：
//! 能走到 535「认证失败」就说明 EHLO / STARTTLS / TLS / AUTH 全通了，
//! 剩下的只是凭据或出口网络问题。
//!
//! 不带参数时用 smtp.office365.com:587 + 空凭据，只验到认证前一步。

use std::time::Duration;

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let host = args.get(1).cloned().unwrap_or("smtp.office365.com".into());
    let port: u16 = args
        .get(2)
        .and_then(|p| p.parse().ok())
        .unwrap_or(587);
    let implicit = args.get(3).map(|v| v == "1").unwrap_or(false);
    let user = args.get(4).cloned().unwrap_or_default();
    let pass = args.get(5).cloned().unwrap_or_default();

    let rt = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .expect("runtime");
    let proxy = km_core::proxyconn::active_proxy();
    println!("代理：{proxy:?}  目标：{host}:{port} implicit_tls={implicit}");

    let raw = b"From: probe@example.invalid\r\nTo: invalid@example.invalid\r\nSubject: probe\r\n\r\nprobe\r\n";
    let res = rt.block_on(km_core::smtp_wire::deliver(
        &host,
        port,
        implicit,
        proxy.as_deref(),
        &user,
        &pass,
        false,
        "probe@example.invalid",
        &["invalid@example.invalid".to_string()],
        raw,
        Duration::from_secs(20),
    ));
    match res {
        Ok(()) => println!("结果：居然投递成功了（说明该服务器是开放中继，别用它）"),
        Err(e) => println!("结果：{e}"),
    }
}
