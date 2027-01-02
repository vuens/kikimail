# 奇奇邮 KikiMail

把 Gmail、Outlook / Live、QQ、163、126、iCloud 等常见邮箱收进一个窗口：多账户聚合收件箱、常用账户快收（IMAP IDLE 即时收信）、本地过滤规则、稍后处理与待办、正文翻译与朗读。Windows 桌面版是 Rust + Tauri 2，安卓版是纯 Java，两个端都用 SQLite，表结构一致。

`版本 1.5.2` · `Windows 10/11` · `Android 8.0+` · `Tauri 2 + 纯 Rust` · `本地优先，无后端`

![主界面](docs/screenshots/main.png)

## 目录

- [这是什么](#这是什么)
- [下载与安装](#下载与安装)
- [更新记录](#更新记录)
- [界面预览](#界面预览)
- [桌面版功能](#桌面版功能)
- [安卓版](#安卓版)
- [快捷键](#快捷键)
- [数据放在哪](#数据放在哪)
- [从源码构建](#从源码构建)
- [实现要点](#实现要点)
- [发布](#发布)
- [目录结构](#目录结构)
- [已知限制](#已知限制)

## 这是什么

- **后端全是 Rust**：账号、SQLite、MIME、IMAP、SMTP、WebDAV、OAuth、翻译、规则引擎都在可单独测试的 `km-core` 里（68 个单测）。
- **界面是 HTML/CSS/JS**：正文交给系统自带的 WebView2 渲染，邮件原版式进来、原版式出去；前端资源在编译期嵌进 exe。
- **成品单 exe 约 24 MB**：不捆 Node、不捆 Chromium，复用 Win10/11 自带的 WebView2；命令层 120 个 Tauri 命令。
- **数据只在你自己手里**：库和附件都在本机，没有后端服务；账号密码用 Windows DPAPI 加密落库。
- **安卓端不依赖 Gradle**：一个 `build.ps1` 走完 aapt2 → javac → d8 → apksigner，只要 JDK 17 + Android SDK build-tools 34。

## 下载与安装

| 文件 | 说明 |
| --- | --- |
| `KikiMail-<版本>-win64.zip` | Windows 目录版，解开是 `KikiMail.exe` + `说明.txt`，双击即用、免安装 |
| `KikiMail-win64.zip` | 与最新一版内容相同的**不带版本号**副本（latest），适合收藏固定地址 |
| `KikiMail-<版本>.apk` | 安卓安装包，最低 Android 8.0（API 26） |
| `KikiMail.apk` | 安卓 latest 副本，同上 |

- Windows 需要 WebView2 运行时（Win10/11 自带；Win10 早期版本装一次 Microsoft Edge WebView2 Runtime）。
- 安卓装 APK 需允许「安装未知来源应用」，或 `adb install -r KikiMail-<版本>.apk`。
- 数据目录：Windows 在 exe 同级的 `data\`（绿色版，db/attachments/logs/backups/cache 分开；想换位置设环境变量 `KIKIMAIL_HOME`，写不进去的安装位置自动退回 `%APPDATA%\KikiMail`）；安卓在应用私有目录，卸载即清。
- 库独立，和机器上其它邮件客户端互不干扰，可以同时装多套。

存档：Python / PyQt6 版的最终版本 **1.4.87** 永久保留在 `v1.4.87`（见 `.prune-keep`），源码收在 [`kikimail-py/`](kikimail-py/)，不再更新。

## 更新记录

### 1.5.2（2027-01-02）

- **换新图标**：珊瑚红底白信封。exe、任务栏、窗口、托盘、侧栏 logo、各对话框标题栏、右下角新邮件卡、安卓 launcher 全部一起换；界面里只内嵌一份 `--kmico` 变量，以后换图标不会再漏某处。
- **附件按类型显示图标**：PDF、Word、Excel、PPT、压缩包、图片等 180 多种扩展名各有图标，白底圆角 26px，深色主题下也看得清。
- **修「获取」抓到附件却不显示**：抓完把「有附件」标记写回库，附件条立刻出来，不用再重新打开邮件。
- **聚合一组可挂多个关键词**：组头显示组名，角标按组合并后的全量算，不再只数已加载的那一页。
- **「并进已有聚合…」改多列网格 + 搜索**：组多了也不用一列往下拉。
- **新邮件卡只列这一轮真收到的信**：原来一封新邮件也会列出三行。
- **同一个账户的两个垃圾邮件夹合并成一行**：163 这类服务器上同时有 `&V4NXPpCuTvY-` 和 `Junk` 时，侧栏不再出现两个「垃圾邮件」。
- **侧栏顶部 logo 和名字排成一行**：图形 34px、文字 22px，两者中心线对齐、中间只留 2px，名字左边缘贴住图形；整块仍可以拖动窗口。
- **「译」改用豆包翻译**：设置 → 翻译 里填火山方舟 API Key 和模型，读信页翻译走豆包，长邮件不再大段漏翻；没填 Key 才退回免费通道，且开头几段连着失败就直接停手、说明原因，不会白等四五十段。
- **翻译链路加固**：翻完检查这一段的译文是不是真的换了语言——目标语言的字占比太低、或者原文照抄回来，就判这一段失败换下一家；一整段太长（德语长句那种）自动对半切开重译，最多递归四层；自建服务握手超时放宽到 40 秒（实测 3.6~12 秒才回，原来的 10 秒会把好通道判成失败）。失败的段只往 `data\logs\translate.log` 记长度和原因，不记正文。
- **通道测速与「最快通道」**：设置 → 翻译 里点「测一下各通道速度」，每个通道发一句短文计时（毫秒），最快的那条打 ★；翻译通道选「最快通道（按测速结果挑）」就照测速结果从上往下试。可勾「每 N 分钟自动测速」，到点后台重测并把 ★ 挪到最快那条。
- **长邮件多线程翻译**：分段后自建通道并发 2、免费通道并发 4，段与段之间不排队，一封五千字的德文通知三秒出头翻完。
- **自建服务地址和 Key 留好位置**：设置 → 翻译 里有「自建地址」「自建 Key」两栏，接口按 LibreTranslate / Workers 那套填（`POST /translate`，Key 走 `X-API-Key` 头，也支持 `GET /translate?text=…&key=…`）；只填域名也能用，程序自己补 `/translate`，自动模式下自建排最前、其次豆包、最后才是免费通道。请求上还做了几件事：源语言自己判（中/日/韩/俄/阿，其余按英/德/法/西/意/荷的虚词判断），不再发 `auto` 这种会被服务端回 400 的值；源和目标撞同一门语言就直接返回原文、不发请求；报错只说「超时 / 连不上 / Key 不对」这类人话。
- **密钥和私有地址都不在界面回显**：自建地址、自建 Key、豆包 Key、VirusTotal、BOCE、WebDAV 密码这些项，占位提示一律是通用样例（`https://你的域名/translate`、`X-API-Key，留空＝不带头`），不回显你填过的值和明文，截图或别人用这台机器都看不到；Key 只放请求头 `X-API-Key`，不拼进 URL，免得进日志和代理记录。
- **免费通道排了一圈**：微软 Edge（国内最稳，首选）、必应、火山翻译、Yandex、谷歌、MyMemory，外加 LibreTranslate / Mozhi 公共实例；实测不通的那些（有道、腾讯交互翻译、百度 transapi、DeepL 免费版）不进候选，省得每次白等。
- **验证码卡改成系统右下角的独立小窗**：识别到验证码就单开一个 330×156 的无边框小窗贴在桌面右下角，主窗口最小化或被挡住也照样看得见；12 秒自动收起，鼠标压上去就一直留着，点「复制验证码」直接进剪贴板，点「看这封邮件」把主窗口叫到前面并打开那封。
- **设置页翻译独立成 tab、常规页改两列**：短项一行两列、长说明整行，一屏放完不再出滚动条。
- **翻译提示挪到状态栏**：翻译结果、收取汇总这类长提示统一放在底部，列表标题行只留标题。

## 界面预览

主界面默认两栏——左侧栏 + 邮件列表；点开一封才向右展开阅读栏。

| 主界面（亮） | 主界面（暗） |
| --- | --- |
| ![主界面](docs/screenshots/main.png) | ![暗黑主界面](docs/screenshots/main-dark.png) |

聚合模式下点一行进「某人的所有邮件」二级列表，带返回、排序、批量操作条：

![聚合二级列表](docs/screenshots/group.png)

读信：标题下面第一行是常用动作（回复、转发、标为已读、稍后处理、待办、备注…、其他），紧跟一排图标钮（加星、翻译、朗读、正文暗色、长图、PDF、附件 N）：

![读信三栏](docs/screenshots/reader.png)

| 系统设置 | 快捷键（两列，一屏不用滚动） |
| --- | --- |
| ![系统设置](docs/screenshots/settings.png) | ![快捷键](docs/screenshots/shortcuts.png) |

设置 → 翻译：通道、自建地址 / Key、豆包 Key 与模型、自动测速、测速结果排成两列，一屏放完不出滚动条（截图里的地址与 Key 是占位样例）：

![翻译设置](docs/screenshots/settings-trans.png)

验证码识别后不是画在软件窗口里，而是单独贴在**系统桌面右下角**，主窗口缩着、被别的窗口挡住都能看见：

![验证码桌面卡](docs/screenshots/codepop.png)

| 写邮件 | 关于 |
| --- | --- |
| ![写邮件](docs/screenshots/compose.png) | ![关于](docs/screenshots/about.png) |

## 桌面版功能

### 收信

- **IMAP**：明文 / STARTTLS / 隐式 TLS 都支持；按文件夹记 UID 水位做增量拉取，不会每轮重收一遍。
- **代理隧道**：国内直连 `imap.gmail.com` 不通，收信走系统代理（Clash 之类 HTTP 端口）的 CONNECT 隧道；代理在设置里可填，留空自动读系统代理。
- **多账户**：侧栏手风琴展开，同一时间只展开一个账户；文件夹带未读数，服务器子文件夹按层缩进。
- **常用账户 ★**：侧栏账户行尾点 ★，该账户就进「常用收件箱」；★ 只在本地记，不影响服务器。
- **常用收件箱单独间隔**（1.5.0 新增）：设置 → 常规 → 「常用收件箱间隔」，默认 30 秒，只收 ★ 账户的收件箱，比整轮短得多，新信更快看到；写空即跟随普通间隔。
- **IMAP IDLE 即时收信**（1.5.0 新增）：勾上「常用收件箱挂 IMAP IDLE 长连接」后，服务器有新信就推过来，不用等轮询（Gmail 实测 20~50 秒到）。常用收件箱仍每 5 分钟兜底收一次，断线自动重连并补收；服务器不支持 IDLE 会自动退回轮询。
- **规则自动执行**：命中就归档 / 移动 / 标已读 / 打标签；验证码邮件自动识别，在**系统桌面右下角**开一张独立小卡（一键复制，12 秒自动收起，鼠标压着不收）。

### 发信

- **SMTP 协议层自己写**（`smtp_wire`）：465 隐式 TLS、587/25 STARTTLS，AUTH 支持 PLAIN / LOGIN / XOAUTH2，正文做 dot-stuffing；MIME 组装交给 lettre（纯文本 + HTML 双份、附件挂 mixed 外层）。
- 发送后可撤销（延迟窗口内邮件还没连服务器），回复时自动引原文。

### 读信

- **正文 iframe 渲染**：限宽 860px，图片默认加载，远程图片可关；邮件里的脚本不跑。
- **动作条**：`回复 · 转发 · 标为已读 · 稍后处理▾ · 待办▾ · 备注… · 其他▾`，紧跟 `♡ · 译 · 🔊 · ☀/☾ · ▤ · PDF` 这排图标钮（说明在 tooltip 里，朗读时 🔊 变 ■，带附件时多一枚「附件 N」）；「其他 ▾」里只放标为未读、归档、移动到…、改标签、检测链接。
- **暗色阅读**：邮件自带的浅色底（白卡片、`bgcolor="#fff"`）重映射成透明，文字统一成阅读色、链接用强调色，**不做整页反色**；长截图 / 导出 PDF 走同一套处理。
- **翻译**（详见下面的「翻译」一节）、**朗读**走 Windows SAPI、**导出** PDF / 长图（调本机 Edge / Chrome 无头模式）。

### 翻译

读信页点「译」，整封按段落切开逐段翻，翻完拼回原位；命中的译文进本地缓存，同一封再点就是秒出。

- **通道按顺序挑**：`自建 → 豆包（火山方舟）→ 免费通道`。「自动」就是这个顺序；也可以锁死只用某一家，或选「最快通道」按测速结果从上往下试。某一家失败会被冷却一段时间，不会一段一段全砸在同一个坏通道上。
- **自建服务**：填地址和 Key 即可，接口与 LibreTranslate 兼容（`POST /translate`，JSON `text` / `source_lang` / `target_lang`，Key 走 `X-API-Key`；也支持 `GET /translate?text=…&key=…`），`GET /languages` 能列语言码的也认。只填域名会自动补 `/translate`。
- **免费通道**：微软 Edge、必应、火山、Yandex、谷歌、MyMemory、LibreTranslate / Mozhi 公共实例，按可用性排；实测不通的直接跳过。
- **判「没翻成」再换一家**：目标语言的字占比太低、或译文基本等于原文，就判这段失败；火山对德语这种「成功但原样返回」的情况就是这么拦下来的。
- **长段自动切半**：一段译不完整就递归对半切开重译（最多四层），德文那种几句一个从句的长段落被拆开之后就能翻全；去掉 URL、邮箱、引号里的按钮名再判完整性，避免把「本该保留原文」的型号当成没翻。
- **并发**：分段之后自建通道并发 2、免费通道并发 4；一封 5000 字的德文通知 24 段，3 秒出头翻完。
- **测速**：设置 → 翻译 里点「测一下各通道速度」，每个通道发一句短文计时，最快的打 ★；可勾「每 N 分钟自动测速」，后台到点重测并把 ★ 挪到最快那条。
- **不上报任何东西**：失败的段只往 `data\logs\translate.log` 记长度和原因，不记正文；地址和 Key 只在请求头和内存里，不进界面、不进日志。

### 列表与聚合

- 三种模式：按发件人聚合 / 按会话聚合 / 不聚合。
- 聚合时点一行进「某人的所有邮件」二级列表，带返回、排序、批量操作条。
- **聚合筛选**：右键「只看这个发件人的邮件」/「按主题关键词筛选」，顶上会出现可点掉的条件条。
- 列表右键一整套：展开这一组、标已读 / 未读、加 / 取消星标、移动到…、归档、删除（删整组也行）、转成过滤规则、按这个发件人自动打标签、只看这个发件人、翻译、朗读、长截图、导出 PDF / eml、打印、复制主题。
- **不默认选中**（1.5.0 新增）：点开收件箱只显示列表，不会自动选中第一封，避免一进来就被标成已读；要读哪封自己点。

### 侧栏、视图与常用收件箱

13 个快捷视图（常用收件箱、所有未读、所有红旗、所有草稿、备注邮件、待办邮件、稍后处理、带附件、所有邮件、垃圾邮件、已删除邮件、最近查看、云附件）+ 标签栏 +「所有邮箱」分组（可收起）+「展开全部账号」；账号可以拖着排顺序，松手就存进本机设置。

**打开就停在「常用收件箱」**（1.5.0 新增）：只要有任意账户被标了 ★，启动后直接落在常用收件箱视图，而不是第一个账户的收件箱；一个 ★ 都没有时退回第一个账户的收件箱。

### 搜索

不带文件夹范围就是全库搜（跨账号跨文件夹），支持 `from:` / `subject:` / `has:attachment` / `is:unread` / `is:read` / `is:flagged` 语法。

### 窗口与布局（1.5.0 新增）

- **默认居中**：窗口按所在显示器的工作区（物理像素）计算位置，启动就在屏幕正中，不再偏左上。
- **右栏向右展开**：默认两栏，点开邮件才展开阅读栏；展开是窗口整体向右变宽、列表宽度不变，并且整体仍保持屏幕居中，不会飘走。
- **默认栏宽**：列表栏 1000、阅读栏 1280、侧栏 262（物理像素口径，随 DPI 换算，高 DPI 下视觉大小一致）；列表 hover 时显示完整标题。
- **分隔线可拖**：侧栏与列表之间、列表与阅读栏之间都能拖，宽度记在本机。
- **恢复默认窗口布局**：设置 → 窗口与外观 → 恢复默认窗口布局，把栏宽、阅读栏开合、侧栏开合、窗口高度（900）和屏幕居中一次归位，拖乱了随时能回到默认。

### 通知

- 只有**收件箱**里的新邮件才弹气泡（1.5.0 收口）：垃圾邮件、已删除邮件、自己移动进去的不再提醒。
- 通知细分、免打扰时段、黑白名单都在设置里；标题与托盘提示都带未读数。

### 云附件与备份（WebDAV）

- 设置里填地址 / 账号 / 密码 / 二级目录，点「测试连接」顺手把目录建好；面板里能刷新、浏览、下载（另存为）、删除（二次确认）、传本地文件，顶部显示服务器给的已用 / 总容量。
- 附件条支持直接打开 / 另存 / **传云**（链接可自动写进备注）/ **取回** / 压缩包**解压** / 全部传云。
- **自动备份**：开「自动备份（传到云附件）」并定间隔与云端保留份数，后台每 10 分钟看一次，到点把库 + 附件打成 zip 传上去，再删掉多出来的旧包（只留最近 N 份）；也能点「立刻传一次」。

### 其它

- **授权登录**：微软设备码流程（live.com / outlook / hotmail）。点一下给一串 8 位码，浏览器里输码同意即可，**不需要密码、不需要 client_secret、不需要本地回调服务器**；refresh_token 存本地库，IMAP / SMTP 走 XOAUTH2。Gmail 走「应用专用密码」（Google 的设备码流程不开放 `mail.google.com` 这个受限 scope），界面上有获取说明和一键打开按钮。
- **系统托盘**：左键唤出、右键菜单、关闭到托盘。
- **启动锁**：可设 PIN，启动时要求输入。
- **链接安全检测**：本地启发式 + 可选 VirusTotal / BOCE，两级开关。
- **通讯录**、**开机自启**、**免打扰时段**、**黑白名单**、**通知细分**都在设置里。
- **设置窗口**：常规 / 窗口与外观 / 通知 / 快捷键 / 安全 / 云与同步（主题、配色变体、收信、免打扰、黑白名单、阅读、写信、安全、快捷键、网络、链接安全、WebDAV）。

## 安卓版

同一个库的安卓端：纯 Java + 自绘 UI + SQLite（表结构与桌面一致），最低 Android 8.0（API 26，`minSdk 26` / `targetSdk 34`），包名 `com.kikimail.app`。

1.5.0 对齐桌面端的部分：

- **打开默认在常用收件箱**：顶部第一个 chip 就是「常用收件箱」，只聚合 ★ 账户的收件箱；一个 ★ 都没设时 chip 显示「常用收件箱（未设 ★）」，状态栏提示去「账户」页点 ☆ 设常用。
- **账户行尾 ★ / ☆**：在「账户」页每行右侧点一下即切换常用，长按删除账户时顺带清掉它的 ★。
- **常用收件箱单独间隔**：设置里「常用收件箱收取间隔」可选 15 / 30 / 60 分钟（Android JobScheduler 的最小周期是 15 分钟，后台按时间戳控制快收频率）。
- **通知只算收件箱新增**：后台同时做「★ 账户快收」与「全账户整轮」，但只有收件箱里有新增才响铃 / 弹通知，垃圾与已删除不算。

其它既有能力：多账户收发信（IMAP / SMTP / OAuth）、聚合 chip（全部 / 收件箱 / 未读 / 星标 / 附件 / 单账户）、`from:` `subject:` `has:attachment` `is:unread` 搜索语法、长按列表项标已读 / 加星 / 删除、写邮件带「撤销发送」倒计时、明亮 / 暗黑 / 跟随系统。

## 快捷键

| 动作 | 默认键 | 动作 | 默认键 |
| --- | --- | --- | --- |
| 写信 | `Ctrl+N` | 收取全部邮件 | `F5` |
| 回复 | `Ctrl+R` | 立即收取 | `F5` |
| 回复全部 | `Ctrl+Shift+R` | 刷新列表 | `F9` |
| 转发 | `Ctrl+Shift+F` | 系统设置 | `Ctrl+,` |
| 标为未读 | `Ctrl+U` | 立即锁定 | `Ctrl+L` |
| 添加 / 取消星标 | `S` | 附件中心 | `Ctrl+Shift+A` |
| 归档 | `E` | 搜索 | `Ctrl+F` |
| 删除 | `Del` | 切亮 / 暗 | `Ctrl+Shift+D` |
| 下一封 | `J` | 快捷键与搜索语法 | `F1` |
| 上一封 | `K` | 退出程序 | `Ctrl+Q` |
| 快速回复发送 | `Ctrl+Enter` | | |

全部快捷键都能在「设置 → 快捷键」里改：两列排布、一屏放得下不用滚动，点输入框按新组合即记下，Backspace 恢复默认。

## 数据放在哪

绿色版就地存：数据全在 **exe 同级的 `data\`** 目录里，整个文件夹拷走就搬走了，按用途分好类：

```
KikiMail.exe
data\
  db\            mail.db（SQLite，WAL，mail.db-wal / mail.db-shm 一起）
  attachments\   <account_id>\<uid>\<序号>-<文件名>，网页里抓的另存 fetched\<message_id>\
  logs\          idle_debug.log、push_seen.log、pagegrab.log、migrate.log、translate.log（只记失败段长度与原因，不记正文）
  backups\       本地导出的备份 zip（默认就往这儿放）
  cache\         pagegrab\ 等抓附件用的临时浏览器数据，随便删
  todo\          待办邮件导出的附件
```

- 换位置：设环境变量 `KIKIMAIL_HOME` 指向别的目录（优先级最高）
- 装进 Program Files 这类写不进去的地方时，自动退回 `%APPDATA%\KikiMail`，结构一样
- 老版本的数据堆在 `%APPDATA%\KikiMail` 根上，第一次以新版启动会自动复制进 `data\` 并把库里附件的绝对路径整体改写（源目录原样留着，不删）
- 程序目录被整体挪走或改名，启动时会按 `attachments\...` 的相对位置把失效的附件路径自动改回来
- 密码：Windows 用 DPAPI 加密后落库；安卓用 AES + 设备标识派生密钥，都不明文存

## 从源码构建

### 桌面（Windows）

需要 Rust 1.80+ 与 WebView2 运行时。

```powershell
cargo build --release -p kikimail-rs
# 产物：target\release\KikiMail.exe（单文件，前端资源已嵌进去）
```

改 `app/` 下的 HTML / CSS / JS 后必须重新 build 才生效（`tauri::generate_context!` 在编译期嵌入资源）。

灌演示数据（不动真实账号，写进 `KIKIMAIL_HOME` 指向的库；不设就用 `%APPDATA%\KikiMail`，命令行工具不走便携目录）：

```powershell
cargo run -q -p km-cli -- seed-demo
```

单测：

```powershell
cargo test -p km-core     # 68 个
```

### 安卓

不用 Gradle，只要 JDK 17（含 javac / keytool）+ Android SDK（`platforms;android-34`、`build-tools;34.0.0`）：

```powershell
cd kikimail-py\android
pwsh -File build.ps1                                    # 自动找 JAVA_HOME / ANDROID_SDK_ROOT
pwsh -File build.ps1 -JavaHome <JDK17目录> -SdkRoot <Android SDK目录>
pwsh -File build.ps1 -VersionName 1.5.0 -VersionCode 74 # 指定版本
```

流程：aapt2 编译资源 → aapt2 link 生成 R.java → javac → d8 转 dex → 塞进 APK → zipalign → apksigner 签名，产物在 `android\dist\KikiMail-<版本>.apk`。首次构建会生成调试密钥（已 gitignore），换机器会换签名，升级安装需先卸载。

协议层可以在桌面上自测（起本地假 IMAP / SMTP 服务器跑真实收信发信）：

```powershell
cd kikimail-py\android
javac -encoding UTF-8 -cp <json.jar> -d build\coretest `
  app\src\com\kikimail\app\{Mime,Imap,Smtp,Query,OAuthCore,RulePackCore}.java test\CoreTest.java
java -cp "build\coretest;<json.jar>" com.kikimail.app.CoreTest
```

## 实现要点

| 方案 | 结论 |
| --- | --- |
| 纯 Rust 自绘窗口（egui / iced / slint） | 能做，但正文要按原版式渲染 HTML（营销邮件那套表格布局），自绘 UI 里嵌 HTML 引擎很别扭 |
| Rust + WebView（Tauri 2） | 选它。正文交给系统 WebView2 渲染，界面用 HTML/CSS 写，后端全是 Rust |
| Electron | 同样思路，但要捆一个 Node + Chromium，装完几百 MB；Tauri 复用系统 WebView2，成品单 exe 24 MB |

- **IMAP 问候语**：有的服务器（微软 Exchange IMAP）把 `* OK … ready` 和 `+ ` 续行塞在同一个 TLS 记录里，不先读完问候语就发 `AUTHENTICATE XOAUTH2` 会解析错乱、连接被关。所以建好 TLS 后先逐字节读到换行、校验 `*` 开头，再把连接交给 IMAP 客户端。
- **代理优先**：所有网络调用（IMAP / SMTP / WebDAV / 翻译 / OAuth）都先走设置里的代理，失败再直连；本机和内网地址自动绕过代理。
- **窗口居中按物理像素算**：WebView2 里 `screen.availWidth/Height` 给的是 CSS 逻辑像素（高 DPI 缩放下和真实工作区差很多），所以居中改用 Win32 `MonitorFromWindow` + `GetMonitorInfoW` 取显示器工作区（物理像素），再按 CSS×DPR 换算定位。
- **前端资源编译期嵌入**：`app/` 下的 HTML / CSS / JS 由 `tauri::generate_context!` 打进 exe，改完必须重新 build 才生效。

## 发布

桌面 + 安卓一条命令跑完：提版本号（`Cargo.toml` / `tauri.conf.json`）→ 编译 → 打包（exe + 说明，另收 `kikimail-py\android\dist\KikiMail-<版本>.apk`）→ 推 GitHub 与 Gitee 同一 commit → 打 tag → 两端建 Release（带版本号的正身 + `latest` 副本）。

```powershell
pwsh tools\publish.ps1 -Version 1.5.0 -Message "1.5.0: ..."
pwsh tools\publish.ps1 -Version 1.5.0 -Message "..." -DryRun   # 只演练
```

凭据只读用户级环境变量 `GITHUB_TOKEN` / `GITEE_USER` / `GITEE_TOKEN`，令牌不会出现在命令行、remote URL 或仓库文件里；发布完核对两端 HEAD sha 相等。

Release 保留策略：

- GitHub 留最近 6 个，Gitee 留「最新 1 + 老版本 3」= 4 个（Gitee 附件配额 1 GB，单文件超 90 MB 自动切分卷）。
- `latest` 副本（`KikiMail-win64.zip` / `KikiMail.apk`）只挂最新那版，老版本的摘掉。
- 仓库根 `.prune-keep` 一行一个 tag 钉住永久保留的版本（不计入保留名额），目前钉的是 Python 版最终版 `v1.4.87`。
- 清理用 `prune-releases.ps1 -Keep 6 -GiteeKeep 4`（先 `-DryRun` 看清单再真删）。

## 目录结构

```
kikimail/                    # 仓库根 = 桌面正式版（Rust + Tauri 2）
├── Cargo.toml                # workspace（版本号在这里）
├── README.md
├── .prune-keep               # Release 永久保留白名单
├── kikimail-py/              # 旧 Python / PyQt6 版源码（已归档，不再更新）
│   ├── kikimail/             # PyQt6 界面与逻辑
│   ├── android/              # 安卓端（纯 Java + build.ps1）
│   └── tools/                # 旧版打包、冒烟脚本
├── crates/
│   ├── km-core/              # 核心层，纯 Rust，68 个单测
│   │   └── src/
│   │       ├── db.rs         # SQLite 读写（账号/文件夹/邮件/规则/设置/翻译缓存…）
│   │       ├── secret.rs     # 密码落库加密（Windows DPAPI）
│   │       ├── proxyconn.rs  # 代理隧道（HTTP CONNECT），收信/发信共用
│   │       ├── imap.rs       # 收信（含 XOAUTH2、UTF-7 文件夹名、问候语预读、IDLE）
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
│   ├── toast.html            # 右下角新邮件气泡
│   ├── codepop.html          # 右下角验证码小卡（独立窗口）
│   ├── assets/{app.js,style.css}
│   └── src-tauri/            # Tauri 壳（120 个命令）与图标
├── docs/screenshots/         # README 用的界面截图
└── tools/                    # 验收脚本（离屏启动 / CDP 截图 / 发布 / 清理 Release）
```

## 已知限制

- 只在 Windows 上验过桌面版：Linux / macOS 理论上能编，但导出 PDF / 长图依赖本机 Edge / Chrome、朗读依赖 SAPI，得另做适配。
- **发信受出口网络限制**：很多代理节点封 SMTP 的 465 / 587（表现为 TLS 握手被掐断或连上没问候），换节点或换能发信的线路即可；协议层本身能走到服务器认证那一步。
- 规则的编辑界面目前是单条件单动作。
- Gmail 只能用应用专用密码（原因见「授权登录」）。
- 导出长图按 CSS 像素估高（clamp 700–30000），超长邮件会被截断到上限。
- 桌面通知的发送者名显示为「Windows PowerShell」：exe 没走安装器注册 AppUserModelID，通知本身照常弹出，要显示成「KikiMail」得以后做安装包装。
- 安卓端 JobScheduler 最小周期 15 分钟，所以常用收件箱快收最快也是 15 分钟一轮，做不到桌面的 30 秒 / IDLE 级别。
- 安卓端列表聚合只合并条目并在主题前标「(N 封)」，整串会话 / 聚合二级列表一起读只在 Windows 端。
- 安卓端只显示附件名与正文，不带附件发送，附件下载在 Windows 端。
- 正文翻译、验证码卡片、云附件、WebDAV 备份只在 Windows 端做。
- 免费翻译接口有速率限制，短时间连着翻很多封可能被临时限流；长句偶尔翻得生硬，专业内容以原文为准。
- 不支持 Exchange / 企业 IMAP 的特殊扩展。
- 开机自启是登录级（计划任务或启动项），不是系统服务；要开机不登录就收信得另做无界面守护进程。
- 仓库目前未声明开源许可，转载 / 二次分发前先联系作者。
