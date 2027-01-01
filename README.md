# KikiMail 奇奇邮（Windows）

Rust + Tauri 2 写的 Windows 邮件客户端：多账户聚合收件箱、本地过滤规则、聚合二级列表、稍后处理与待办、正文翻译与朗读、云附件（WebDAV）与自动备份。

> **版本说明（2026-12-31）**：仓库根目录这版（Rust + Tauri 2）就是**正式版**，程序名、窗口标题、托盘提示、图标统一只叫 KikiMail。
> 早期的 Python / PyQt6 版源码归档在 [`kikimail-py/`](kikimail-py/)，只作参考、**不再更新**；它的完整提交历史保留在分支 `archive-py` 上。
> Python 版**最终版 1.4.87（构建 20261231i）**的成品在这里下载：
> - GitHub：[v1.4.87](https://github.com/vuens/kikimail/releases/tag/v1.4.87) —— `KikiMail-1.4.87-win64.zip`（Windows 目录版，解开双击 `KikiMail.exe`）、`KikiMail-1.4.79.apk`（安卓端最后一次构建）
> - Gitee：[v1.4.87](https://gitee.com/vuens/kikimail/releases/tag/v1.4.87) —— `KikiMail-1.4.87-win64.zip.001` + `.002` 两个分卷，下载后合并再解压

- **后端全是 Rust**：账号、SQLite、MIME、IMAP、SMTP、WebDAV、OAuth、翻译、规则引擎都在一个可单独测试的 crate（`km-core`）里
- **界面是 HTML/CSS/JS**：正文交给系统自带的 WebView2（Chromium 内核）渲染，邮件原版式进来、原版式出来
- **成品单 exe 约 18 MB**：不捆 Node、不捆 Chromium，复用系统 WebView2（Win10/11 自带）
- **数据只在你自己手里**：库和附件都在本机，没有后端服务；账号密码用 Windows DPAPI 加密落库

![主界面（明亮）](docs/screenshots/main.png)

## 下载与安装

| 文件 | 说明 |
| --- | --- |
| `KikiMail-<版本>-win64.zip` | 解开是一个文件夹：`KikiMail.exe` + `说明.txt`，双击 exe 即用，免安装 |
| `KikiMail-win64.zip` | 与最新一版内容相同的**不带版本号**副本，标 `latest`，适合收藏固定地址 |

- 需要 WebView2 运行时（Windows 10/11 自带；Win10 早期版本可能需要装一次 Microsoft Edge WebView2 Runtime）。
- 数据目录：`%APPDATA%\KikiMail`；想换位置设环境变量 `KIKIMAIL_HOME`。
- 数据库独立，和机器上其它邮件客户端互不干扰，可以同时装多套。

## 界面预览

| 主界面（暗黑） | 聚合二级列表 |
| --- | --- |
| ![暗黑主界面](docs/screenshots/main-dark.png) | ![聚合二级列表](docs/screenshots/group.png) |

读信页标题下面第一行是常用动作（回复、转发、标为已读、稍后处理、待办、备注…、其他），后面跟一排图标钮；「其他 ▾」里是不常用的那些：

![其他菜单](docs/screenshots/other.png)

| 系统设置 | 快捷键（两列，一屏不用滚动） |
| --- | --- |
| ![系统设置](docs/screenshots/settings.png) | ![快捷键](docs/screenshots/shortcuts.png) |

![写邮件](docs/screenshots/compose.png)

## 功能

### 收信

- **IMAP**：明文 / STARTTLS / 隐式 TLS 都支持；按文件夹记 UID 水位做增量拉取，不会每轮重收一遍。
- **代理隧道**：国内直连 `imap.gmail.com` 不通，所以收信走系统代理（Clash 之类的 HTTP 端口）的 CONNECT 隧道；代理在设置里可填，留空自动读系统代理。
- **多账户**：侧栏手风琴展开，同一时间只展开一个账户；文件夹带未读数，服务器子文件夹按层缩进。
- **规则自动执行**：命中就归档 / 移动 / 标已读 / 打标签；验证码邮件自动识别并在右下角弹气泡（一键复制，12 秒自动收起）。

### 发信

- **SMTP 协议层自己写**（`smtp_wire`）：465 隐式 TLS、587/25 STARTTLS，AUTH 支持 PLAIN / LOGIN / XOAUTH2，正文做 dot-stuffing；MIME 组装交给 lettre（纯文本 + HTML 双份、附件挂 mixed 外层）。
- 发送后可撤销（延迟窗口内邮件还没连服务器），回复时自动引原文。

### 读信

- **正文 iframe 渲染**：限宽 860px，图片默认加载，远程图片可关；邮件里的脚本不跑。
- **动作条**：标题栏下面一行是 `回复 · 转发 · 标为已读 · 稍后处理▾ · 待办▾ · 备注… · 其他▾`，紧跟 `♡ · 译 · 🔊 · ☀/☾ · ▤ · PDF` 这排图标钮（说明在 tooltip 里，朗读时 🔊 变 ■，带附件时多一枚「附件 N」）；「其他 ▾」里只放标为未读、归档、移动到…、改标签、检测链接。星标就是那颗心，标上变红心，列表里标星的邮件在日期前也有一颗红心。
- **暗色阅读**：邮件自带的浅色底（白卡片、`bgcolor="#fff"`）重映射成透明，文字统一成阅读色、链接用强调色，**不做整页反色**；长截图 / 导出 PDF 走同一套处理。
- **翻译**：Google gtx + MyMemory 兜底，命中本地缓存；**朗读**走 Windows SAPI；**导出** PDF / 长图（调本机 Edge / Chrome 无头模式）。

### 聚合与列表

- 三种模式：按发件人聚合 / 按会话聚合 / 不聚合。
- 聚合时点一行进「某人的所有邮件」二级列表，带返回、排序、批量操作条。
- **聚合筛选**：右键「只看这个发件人的邮件」/「按主题关键词筛选」，顶上会出现可点掉的条件条。
- 列表右键一整套：展开这一组、标已读 / 未读、加 / 取消星标、移动到…、归档、删除（删整组也行）、转成过滤规则、按这个发件人自动打标签、只看这个发件人、翻译、朗读、长截图、导出 PDF / eml、打印、复制主题。

### 侧栏与视图

13 个快捷视图（常用收件箱、所有未读、所有红旗、所有草稿、备注邮件、待办邮件、稍后处理、带附件、所有邮件、垃圾邮件、已删除邮件、最近查看、云附件）+ 标签栏 +「所有邮箱」分组（可收起）+「展开全部账号」；账号可以拖着排顺序，松手就存进本机设置。

### 搜索

不带文件夹范围就是全库搜（跨账号跨文件夹），支持 `from:` / `subject:` / `has:attachment` / `is:unread` / `is:read` / `is:flagged` 语法。

### 云附件与备份（WebDAV）

- 设置里填地址 / 账号 / 密码 / 二级目录，点「测试连接」顺手把目录建好；面板里能刷新、浏览、下载（另存为）、删除（二次确认）、传本地文件，顶部显示服务器给的已用 / 总容量。
- 附件条支持直接打开 / 另存 / **传云**（链接可自动写进备注）/ **取回** / 压缩包**解压** / 全部传云。
- **自动备份**：开「自动备份（传到云附件）」并定间隔与云端保留份数，后台每 10 分钟看一次，到点把库 + 附件打成 zip 传上去，再删掉多出来的旧包（只留最近 N 份）；也能点「立刻传一次」。

### 其它

- **授权登录**：微软设备码流程（live.com / outlook / hotmail）。点一下给一串 8 位码，浏览器里输码同意即可，**不需要密码、不需要 client_secret、不需要本地回调服务器**；refresh_token 存本地库，IMAP / SMTP 走 XOAUTH2。Gmail 走「应用专用密码」（Google 的设备码流程不开放 `mail.google.com` 这个受限 scope），界面上有获取说明和一键打开按钮。
- **系统托盘**：左键唤出、右键菜单、关闭到托盘；窗口标题与托盘提示都带未读数。
- **启动锁**：可设 PIN，启动时要求输入。
- **链接安全检测**：本地启发式 + 可选 VirusTotal / BOCE，两级开关。
- **通讯录**、**开机自启**、**免打扰时段**、**黑白名单**、**通知细分**都在设置里。
- **设置窗口**：常规 / 窗口与外观 / 通知 / 快捷键 / 安全 / 云与同步（主题、配色变体、收信、免打扰、黑白名单、阅读、写信、安全、快捷键、网络、链接安全、WebDAV）。

## 快捷键

`Ctrl+N` 写信 · `Ctrl+R` 收信 · `Ctrl+Shift+R` 全部收取 · `Ctrl+F` 搜索 · `Ctrl+,` 设置 · `Ctrl+L` 立即锁定 · `Ctrl+Q` 退出 · `Ctrl+Enter` 快速回复 · `Ctrl+Shift+D` 切亮 / 暗 · `F1` 快捷键说明 · `F5` 刷新 · `J` / `K` 下一封 / 上一封 · `S` 加 / 取消星标 · `Ctrl+U` 标为未读 · `E` 归档 · `Del` 删除

全部快捷键都能在「设置 → 快捷键」里改：两列排布、一屏放得下不用滚动，点输入框按新组合即记下，Backspace / Delete 恢复默认。

## 实现要点

| 方案 | 结论 |
| --- | --- |
| 纯 Rust 自绘窗口（egui / iced / slint） | 能做，但正文要按原版式渲染 HTML（营销邮件那套表格布局），自绘 UI 里嵌 HTML 引擎很别扭 |
| Rust + WebView（Tauri 2） | 选它。正文交给系统 WebView2 渲染，界面用 HTML/CSS 写，后端全是 Rust |
| Electron | 同样思路，但要捆一个 Node + Chromium，装完几百 MB；Tauri 复用系统 WebView2，成品单 exe 18 MB |

- **IMAP 问候语**：有的服务器（微软 Exchange IMAP）把 `* OK … ready` 和 `+ ` 续行塞在同一个 TLS 记录里，不先读完问候语就发 `AUTHENTICATE XOAUTH2` 会解析错乱、连接被关。所以建好 TLS 后先逐字节读到换行、校验 `*` 开头，再把连接交给 IMAP 客户端。
- **代理优先**：所有网络调用（IMAP / SMTP / WebDAV / 翻译 / OAuth）都先走设置里的代理，失败再直连；本机和内网地址自动绕过代理。
- **前端资源编译期嵌入**：`app/` 下的 HTML / CSS / JS 由 `tauri::generate_context!` 打进 exe，改完必须重新 build 才生效。

## 构建

需要 Rust 1.80+ 与 WebView2 运行时。

```powershell
cargo build --release -p kikimail-rs
# 产物：target\release\KikiMail.exe（单文件，前端资源已嵌进去）
```

灌演示数据（不动真实账号，写进 `%APPDATA%\KikiMail` 或 `KIKIMAIL_HOME` 指向的库）：

```powershell
cargo run -q -p km-cli -- seed-demo
```

单测：

```powershell
cargo test -p km-core
```

## 发布

`tools\publish.ps1` 一条命令跑完：提版本号（`Cargo.toml` / `tauri.conf.json` / 界面那行小字）→ 编译 → 打包（exe + 说明）→ 推 GitHub 与 Gitee 同一 commit → 打 tag → 两端建 Release（带版本号的正身 + 不带版本号的 latest 副本）。

```powershell
pwsh tools\publish.ps1 -Version 1.4.0 -Message "1.4.0: 正式版转正" 
pwsh tools\publish.ps1 -Version 1.4.1 -Message "..." -DryRun     # 只演练
```

凭据只读用户级环境变量 `GITHUB_TOKEN` / `GITEE_USER` / `GITEE_TOKEN`，令牌不会出现在命令行、remote URL 或仓库文件里。发布完按惯例清理老 Release（GitHub 留 6 个、Gitee 留 4 个，latest 副本只挂最新那版）。

## 数据放在哪

- 数据库：`%APPDATA%\KikiMail\mail.db`（SQLite）
- 附件：`%APPDATA%\KikiMail\attachments\<account_id>\<uid>\<序号>-<文件名>`
- 换位置：设环境变量 `KIKIMAIL_HOME` 指向别的目录

## 目录

```
kikimail/                    # 仓库根 = 正式版（Rust + Tauri 2）
├── Cargo.toml                # workspace
├── kikimail-py/              # 旧 Python / PyQt6 版源码（已归档，不再更新）
│   ├── kikimail/             # PyQt6 界面与逻辑
│   ├── android/              # 纯 Java 安卓端
│   └── tools/                # 打包、冒烟脚本
├── crates/
│   ├── km-core/              # 核心层，纯 Rust，59 个单测
│   │   └── src/
│   │       ├── db.rs         # SQLite 读写（账号/文件夹/邮件/规则/设置/翻译缓存…）
│   │       ├── secret.rs     # 密码落库加密（Windows DPAPI）
│   │       ├── proxyconn.rs  # 代理隧道（HTTP CONNECT），收信/发信共用
│   │       ├── imap.rs       # 收信（含 XOAUTH2、UTF-7 文件夹名、问候语预读）
│   │       ├── smtp.rs       # 组信（lettre）
│   │       ├── smtp_wire.rs  # SMTP 协议层，走代理隧道投递
│   │       ├── mime.rs       # 解析、附件、正文转文本
│   │       ├── sync.rs       # 增量同步 + 规则执行
│   │       ├── webdav.rs     # 云附件客户端（本机/内网地址自动绕过代理）
│   │       ├── oauth.rs      # 微软设备码 + token 刷新
│   │       ├── translate.rs  # 翻译
│   │       ├── darkmail.rs   # 暗色正文重映射（浅底透明 + 深底保留）
│   │       ├── render.rs     # 导出 PDF / 长图（调 Edge/Chrome 无头模式）
│   │       ├── tts.rs        # 朗读
│   │       ├── rules.rs      # 规则引擎
│   │       ├── codes.rs      # 验证码提取
│   │       └── urlsafe.rs    # 链接安全
│   └── km-cli/               # 命令行：seed-demo 灌演示数据
├── app/
│   ├── index.html            # 界面骨架
│   ├── assets/{app.js,style.css}
│   └── src-tauri/            # Tauri 壳与 51 个命令
├── docs/screenshots/         # README 用的界面截图
└── tools/                    # 验收脚本（离屏启动 / CDP 截图 / 发布）
```

## 已知限制

- 只在 Windows 上验过：Linux / macOS 理论上能编，但导出 PDF / 长图依赖本机 Edge / Chrome、朗读依赖 SAPI，得另做适配。
- **发信受出口网络限制**：很多代理节点封 SMTP 的 465 / 587（表现为 TLS 握手被掐断或连上没问候），换节点或换能发信的线路即可；协议层本身已实测能走到服务器认证那一步。
- 规则的编辑界面目前是单条件单动作。
- Gmail 只能用应用专用密码（原因见「授权登录」）。
- 导出长图按 CSS 像素估高（clamp 700–30000），超长邮件会被截断到上限。
- 桌面通知的发送者名显示为「Windows PowerShell」：exe 没走安装器注册 AppUserModelID，通知本身照常弹出，要显示成「KikiMail」得以后做安装包装。
