# KikiMail 奇奇邮 · RS版

两版叫法：PyQt6 那个叫**普通版**，这个 Rust + Tauri 的叫**RS版**。

把奇奇邮用 Rust 重写了一遍：**Tauri 2（HTML/CSS/JS 前端 + Rust 后端）**，核心层（账号、SQLite、MIME、IMAP、SMTP、WebDAV、OAuth…）是一个可单独测试的 Rust crate，不依赖任何 Python 运行时。

跟普通版**并存**：各自一份数据库、各自一个应用名，可以同时装在一台机器上互不干扰，账号密码的加密格式（DPAPI `dpapi:<base64>`）也互通 —— 同一台机器上把一个号的密码抄过来就能直接用。

## 为什么这么选

| 方案 | 结论 |
| --- | --- |
| 纯 Rust 手写窗口（egui / iced / slint） | 能做，但邮件正文要按原版式渲染 HTML（营销邮件那套表格布局），自绘 UI 里嵌 HTML 引擎很别扭 |
| Rust + WebView（Tauri 2） | 选它。正文交给系统自带的 WebView2（Chromium 内核）渲染，界面用 HTML/CSS 写，后端全是 Rust |
| Electron | 同样思路，但要捆一个 Node + Chromium，装完几百 MB；Tauri 复用系统的 WebView2，成品单 exe 18 MB |

所以「纯 Rust」指的是**没有其它语言运行时**：业务逻辑、网络、数据库、打包产物全是 Rust；界面那一层是 HTML/CSS/JS，跟所有桌面 Web 壳一样。

## 功能

**主界面**：三栏布局（侧栏 / 列表 / 读信）+ 窗口大圆角、靠左胶囊菜单栏、底部状态栏（左边这一下干了什么，右边「全部邮箱 N 封（不含已删除）· 未读 M · 版本号」），暗黑与明亮两套主题 + 五套配色变体。

- 侧栏：13 个快捷视图（常用收件箱、所有未读、所有红旗、所有草稿、备注邮件、待办邮件、稍后处理、带附件、所有邮件、垃圾邮件、已删除邮件、最近查看、云附件）+ 标签栏 + 「所有邮箱」分组标题（可收起）+ 「展开全部账号」；账号树手风琴展开、文件夹带未读数、服务器子文件夹按层缩进
- 列表：按发件人聚合 / 按会话聚合 / 不聚合三种模式；聚合时点一行进「某人的所有邮件」二级列表，带返回、排序、批量操作条；**聚合筛选**（右键「只看这个发件人的邮件」/「按主题关键词筛选」，顶上出现可点掉的条件条）
- 读信：正文 iframe 渲染（限宽 860px、图片默认加载）、翻译（Google gtx + MyMemory 兜底，命中本地缓存）、朗读（Windows SAPI）、导出 PDF / 长图、回复 / 转发 / 星标 / 更多（备注、待办、标签、延后、归档、移动、删除）
- 列表右键：任意一行上点右键弹菜单 —— 展开这一组、标为已读/未读、加/取消星标、移动到…、归档、删除（删整组也行）、把当前邮件转成过滤规则、按这个发件人自动打标签、只看这个发件人的邮件、按主题关键词筛选、翻译、朗读、长截图、导出 PDF、导出 eml、打印、复制主题
- 侧栏账号可以拖着排顺序（也可以右键上移 / 下移），松手就存进本地设置，重启还是这个顺序
- 附件：附件条直接打开 / 另存 / **传云**（传到 WebDAV，链接可自动写进备注）/ **取回** / 压缩包**解压** / 全部传云
- 快捷键：Ctrl+N 写信、Ctrl+R 收信、Ctrl+Shift+R 全收、Ctrl+F 搜索、Ctrl+, 设置、Ctrl+L 锁定、Ctrl+Q 退出、Ctrl+Enter 快速回复、F1 快捷键说明、F5 刷新；**这 10 条都能在 设置 → 快捷键 里改**（点输入框按新组合键即记下，Backspace 恢复默认）

**收信**：IMAP（明文 / STARTTLS / 隐式 TLS），支持增量拉取（按文件夹记录 UID 水位）、规则自动执行（命中就归档 / 移动 / 标已读 / 打标签）、验证码自动识别并在右下角弹气泡（一键复制、12 秒自动收起）。**国内直连 imap.gmail.com 不通**，所以收信会走系统代理（Clash 的 HTTP 端口）的 CONNECT 隧道；代理在设置里可选，留空自动读系统代理。

**发信**：SMTP 协议层是自己写的（`smtp_wire`），不靠 lettre 建连接 —— 原因同上：lettre 的传输没法塞进已经穿好隧道的 socket。465 走隐式 TLS、587/25 走 STARTTLS，AUTH 支持 PLAIN / LOGIN / XOAUTH2，正文做 dot-stuffing。MIME 组装仍然交给 lettre（纯文本 + HTML 双份、附件挂 mixed 外层）。

**暗色阅读**：邮件自带的浅色底（白卡片、`bgcolor="#fff"`）会被重映射成透明，文字统一成阅读色、链接用强调色，**不做整页反色**（反色会把品牌色、logo 全弄脏）。长截图 / 导出 PDF 走同一套处理。

**搜索**：不带文件夹范围就是全库搜（跨账号跨文件夹），支持 `from:` / `subject:` / `has:attachment` / `is:unread` / `is:read` / `is:flagged` 语法。

