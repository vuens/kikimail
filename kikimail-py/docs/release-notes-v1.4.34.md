# KikiMail 1.4.34

## Google 授权登录：403「尚未完成 Google 验证流程」已解决

浏览器里那句 `403: access_denied — kikimail 尚未完成 Google 验证流程` 不是应用没写对，而是 Google Cloud 项目这边两件事没配好。这一版把它们顺带做成了应用内提示，以后换机、重装不会再撞同一堵墙：

- **客户端密钥**：Google 桌面客户端换令牌**必须**带 `client_secret`，只填客户端 ID 会在换令牌那步报 `client_secret is missing.`。现在点「用 Google 登录」时，如果密钥框是空的，会先提示去 Google Cloud 控制台 →「客户端」→「桌面客户端」详情里复制 `GOCSPX-` 开头那串，并直接把设置窗口打开；密钥框的占位提示也从「可留空」改成对 Google 的正确说法（微软仍是公共客户端、确实不用填）。
- **测试用户**：项目还在「测试」发布状态时，只有写进「受众 → 测试用户」的邮箱能授权，其他人一律 403。授权等待超时或回调被拒时，状态行会直接说明「浏览器若显示 403 access_denied，是这个账号不在测试用户里，去 受众 → 测试用户 添加这个邮箱再试」。

本机已实测走通完整链路：选账号 → 同意 Gmail 全部权限 → 回跳 `http://localhost:<端口>/callback` → 换到令牌（拿到 refresh_token、邮箱 user.b@example.com）。

## 其他

- 安卓端同步版本号：versionCode 39 / versionName 1.4.34。
- 自检 511 项 0 失败；冒烟全部通过。

## 下载

- Windows：`KikiMail-1.4.34-win64.zip`（固定的最新版地址用不带版本号的 `KikiMail-win64.zip`）
- 安卓：`KikiMail-1.4.34.apk`（固定的最新版地址用不带版本号的 `KikiMail.apk`）
