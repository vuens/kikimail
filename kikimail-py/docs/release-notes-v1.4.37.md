# KikiMail 1.4.37

## Gmail 加进来展开不了：IMAP 现在也走代理了

侧栏里 `user.b@example.com` 那一行没有展开箭头、点不开，根因不是树的问题——它一个文件夹都没同步下来：

```
user.b@example.com 收取失败：连不上 imap.gmail.com:993（[WinError 10060] …）
```

IMAP / SMTP 是裸 socket，`imaplib` 不认 HTTP 代理，之前只有 WebDAV、翻译、OAuth 这些走 urllib 的请求穿了代理，收信这一段还在直连，国内直连 Gmail 的 993 端口必然超时。文件夹为空，侧栏自然没有子项可展开。

这一版补上：

- 新增 `proxyconn`：连 IMAP / SMTP 时先和代理建隧道（HTTP 走 `CONNECT`，`socks5://` 走 SOCKS5 握手），再在隧道上做 TLS，证书仍按 `imap.gmail.com` 校验，不会因代理报证书错。
- 代理取的是当前生效值：设置里填了就用自己的，没填就用系统代理（所以本机不用再点一次「用系统代理」也能收 Gmail）。本机 / 回环地址不走代理，避免自己套自己。
- 发信（SMTP，含 465 SSL 与 587 STARTTLS）同一套隧道，Gmail 发信也不会再超时。

本机实测：`user.b@example.com` 经 `127.0.0.1:7897` 连上 IMAP，`LIST` 返回 14 个文件夹（INBOX、[Gmail]/已删除邮件、[Gmail]/已发邮件、[Gmail]/垃圾邮件…），同步后侧栏就有了子项、箭头可展开。

## 其他

- 安卓端同步版本号：versionCode 42 / versionName 1.4.37。
- 自检 533 项 0 失败（新增代理地址解析、隧道替换/还原、本机不穿代理等 9 项）；冒烟全部通过。

## 下载

- Windows：`KikiMail-1.4.37-win64.zip`（固定的最新版地址用不带版本号的 `KikiMail-win64.zip`）
- 安卓：`KikiMail-1.4.37.apk`（固定的最新版地址用不带版本号的 `KikiMail.apk`）
