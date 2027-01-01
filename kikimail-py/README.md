# KikiMail 奇奇邮（Python / PyQt6 版）

> **本目录是 Python / PyQt6 版的最终源码：1.4.87（构建 20261231i），已归档、不再更新。**
> 成品下载：
> - GitHub [v1.4.87](https://github.com/vuens/kikimail/releases/tag/v1.4.87)：`KikiMail-1.4.87-win64.zip`（Windows 目录版，解开双击 `KikiMail.exe` 即用）、`KikiMail-1.4.79.apk`（安卓端最后一次构建）
> - Gitee [v1.4.87](https://gitee.com/vuens/kikimail/releases/tag/v1.4.87)：`KikiMail-1.4.87-win64.zip.001` + `.002` 两个分卷，合并后解压
> 完整提交历史保留在上游仓库的 `archive-py` 分支上。

把 Gmail、Outlook / Live、QQ、163、126、iCloud 等常见邮箱收进一个窗口：多账户聚合收件箱、本地过滤规则、稍后处理与待办、正文翻译，Windows 桌面版和安卓版都能用。

- **Windows 端**：Python + PyQt6 + Chromium（Qt WebEngine）渲染正文 + SQLite
- **安卓端**：纯 Java + 自绘 UI + SQLite，表结构与 Windows 端一致
- **数据只在你自己手里**：邮件、账号、规则都存本机，没有后端、不经任何第三方服务器同步

![Windows 主界面](docs/screenshots/windows-main.png)

> 现在的主力版本是同一个仓库根目录的 **Rust + Tauri 2 版**（正式版），代码与下载见仓库根目录与它的 Releases。

## 下载与安装

| 文件 | 说明 |
| --- | --- |
| `KikiMail-<版本>-win64.zip` | Windows 目录版：解开是一个 `KikiMail-<版本>-win64` 文件夹（`KikiMail.exe` + `_internal`），放在哪都行，双击 exe 即用 |
| `KikiMail-<版本>.apk` | 安卓安装包，最低 Android 8.0（API 26） |
| `KikiMail-win64.zip` / `KikiMail.apk` | 与最新一版内容相同的**不带版本号**副本，标 `latest`，适合收藏固定下载地址 |

- 解压后约 460 MB、压缩包约 175 MB，因为里面带完整 Chromium 排版引擎。`KikiMail.exe` 与 `_internal` 必须放在一起，别只拷 exe 出去。
- 免安装：数据在 `%LOCALAPPDATA%\KikiMail`，卸载等于删掉文件夹。
- 启动约两三秒。以前的单文件 exe 每次启动都要把 170 MB 内核解压到临时目录、要等二十秒，所以改成了目录版。

## 界面预览

| 读信页「其他 ▾」 | 聚合二级列表 |
| --- | --- |
| ![其他菜单](docs/screenshots/windows-other.png) | ![聚合二级列表](docs/screenshots/windows-group-list.png) |

| 深色主题 | 正文翻译（译文盖在原文位置上） |
| --- | --- |
| ![深色主题](docs/screenshots/windows-main-dark.png) | ![正文翻译](docs/screenshots/windows-translate.png) |

| 写邮件 | 偏好设置 |
| --- | --- |
| ![写信](docs/screenshots/windows-compose.png) | ![偏好设置](docs/screenshots/windows-preferences.png) |

| 邮箱设置（一个窗口管全部账户） | 深色版邮箱设置 |
| --- | --- |
| ![邮箱设置](docs/screenshots/windows-settings.png) | ![邮箱设置深色](docs/screenshots/windows-settings-dark.png) |

| 快捷键与搜索语法（两列） | 附件中心 |
| --- | --- |
| ![快捷键](docs/screenshots/windows-shortcuts.png) | ![附件中心](docs/screenshots/windows-attachments.png) |

| 过滤规则 | 规则包 |
| --- | --- |
| ![规则](docs/screenshots/windows-rules.png) | ![规则包](docs/screenshots/windows-rulepacks.png) |

| 添加账户 | 授权应用设置 |
| --- | --- |
| ![账户](docs/screenshots/windows-account.png) | ![授权应用](docs/screenshots/windows-oauth-clients.png) |

| WebDAV 备份 | 外观风格 |
| --- | --- |
| ![WebDAV](docs/screenshots/windows-webdav.png) | ![外观风格](docs/screenshots/windows-theme.png) |

| 托盘徽标 | 应用内提示（明亮 / 暗黑各一张） |
| --- | --- |
| ![托盘徽标](docs/screenshots/windows-tray-badge.png) | ![应用内提示](docs/screenshots/windows-toast.png) |

验证码邮件会换成带复制按钮的卡片：

![验证码提示](docs/screenshots/windows-toast-code.png)

## 功能

### 收信与账户

- **常用收件箱**：把常看的邮箱设为「常用」（侧栏右键账户 → 设为常用，行尾会出现 ★），它们的收件箱合成侧栏最上面那一栏，启动就停在这里；一个都没设时先显示全部邮箱的收件箱，不会给空白页。
- **多账户聚合**：侧栏「常用收件箱 / 未读 / 星标 / 有附件 / 稍后处理 / 待办」跨账户合并，也可只看某个账户；其余「所有……」视图收进「所有邮箱」分组，默认合着，点箭头才铺开（状态会记住）。
- **手风琴账户树**：同一时间只展开当前账户，点账户名即展开 / 收起（带滑动动画）；箭头是自绘细线 V 形，暗色下也看得清。
- **账户拖动排序**：按住账户名约 0.3 秒变抓手后上下拖，或直接拖行尾 ⋮⋮ 把手；顺序写回本机库，重启不重置，也可以右键「上移 / 下移」。
- **未读数口径**：聚合视图与账户后面都是**未读**数，没有未读就不显示数字；标已读、删信、移走后立刻跟着变。
- **收信范围**：每个账户可选「全部邮件」或最近 1 / 2 / 3 / 5 / 10 年，决定第一次往本地收多少历史邮件。
- **属性原样保留**：服务器上的 `\Seen` / `\Flagged` / `\Answered` / `\Draft` 与自定义关键词（IMAP 标签）一起带进本地。

### 阅读与处理

- **读信页动作条**：标题下面第一行就是常用动作——`回复 · 转发 · 标为已读 · 稍后处理▾ · 待办▾ · 备注… · 其他▾`，后面的「▾」点开就是时间子菜单；第二行是纯图标钮 `♡ · 译 · 🔊 · ☀/☾ · ▤ · PDF`，说明都在悬停提示里，朗读时 🔊 变 ■，☀ / ☾ 只换读信区正文配色、界面主题不动，带附件的邮件才多一枚「云附件」。
- **星标＝心形**：读信页那颗心点一下变红心（再点取消）；列表里标了星标的邮件，日期前面也挂一颗红心，不用点开就知道哪封标了。
- **「其他 ▾」菜单**：只放不常用的——标为未读、归档、删除、删除聚合内所有、解压附件到…、检测本封里的链接；菜单挂在按钮正下方、右缘贴着按钮右缘弹出，不会横跨到中间那一栏。
- **聚合二级列表**：按会话或按发件人聚合后点开一行，中间列换成「XX 的所有邮件」——同一个 delegate、同样的两行版式，点一封看一封；标题左边 `←` 回主列表，右边 `⋯` 有「全部标为已读（N 封）」「删除这一组（N 封）」（都先弹确认框）。
- **正文翻译**：点「译」把正文就地译一份——表格还是表格、按钮还是按钮，只是文字换语种，再点一次切回原文；中文占多数译成英文，否则译成中文，不用先选语言。
- **正文按原格式渲染**：内置 Chromium 渲染 HTML 邮件；远程图片默认拦截（防追踪像素），点「显示图片」才加载；邮件里的 JS、插件、跨站请求一律不执行。
- **暗色正文**：不做整页反色（会把品牌色、logo 反脏），而是去掉邮件写死的浅色底、文字统一成阅读色、图片一张不调色。

| 正文排版（明亮） | 正文排版（暗黑） |
| --- | --- |
| ![正文明亮](docs/screenshots/windows-body.png) | ![正文暗黑](docs/screenshots/windows-body-dark.png) |

- **验证码一键复制**：收到验证码邮件时右下角卡片直接把码抠出来当标题（如「验证码 482913」），右边「复制 482913」按钮；卡片停留 15 秒。验证码只在内存里过一下，不落库、不上传。
- **稍后处理 / 待办 / 备注**：一键推到 1 小时后、3 小时后、明天 9:00、下周一 9:00，期间只出现在侧栏「稍后处理」里，到点自动回收件箱并提示；待办可设时间并置顶；备注只在本机、侧栏单独一栏。
- **附件中心**：跨账户列出所有带附件的邮件（附件名 / 主题 / 发件人 / 时间），双击一行跳到那封。

### 写信

- **写信 / 回复 / 转发**：多账户切发件人，抄送、附件、签名；发送后自动留档到「已发送」并 APPEND 回服务器。
- **撤销发送**：点「发送」后先倒计时（默认 5 秒，可设 3～30 秒），这段时间邮件还没连服务器，点「撤销」等于没发、内容原样留着。
- **快速回复**：阅读区底部输入框直接回「Re: 原主题」，回车即发，不带整段引用。

### 规则、搜索与分类

- **过滤规则**：按发件人、收件人、主题、摘要、是否带附件匹配（包含 / 不包含 / 等于 / 开头 / 结尾 / 正则），命中后自动标为已读、加星标、打标签、移动到文件夹、进垃圾箱或删除；规则可限定某个账户。
- **规则包（自动更新）**：垃圾与诈骗、营销推广、账单票据、订阅通知与验证码四套现成规则，从本仓库 `rules/*.json` 拉取，默认每 3 天检查一次更新，可手动检查、可整包停用。
- **搜索语法**：`from:` `to:` `subject:` `snippet:` `label:` `has:attachment` `is:unread/read/starred/snoozed` `at:me`，多个条件空格 AND；裸词按主题 / 发件人 / 摘要模糊匹配。
- **分类页签**：列表上方一排「全部 + 各标签」，`＋` 新建分类、`⚙` 设置自动分类规则；右边「筛选 ▾」可按「仅未读 / 仅红旗 / 含附件 / @我」叠条件。
- **单封邮件聚合**：列表右键任意一封 → 「聚合」→ 按某人或某主题关键词聚合，标题栏会写「· 聚合：…」，换个文件夹即恢复。

### 同步与数据安全

- **本地与服务器双向同步**：标已读 / 取消、加星、归档、删除都同步到服务器（`\Seen`、`\Flagged`、MOVE、`\Deleted`+EXPUNGE）；网络当时不给面子的操作记进待补做队列，下次收信自动补上。
- **删除对账**：本地删掉的每一封都记一笔墓碑（账号 + 原文件夹 + uid），每轮收信拿它跟服务器对账，服务器收件箱不会一直比本地多一截；想立刻对一次账用「工具 → 把本地删除同步到服务器…」。
- **本地存储**：SQLite 单文件；密码用系统能力加密（Windows DPAPI / 安卓 AES + 设备标识派生密钥），不明文落库。
- **只走加密连接**：IMAP/SMTP 的 SSL（993/465）或 STARTTLS（587），不做明文连接。
- **备份与自动备份（WebDAV）**：把库打成 `kikimail-<时间>.json.gz` 传到你自己的坚果云 / Nextcloud / 群晖，可勾「连同密码一起备份」；自动备份每 N 小时一次，云端只留最近 M 份。恢复时按邮箱地址 / Message-ID 去重合并。
- **应用安全锁**：可设 PIN，启动时要求输入。

### 外观与体验

- **三种外观**：明亮 / 暗黑 / 跟随系统；「跟随系统」在 Windows 每 3 秒对一次系统深浅色开关。
- **托盘**：图标右下角红底数字＝未读总数（>99 显示 99+）；左键还原、再双击收回；右键可写邮件 / 收取全部 / 当前邮件标为已读 / 附件中心 / 换风格 / 暂停收信 / 开机自启 / 偏好设置 / 快捷键 / 退出。
- **开机自动启动**：勾选后登录即在托盘静默收取；优先建登录计划任务 `KikiMail-Autostart`（延迟 10 秒），没权限时退到 `HKCU\…\Run`。
- **窗口记忆**：勾上后关窗时记下大小、位置、是否最大化，下次照原样打开；换了副屏或分辨率变了会自动退回默认位置。
- **应用内提示**：新邮件、稍后处理到点、收回托盘都用自己画的小卡片，配色跟界面走（系统托盘气泡只认 Windows 主题，程序里选暗黑它照样白底）。
- **账户颜色**：每个账户在侧栏和列表左缘有专属圆点色，新建自动挑没被占用的颜色，也能手动换。

## 支持的邮箱

| 邮箱 | IMAP | SMTP | 密码怎么填 |
| --- | --- | --- | --- |
| Gmail | imap.gmail.com:993 | smtp.gmail.com:465 | 推荐**应用专用密码**；用登录密码需先开两步验证 |
| Outlook / Live / Hotmail / MSN | outlook.office365.com:993 | smtp-mail.outlook.com:587 STARTTLS | 推荐**授权登录**（微软个人账户基本认证已停用） |
| QQ 邮箱 | imap.qq.com:993 | smtp.qq.com:465 | 设置里开 IMAP 后用**授权码** |
| 163 / 126 / yeah | imap.163.com:993 | smtp.163.com:465 | 开 IMAP/SMTP 后用**客户端授权密码** |
| iCloud | imap.mail.me.com:993 | smtp.mail.me.com:587 STARTTLS | **App 专用密码** |
| 阿里云 / 新浪 / 139 / 189 / Foxmail / Yahoo | 程序内预设 | 程序内预设 | 多数需要授权码 |

添加账户时只要先填邮箱地址，服务器和端口会按域名自动带出，再补密码即可。

### 登录方式

- **应用专用密码（Gmail 默认）**：密码框填 16 位应用专用密码，界面里附「如何获取」五步说明，粘贴带空格也行；这条路不需要 Google 审核，也不用自己申请客户端 ID。
- **授权登录（Outlook / Live 常用，Gmail 也能切）**：点「授权登录」用系统默认浏览器打开官方登录页，同意后回调到本机 `http://127.0.0.1:随机端口/callback`，只把加密后的 refresh_token 存本地；再用密码保存一次就切回密码。
- **为什么不用内嵌网页**：Google 明确拒绝内嵌 WebView（`disallowed_useragent`），只能走系统浏览器 + 回环回调。
- **内置凭据不外显**：程序里带了作者自己的客户端 ID，输入框留空即用内置的（界面不显示明文）；要填自己的按「文件 → 授权登录设置…」里的步骤做一次。
- **协议层**：IMAP `AUTHENTICATE XOAUTH2`、SMTP `AUTH XOAUTH2`，access_token 过期前 2 分钟自动用 refresh_token 换新的。

### 正文翻译的实现

- **方向自动**：中文占多数译成英文，否则译成中文；已经是目标语言直接返回原文。
- **原位替换**：按标签切开正文 HTML，只翻文字（`style`/`script`、实体、URL、邮箱地址都不动），再把译文填回原位，标签数一个不少。
- **接口**：先用 Google 公开翻译端（1800 字符/片，长信按句切），不通换 MyMemory（450 字符/片），都不需要密钥；相邻文字拼一批发、回来按分隔符切回。
- **缓存与隐私**：译文按（邮件 id、目标语言）存本地，第二次打开瞬间出来；正文会发给上面这两个公开翻译服务，不想外发就别点翻译。

### 规则包怎么更新

规则内容不写死在程序里，放在本仓库 `rules/`：`packs.json` 是索引，每个包一个 JSON（条件 + 动作，跟手工建规则同一套字段）。

- 停用是整包停用；包里的单条规则不能改也不能删，避免下次更新被覆盖。
- 拉取顺序：jsDelivr CDN → GitHub raw → Gitee contents 接口；全不通就继续用已装的规则，收发信不受影响。
- 想加规则不用等发版：改 `rules/*.json`、把 `packs.json` 里的 `version` 改一下推上去，客户端下次检查就更新。

## 快捷键

`Ctrl+N` 写邮件 · `Ctrl+R` / `Ctrl+Shift+R` 回复 / 回复全部 · `Ctrl+Shift+F` 转发 · `Ctrl+Enter` 快速回复 · `S` 星标 · `Ctrl+U` 标为未读 · `E` 归档 · `Del` 删除 · `J` / `K` 下 / 上一封 · `F5` 立即收取 · `Ctrl+,` 偏好设置 · `Ctrl+Shift+A` 附件中心 · `F1` 说明

全部快捷键都能改：`F1`（或「帮助 → 快捷键与搜索语法」）里按两列排好、一屏放得下不用滚动条，点按键格直接按新组合即记下，Backspace 清空、恢复默认一键还原，冲突的当场标红。

## Windows 版

**源码运行**：

```powershell
pip install -r requirements.txt
python main.py                    # 正常启动
python main.py --demo             # 演示数据（3 个假账户、15 封邮件），不碰真实邮箱
python main.py --theme dark       # 强制深色，可选 light / dark / auto
python main.py --minimized        # 不显示窗口，直接进托盘（开机自启用）
```

**开机自动启动**（等价于菜单里勾选）：

```powershell
KikiMail.exe --install-autostart   # 登记
KikiMail.exe --remove-autostart    # 取消
```

图形程序无法注册成 Windows 系统服务（session 0 没有桌面），所以走登录自启 + 托盘常驻，效果上等价于后台常驻收信。

**自己打包**：

```powershell
pwsh -File build.ps1              # 自检 → PyInstaller 目录版 → 瘦身 → release\KikiMail-<版本>-win64.zip
pwsh -File build.ps1 -OneFile     # 需要单文件 exe 时才加这个开关
pwsh -File build.ps1 -DropSoftwareGL  # 再剔掉 19.7MB 的软件 OpenGL 兜底（虚拟机/无显卡驱动机器可能起不来，默认保留）
```

**一键双端发布**：`publish-both.ps1` 把一次迭代串成一条命令——改版本号 → 两端自检 → 打包 Windows + 安卓 → 部署到指定目录 → 提交 → 推 GitHub 与 Gitee（同一 commit，推完核对两边 HEAD 相等）→ 两边建 tag 与 Release、上传 zip 与 apk。

```powershell
pwsh -File publish-both.ps1 -Version 1.4.75 -Message "读信页动作条重排" -DeployDir "<本地部署目录>"
pwsh -File publish-both.ps1 -Message "文档补充" -SkipBuild -SkipRelease   # 只发代码
pwsh -File publish-both.ps1 -DryRun                                      # 只演练
```

凭据只从环境变量读（`GITHUB_TOKEN`、`GITEE_USER` / `GITEE_TOKEN`），Gitee 的 git 令牌交给 Windows 凭据管理器；`-DeployDir` 不填就不部署，脚本本身不含任何本机路径。

Gitee 侧两个硬限制：单文件 100 MB（超过 90 MB 自动切 `.001/.002` 分卷）、每仓库附件合计 1 GB（满了要删旧 Release 附件，或只传带版本号的包）。

## 安卓版

`KikiMail-<版本>.apk`，最低 Android 8.0（API 26），只申请 `INTERNET` 权限。

```bash
adb install -r KikiMail-1.4.75.apk
```

也可以把 APK 传到手机上点开安装（需允许「安装未知来源应用」）。

- 界面：顶部聚合视图 chip（全部 / 收件箱 / 未读 / 星标 / 附件 / 单账户），下面搜索框和邮件列表；点开读信，长按列表项可标已读、加星、删除；底部「写邮件 / 账户 / 规则」；顶栏「风格」里选明亮 / 暗黑 / 跟随系统。
- 搜索框同样支持 `from:` `subject:` `has:attachment` `is:unread` 语法（与 Windows 端同一份解析规则）。
- 写邮件点「发送」后按钮变「撤销发送（5）」，倒计时期间点它就不发了。

**自己编译**（不用 Gradle，只要 JDK 17 + Android SDK build-tools 34）：

```powershell
cd android
pwsh -File build.ps1                      # 自动找 JAVA_HOME / ANDROID_SDK_ROOT
pwsh -File build.ps1 -JavaHome <JDK17目录> -SdkRoot <Android SDK目录>
```

流程：aapt2 编译资源 → aapt2 link 生成 R.java → javac → d8 转 dex → 塞进 APK → zipalign → apksigner 签名，产物在 `android\dist`。首次构建会生成调试密钥（已 gitignore），换机器会换签名，升级安装需先卸载。

协议层可以在桌面上自测（起本地假 IMAP / SMTP 服务器跑真实收信发信）：

```powershell
cd android
javac -encoding UTF-8 -cp C:\path\to\json.jar -d build\coretest ^
  app\src\com\kikimail\app\{Mime,Imap,Smtp,Query,OAuthCore,RulePackCore}.java test\CoreTest.java
java -cp "build\coretest;C:\path\to\json.jar" com.kikimail.app.CoreTest
```

## 已知限制

- 安卓端是「打开即收 + 下拉 / 点刷新」，没有后台常驻推送和通知栏提醒；Windows 端可按间隔自动收信。
- 安卓端列表聚合只合并条目并在主题前标「(N 封)」，整串会话 / 聚合二级列表一起读只在 Windows 端。
- 正文翻译、验证码卡片、云附件、WebDAV 备份只在 Windows 端做。
- 免费翻译接口有速率限制，短时间连着翻很多封可能被临时限流；长句偶尔翻得生硬，专业内容以原文为准。
- 规则包更新要联网，只做关键词级过滤，不是贝叶斯 / ML 判别。
- Gmail 的「所有邮件 / 重要邮件 / 已加星标 / 已延后」是标签不是文件夹，所以不按文件夹收取，改成按账户实时算。
- 不支持 Exchange / 企业 IMAP 的特殊扩展。
- 安卓端目前只显示附件名与正文，不带附件发送；附件下载在 Windows 端。
- 侧栏「设为快捷视图」「修复搜索索引」这类概念没有：文件夹在界面上是平铺的，也没有独立搜索索引。
- 开机自启是登录级（计划任务或启动项），不是系统服务；要开机不登录就收信得另做无界面守护进程。

## 目录

```
kikimail/            Windows 端 Python 包（config / db / netmail / oauth / rules / rulepack / workers /
                     autostart / autobackup / darkmail / translate / ui）
main.py              Windows 入口，也是打包入口
build.ps1            Windows 打包脚本
publish-both.ps1     双端发布（GitHub + Gitee）
rules/               过滤规则包（packs.json 索引 + 每个包一个 JSON）
tests/selftest.py    Windows 端自检（含 OAuth / 规则包 / 聚合页 / 正文排版 / 暗色正文 / 删除对账）
tools/               截图与冒烟脚本（screenshot.py 主界面、shot_settings.py 邮箱设置、shot_menu.py 菜单、smoke.py 行为冒烟）
android/app/src/     安卓端 Java 源码（Imap / Smtp / Mime / OAuth / Db / Query / Rules / Sync / Ui / Crypto 等）
android/build.ps1    安卓打包脚本（aapt2 + javac + d8 + apksigner）
android/test/        安卓协议层桌面自测
docs/screenshots/    界面截图（README 用，全部由 tools/screenshot.py 之类脚本离屏生成）
```

## 许可

MIT，见 [LICENSE](LICENSE)。