**授权登录**：微软设备码流程（live.com / outlook / hotmail）。点一下给一串 8 位码，浏览器里输码同意即可，**不需要密码、不需要 client_secret、不需要本地回调服务器**；拿到的 refresh_token 存本地库，IMAP/SMTP 走 XOAUTH2。Gmail 走「应用专用密码」（Google 的 device flow 不开放 `mail.google.com` 这个受限 scope），界面上有获取说明。

**云附件（WebDAV）**：设置里填地址 / 账号 / 密码 / 二级目录，点「测试连接」会顺手把目录建好；面板里能刷新、浏览、下载（另存为对话框）、删除（二次确认）、传本地文件，顶部显示服务器给的已用 / 总容量。**自动备份**：设置里开「自动备份（传到云附件）」并定间隔与云端保留份数，后台每 10 分钟看一次，到点就把库 + 附件打成 zip 传上去，再把多出来的旧 zip 删掉（只留最近 N 份）；也能点「立刻传一次」。

**其他**：系统托盘（左键唤出、右键菜单、关闭到托盘）、窗口标题与托盘提示都带未读数、开机自启、通讯录、启动锁（PIN）、链接安全检测（本地启发式 + 可选 VirusTotal / BOCE，两级开关）、设置窗口（主题 / 配色 / 收信 / 通知 / 免打扰 / 黑白名单 / 阅读 / 写信 / 安全 / 快捷键 / 网络 / 链接安全 / WebDAV）。

## 跟普通版的口径差别

- **Gmail**：普通版能用 Google 浏览器授权（回环地址接 code，需要自己填客户端密钥）；RS 版走「应用专用密码」，界面上给了获取说明和一键打开 Google 那个页面。两者收到的信完全一样，只是登录方式不同。
- 界面语言、菜单项、对话框字段、右键菜单项都按普通版对齐；配色变体、快捷键名、状态栏口径也一致。

## 目录

```
kikimail-rs/
├── Cargo.toml                # workspace
├── crates/
│   ├── km-core/              # 核心层，纯 Rust，59 个单测
│   │   └── src/
│   │       ├── db.rs         # SQLite 读写（账号/文件夹/邮件/规则/设置/翻译缓存…）
│   │       ├── secret.rs     # 密码落库加密（Windows DPAPI，跟普通版同格式）
│   │       ├── proxyconn.rs  # 代理隧道（HTTP CONNECT），收信/发信共用
│   │       ├── imap.rs       # 收信（含 XOAUTH2、UTF-7 文件夹名）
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
└── tools/                    # 验收脚本（CDP 截图 / 取页面值）
```

## 构建

需要 Rust 1.80+ 与 WebView2 运行时（Win10/11 自带）。

```powershell
cargo build --release -p kikimail-rs
# 产物：target\release\kikimail-rs.exe（单文件，前端资源已嵌进去）
```

界面资源在 `app/` 下，**改完 HTML/CSS/JS 必须重新 build** 才会生效。

灌演示数据（不动真实账号）：

```powershell
cargo run -q -p km-cli -- seed-demo
```

单测：

```powershell
cargo test -p km-core
```

## 数据放在哪

- 数据库：`%APPDATA%\KikiMail-RS\mail.db`（SQLite，`SCHEMA_VERSION = 8`）
- 附件：`%APPDATA%\KikiMail-RS\attachments\<account_id>\<uid>\<序号>-<文件名>`
- 想换位置：设环境变量 `KIKIMAIL_RS_HOME` 指向别的目录
- 跟普通版的 `%LOCALAPPDATA%\KikiMail` 完全分开，互不影响

## 发布

仓库里的 `tools\publish.ps1` 一条命令跑完：提版本号（Cargo.toml / tauri.conf.json / 界面那行小字）→ 编译 → 打包（exe + 说明）→ 推 GitHub 与 Gitee 同一 commit → 打 tag → 两端建 Release（带版本号的正身 + 不带版本号的 latest 副本）。

```powershell
pwsh tools\publish.ps1 -Version 1.0.1 -Message "1.0.1: 修 xxx"
pwsh tools\publish.ps1 -Version 1.0.1 -Message "..." -DryRun     # 只演练
```

凭据只读用户级环境变量 `GITHUB_TOKEN` / `GITEE_USER` / `GITEE_TOKEN`，令牌不会出现在命令行、remote URL 或仓库文件里。发布完按惯例清理老 Release（GitHub 留 6 个、Gitee 留 4 个，latest 副本只挂最新那版）。

## 已知限制

- 只在 Windows 上验过（Linux/macOS 理论上能编，但导出 PDF/长图依赖本机 Edge/Chrome、朗读依赖 SAPI，得另做适配）
- **发信受出口网络限制**：很多代理节点封 SMTP 的 465/587（表现为「TLS 握手被掐断」或「连上没问候」），换节点或换成能发信的线路即可；协议层本身已实测能走到服务器认证那一步
- 规则的编辑界面目前是单条件单动作（跟普通版一致）
- Gmail 只能用应用专用密码（普通版的 Google 浏览器授权没搬过来，原因见上一节）
- 导出长图按 CSS 像素估高（clamp 700–30000），超长邮件会被截断到上限
- 桌面通知的发送者名显示为「Windows PowerShell」：exe 没走安装器注册 AppUserModelID，通知本身照常弹出，要显示成「KikiMail」得等以后做安装包装
