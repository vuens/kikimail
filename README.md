# KikiMail 奇奇邮

把 Gmail、Outlook / Live、QQ、163、126、iCloud 等常见邮箱收进一个窗口：多账户聚合收件箱 + 本地过滤规则，Windows 桌面版和安卓版都能用。

一套逻辑两种实现：Windows 端 Python + PyQt6 + SQLite，安卓端纯 Java + 手写 UI + SQLite，两端表结构一致，邮件全部存在本机，不经过任何第三方服务器。

下载：每版 Release 里除了带版本号的包（`KikiMail-1.4.8-win64.zip`、`KikiMail-1.4.8.apk`），还会放一份**不带版本号**的 `KikiMail-win64.zip` / `KikiMail.apk` 并标 `latest`，内容和本版一致，适合收藏固定地址。

![Windows 主界面](docs/screenshots/windows-main.png)

## 功能

- **常用收件箱**：把常看的邮箱设为「常用」（侧栏右键账户 → 设为常用，该行行尾、拖动把手左边那一格里会出现 ★，有未读时会写成 `★ 2` 这样跟数字同格），它们各自的收件箱合成侧栏最上面那一栏「常用收件箱」；软件启动默认就停在这里，一打开看到的就是重要的那几个邮箱。一个都没设时常用收件箱会先显示全部邮箱的收件箱，不会给你一个空白页。
- **多账户聚合**：一次添加多个邮箱，侧栏「常用收件箱 / 未读 / 星标 / 有附件 / 稍后处理」跨账户聚合，也可只看某个账户。
- **手风琴式账户树**：侧栏里同时只有当前选中的那个账户展开，展开（或点开）另一个账户时其余自动收起，账户多也不会拉成一长条；想收起时再点一下那个展开着的账户名就合住（同一个开关来回切，不用去点箭头）。账户前的展开箭头是自己画的细线条 V 形（圆头、抗锯齿），比系统默认那个实心三角干净，暗黑主题下也看得清。
- **侧栏只看未读**：聚合视图（常用收件箱 / 未读 / 星标 / 附件 / 稍后处理 / 全部 / 垃圾 / 已删除）和每个账户名字后面的数字都是**未读**数，没有未读就不显示数字，不会拿总量凑数；在账户里的文件夹中标已读、删信、移走之后，聚合视图和账户后面的数字会立刻跟着变。
- **授权登录（Gmail / Outlook）**：和网易邮箱大师一样，点「授权登录」弹浏览器登录授权，不用再折腾应用专用密码；令牌加密存在本机，过期自动刷新。详见 [授权登录](#授权登录gmail--outlook)。
- **过滤规则**：按发件人、收件人、主题、摘要、是否带附件匹配（包含 / 不包含 / 等于 / 开头 / 结尾 / 正则），命中后自动标为已读、加星标、打标签、移动到文件夹、进垃圾箱或删除。规则可限定某个账户。
- **规则包（自动更新）**：垃圾与诈骗、营销推广、账单票据、订阅通知与验证码四套现成规则，从仓库 `rules/*.json` 拉取，默认每 3 天自动检查更新，也可手动「检查更新」，还能整包停用。
- **搜索语法**：`from:` `to:` `subject:` `snippet:` `label:` `has:attachment` `is:unread/read/starred/snoozed`，多个条件用空格 AND；不带前缀的裸词按主题 / 发件人 / 摘要模糊匹配。
- **写信 / 回复 / 转发**：多账户切换发件人，抄送、附件、签名；发送后自动留档到「已发送」并 APPEND 回服务器。
- **撤销发送**：点「发送」后先倒计时（默认 5 秒，可设 3～30 秒），这段时间邮件还没连服务器，点「撤销」等于没发、内容原样留着。
- **快速回复**：阅读区底部输入框直接回「Re: 原主题」，回车即发，不带整段引用。
- **稍后处理**：一键把邮件推到 1 小时后 / 3 小时后 / 明天 9:00 / 下周一 9:00，期间不出现在收件箱，只在侧栏「⏰ 稍后处理」里；到点自动回收件箱并托盘提示。
- **附件中心**：跨账户列出所有带附件的邮件（附件名 / 主题 / 发件人 / 时间），双击一行跳到那封邮件。
- **托盘**：图标右下角红底数字徽标＝未读总数（>99 显示 99+）；左键还原窗口、再次双击收回托盘；右键可写邮件 / 收取全部 / 当前邮件标为已读 / 附件中心 / 换风格 / 暂停自动收信 / 开机自动启动 / 偏好设置 / 快捷键 / 退出。
- **列表聚合**：三档「按会话（同主题往来）/ 按发件人（同一人不同主题也算一起）/ 不聚合」，工具栏右上角按钮点一下切换，菜单「视图 → 聚合方式」里直选；聚合行右侧带条数徽标，按会话聚合时点开是把整串按时间排在一页里读。
- **单封邮件聚合**：列表里右键任意一封 → 「聚合」→ 选「聚合某人@xx.com 的所有邮件」或「聚合特定主题关键词的邮件」，列表立刻只留这一组并自动切到对应的聚合方式；标题栏会写「· 聚合：…」，再右键「取消聚合筛选」或换个文件夹就恢复。
- **聚合阅读页**：按会话或发件人聚合后点开任意一行，阅读区是一页「XX 的所有邮件」——新的在上，第一封直接展开（头像、发件人、发至/收起、时间，加一张发件人/收件人/主题/时间的详情卡和正文），其余各封只留一行；点哪一行就换哪一封展开，同时只留一封，再点已展开那行的「收起」全部折起来。详见 [聚合阅读页](#聚合阅读页)。
- **侧栏右键菜单**：账户、文件夹、聚合视图三种节点都有自己的菜单——收新邮件 / 收取历史邮件 / 复制邮箱地址 / 修改备注名 / 上移下移 / 新建文件夹 / 全标已读 / 新邮件提醒开关 / 全部清空（垃圾邮件与已删除）/ 邮件批量删除 / 执行自动分类规则 / 设置。
- **账户拖动排序**：两种起手式都不会再「一按就展开」——按住账户名不动约 0.3 秒变成抓手再上下拖，或者直接按住每行末尾的 ⋮⋮ 把手拖，顺序写回本机库；也可以右键用「上移 / 下移」。账户只能排在一层里，不会被误拖进别的账户。
- **本地与服务器同步**：标已读 / 取消已读、加星、归档、删除都会同步到服务器（IMAP 的 `\Seen`、`\Flagged`、MOVE、`\Deleted`+EXPUNGE）。从收件箱删除＝本地和服务器一起移进「已删除」，在「已删除」里再删＝两边真删掉；网络或服务器当时不给面子的操作会记进待补做队列，下次收信时自动补上，不会「删了过一会儿又冒出来」。
- **正文翻译**：阅读区点「翻译」（或列表右键「翻译邮件」），正文自动译成中文、正文本来就是中文则译成英文，译文显示在原文上方，点「原文」收起。译文按邮件缓存，第二次打开瞬间出来；不填密钥、不登录任何服务。详见 [正文翻译](#正文翻译)。
- **垃圾邮件 / 已删除**：聚合视图里独立两栏（跨账户合并），账户下面也各有自己的「垃圾邮件 / 已删除」。
- **应用内提示**：新邮件、稍后处理到点、收回托盘这些提示改成自己画的小卡片，配色跟着明亮 / 暗黑走——原来那套系统托盘气泡只认 Windows 主题，程序里选了暗黑它照样白底。
- **验证码一键复制**：收到验证码邮件时，右下角卡片直接把码抠出来当标题（如「验证码 482913」），右边一个「复制 482913」按钮，点一下进剪贴板并变成「已复制 ✓」；卡片停留 15 秒，比翻邮件快得多。识别先看主题，主题里没有就抓正文（一次同步最多为 3 封新邮件抓正文，单封 3MB 以内），认不出来就退化成普通新邮件提示，不瞎猜。**验证码只在本机内存里过一下，不落库、不上传。**
- **账户颜色**：每个账户在侧栏、列表左缘都有一个专属圆点色。新建账户自动挑一个还没被占用的颜色，也能在「账户 → 账户颜色」里手点色块换；老库里颜色重复的，启动时会自动错开。
- **正文安全**：HTML 邮件默认拦截远程图片（防追踪像素），点「显示图片」再加载。
- **本地存储**：SQLite 单文件，密码用系统能力加密（Windows DPAPI / 安卓 AES + 设备标识派生密钥）。
- **三种外观风格**：明亮 / 暗黑 / 跟随系统，Windows「视图 → 外观风格」、安卓顶部「风格」切换；跟随系统时 Windows 每 3 秒对一次系统深浅色开关，安卓在回到前台时判定。
- **开机自动启动**：Windows「文件 → 开机自动启动」勾选后，登录即在托盘静默收取（不弹窗），托盘常驻，可按间隔自动收信。

### 托盘徽标

未读数直接画在托盘图标右下角，暂停自动收信时 tooltip 会追加说明；双击图标在「还原窗口 / 收回托盘」间切换。

![托盘徽标](docs/screenshots/windows-tray-badge.png)

### 应用内提示

右下角浮出的小卡片，暗黑 / 明亮各按当前配色画；点一下立即消失，几秒后自己淡出。

![应用内提示](docs/screenshots/windows-toast.png)

验证码邮件会换成带复制按钮的版本，点「复制 482913」直接进剪贴板：

![验证码提示](docs/screenshots/windows-toast-code.png)

### 快捷键（F1 随时看）

`Ctrl+N` 写邮件 · `Ctrl+R` / `Ctrl+Shift+R` 回复 / 回复全部 · `Ctrl+Shift+F` 转发 · `Ctrl+Enter` 快速回复 · `S` 星标 · `Ctrl+U` 标为未读 · `E` 归档 · `Del` 删除 · `J` / `K` 下 / 上一封 · `F5` 立即收取 · `Ctrl+,` 偏好设置 · `Ctrl+Shift+A` 附件中心 · `F1` 说明

| 账户管理 | 规则编辑 |
| --- | --- |
| ![账户](docs/screenshots/windows-account.png) | ![规则](docs/screenshots/windows-rules.png) |

| 写邮件 | 深色主题 |
| --- | --- |
| ![写信](docs/screenshots/windows-compose.png) | ![深色](docs/screenshots/windows-main-dark.png) |

| 偏好设置 | 附件中心 |
| --- | --- |
| ![偏好设置](docs/screenshots/windows-preferences.png) | ![附件中心](docs/screenshots/windows-attachments.png) |

| 快捷键与搜索语法 | 外观风格 |
| --- | --- |
| ![快捷键](docs/screenshots/windows-shortcuts.png) | ![外观风格](docs/screenshots/windows-theme.png) |

## 支持的邮箱

| 邮箱 | IMAP | SMTP | 密码怎么填 |
| --- | --- | --- | --- |
| Gmail | imap.gmail.com:993 | smtp.gmail.com:465 | 推荐**授权登录**；用密码则需两步验证 + 应用专用密码 |
| Outlook / Live / Hotmail / MSN | outlook.office365.com:993 | smtp-mail.outlook.com:587 STARTTLS | 推荐**授权登录**（微软个人账户基本认证已停用） |
| QQ 邮箱 | imap.qq.com:993 | smtp.qq.com:465 | 设置里开 IMAP 后用**授权码** |
| 163 / 126 / yeah | imap.163.com:993 | smtp.163.com:465 | 开 IMAP/SMTP 后用**客户端授权密码** |
| iCloud | imap.mail.me.com:993 | smtp.mail.me.com:587 STARTTLS | **App 专用密码** |
| 阿里云 / 新浪 / 139 / 189 / Foxmail / Yahoo | 见程序内预设 | 见程序内预设 | 多数需要授权码 |

添加账户时只要先填邮箱地址，服务器和端口会按域名自动带出来，再补密码即可（Windows「账户 → 添加」，安卓「账户 → 添加账户」）。

> 老邮箱如果开了「客户端授权码」，密码框里要填授权码而不是登录密码。

### 授权登录（Gmail / Outlook）

Gmail 和 Outlook 系列可以完全不碰密码：填好邮箱地址后点「授权登录」，程序用**系统默认浏览器**打开官方登录页，登录并同意授权后浏览器跳回本机 `http://127.0.0.1:随机端口/callback`，程序接到授权码换令牌，账号里只保存加密后的 refresh_token。

![授权应用设置](docs/screenshots/windows-oauth-clients.png)

为什么不是内嵌网页：Google 明确拒绝内嵌 WebView（报 `disallowed_useragent`），只能走系统浏览器 + 回环回调；两端都是这么实现的（安卓也是 `127.0.0.1` 回环，所以能共用同一个「桌面应用」类型的客户端 ID）。

**只需做一次：填自己的应用凭据**（Windows「文件 → 授权登录设置…」，安卓「账户 → 授权设置」）：

1. **Google**：console.cloud.google.com 建项目 →「OAuth 同意屏幕」选外部、填应用名、把要登录的 Gmail 加进测试用户 →「凭据 → 创建凭据 → OAuth 客户端 ID → 桌面应用」，把客户端 ID 和密钥填进来。只给自己用不用送审，测试模式最多 100 个账号。
2. **Microsoft**：portal.azure.com →「应用注册 → 新注册」→ 账户类型选「任何组织目录中的账户和个人 Microsoft 账户」→ 重定向 URI 选「公共客户端/本机」填 `http://127.0.0.1` →「身份验证」里打开「允许公共客户端流」，把应用程序(客户端) ID 填进来（密钥可留空）。

填完回去点「授权登录」，浏览器登录一次就行。令牌存在本机：Windows 在 `%LOCALAPPDATA%\KikiMail` 的账户表里（DPAPI 加密），安卓在 `mail.db`（AES 加密）；客户端 ID 在 Windows 是 `oauth_clients.json`、安卓是应用私有 SharedPreferences。授权被撤销或换密码后，点「重新授权」重来一次即可。

IMAP/SMTP 侧用的是标准 `XOAUTH2`：IMAP `AUTHENTICATE XOAUTH2`、SMTP `AUTH XOAUTH2`，access_token 过期前 2 分钟自动用 refresh_token 换新的。

### 正文翻译

阅读区左上的「翻译」按钮（列表里右键也有「翻译邮件」）把当前邮件正文译一份出来，译文显示在原文上方，再点一下按钮（此时写着「原文」）收起。

![正文翻译](docs/screenshots/windows-translate.png)

- **方向自动**：中文占多数就译成英文，否则译成中文，不用先选语言；已经是目标语言时直接返回原文。
- **接口**：先用 Google 的公开翻译端（分片到 1800 字符/片，长信自动按句切开），它不通就换 MyMemory（450 字符/片）。两个都不用注册、不用密钥。
- **网络设置**：跟随 Windows「设置 → 网络和 Internet → 代理」里的 HTTP 配置联网，公司内网统一出口（需要填 HTTP 服务器地址）的机器也能正常调用翻译接口。
- **缓存**：译文按（邮件 id、目标语言）存在本地 `translations` 表，同一封邮件第二次点开瞬间出来、也不重复消耗接口额度；「全部清空」「删除账户」会连同译文一起清掉。
- **隐私**：正文会发给上面这两个公开翻译服务（机器翻译通用做法）；不想外发就别点翻译，原文与附件不受影响。

### 聚合阅读页

列表按「按会话」或「按发件人」聚合时，点开一行，阅读区就是一页「XX 的所有邮件」，跟网易邮箱大师那种聚合视图一个套路。

![聚合阅读页](docs/screenshots/windows-thread.png)

- **新的在上、第一封展开**：最上面那封直接铺开——头像、发件人名与地址、`发至 本人 收起`、右上角时间，下面一张灰底详情卡（发件人 / 收件人 / 主题 / 时间），再往下才是正文。
- **其余只留一行**：每封一行（头像 + 发件人 + 主题 + 时间），未读加粗、带附件的标一个 ▤，点这行就换成它展开，同时只留一封；点已展开那封的「收起」全部折起来。
- **正文没下过也能点**：某封还没下载正文时，展开它会在后台单独拉这一封，拉回来原地铺开，不用退出聚合页。
- **只影响聚合视图**：不聚合时仍是单封正文一页，行为不变。

### 过滤规则包

规则内容不写死在程序里，放在本仓库的 `rules/` 目录：`packs.json` 是索引，每个包一个 JSON（条件 + 动作，跟手工建规则同一套字段）。客户端拉索引、逐包下载、装进本地规则表（`source` 记成 `pack:<id>`），之后跟普通规则一样在收信时执行。

![规则包](docs/screenshots/windows-rulepacks.png)

| 包 | 内容 | 动作 |
| --- | --- | --- |
| `spam-cn` 垃圾与诈骗邮件 | 虚假票据、刷单诱导、抽奖返利、仿冒客服、低质推广这几类高频主题词（完整清单见 `rules/spam-cn.json`） | 进垃圾箱 |
| `promo` 营销推广 | 优惠券、限时特惠、大促、满减这类主题词，退订+营销词组合 | 打「推广」标签、标为已读 |
| `bills` 账单与票据 | 发票、账单、对账单、订单、行程单、缴费提醒 | 打「账单」标签 |
| `digest` 订阅通知与验证码 | noreply 发件、日报周刊；验证码与登录提醒反向处理 | 打「订阅」标签并标读 / 给验证码加星 |

- Windows：菜单「规则 → 规则包…」；安卓：「规则 → 顶部「规则包…」卡片」。
- 自动更新默认开启（每 3 天一次，启动后在后台跑，失败静默）；对话框里可关掉。
- 停用是整包停用；包里的单条规则不能改也不能删，避免下次更新被覆盖。
- 拉取顺序：jsDelivr CDN（国内直连最稳）→ GitHub raw（国内常被挡，会超时）→ Gitee 的 contents 接口（base64 取内容）；全都不通就继续用本地已装的规则，收发信不受影响。
- 索引和每个包文件各自都会逐个源重试：某个包在 jsDelivr 冷缓存上取不到，会自动换下一个源补上，不会整包显示「未安装」；真取不到时对话框里会写「未安装（拉取失败）」，鼠标悬停看具体原因，点「检查更新」再试一次。
- 想加规则不用等发版：改 `rules/*.json`、把 `packs.json` 里的 `version` 改一下推上去，客户端下次检查就更新。

## Windows 版

**直接用**：解压 `KikiMail-1.4.3-win64.zip`，双击 `KikiMail.exe`。免安装，数据在 `%LOCALAPPDATA%\KikiMail`。

**源码运行**：

```powershell
pip install -r requirements.txt
python main.py                    # 正常启动
python main.py --demo             # 演示数据（3 个假账户、15 封邮件），不碰真实邮箱
python main.py --theme dark       # 强制深色，可选 light / dark / auto
python main.py --minimized        # 不显示窗口，直接进托盘（开机自启用）
```

**开机自动启动**：菜单「文件 → 开机自动启动」勾上即可，等价于命令行：

```powershell
KikiMail.exe --install-autostart   # 登记，等价命令行开关
KikiMail.exe --remove-autostart    # 取消
```

实现方式：优先建「登录时运行」的计划任务 `KikiMail-Autostart`（延迟 10 秒）；没有管理员权限时自动退到当前用户的启动项 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` 的 `KikiMail` 值，两种都不需要管理员。
图形程序无法注册成 Windows 系统服务（session 0 没有桌面，窗口起不来），所以走登录自启 + 托盘常驻，效果上等价于后台常驻收信。

**自己打包 / 发布**：

```powershell
pwsh -File build.ps1         # 自检 → PyInstaller 单文件 exe → release\KikiMail-<版本>-win64.zip
```

### 一键双端发布

`publish-both.ps1` 把一次迭代的活儿串成一条命令：改版本号 → 两端自检 → 打包 Windows + 安卓 → 部署到指定的安装目录 → 提交 → 推 GitHub 与 Gitee（同一 commit，推完用 `ls-remote` 核对两边 HEAD 相等才继续）→ 两边各建 tag 与 Release、上传 zip 与 apk。

```powershell
# 日常迭代
pwsh -File publish-both.ps1 -Version 1.2.1 -Message "修托盘徽标在 150% 缩放下偏移" -DeployDir "D:\Apps\KikiMail"

# 只发代码，不打包不建 Release
pwsh -File publish-both.ps1 -Message "文档补充" -SkipBuild -SkipRelease

# 只演练
pwsh -File publish-both.ps1 -DryRun
```

凭据只从环境变量读（`GITHUB_TOKEN`、`GITEE_USER`/`GITEE_TOKEN`），Gitee 的 git 令牌交给 Windows 凭据管理器，命令行里不出现令牌；`-DeployDir` 不填就不部署，所以脚本本身不含任何本机路径。

## 安卓版

`KikiMail-1.2.0.apk`，最低 Android 8.0（API 26），只申请 `INTERNET` 权限。

```bash
adb install -r KikiMail-1.2.0.apk
```

也可以把 APK 传到手机上点开安装（需允许「安装未知来源应用」）。

界面：顶部是聚合视图 chip（全部 / 收件箱 / 未读 / 星标 / 附件 / 单账户），下面是搜索框和邮件列表；点开读信，长按列表项可标已读、加星、删除；底部是「写邮件 / 账户 / 规则」；顶栏「风格」里选明亮 / 暗黑 / 跟随系统。

搜索框也支持 `from:` `subject:` `has:attachment` `is:unread` 这套语法（与 Windows 端同一份解析规则，`Query.java`）。写邮件点「发送」后按钮变成「撤销发送（5）」，倒计时期间点它就不发了，内容留在输入框里。

**自己编译**（不用 Gradle，只要 JDK 17 + Android SDK build-tools 34）：

```powershell
cd android
pwsh -File build.ps1                      # 自动找 JAVA_HOME / ANDROID_SDK_ROOT
pwsh -File build.ps1 -JavaHome D:\jdk -SdkRoot D:\android-sdk
```

脚本流程：aapt2 编译资源 → aapt2 link 生成 R.java → javac → d8 转 dex → zip 塞进 APK → zipalign → apksigner 签名，产物在 `android\dist`。首次构建会在 `android\keystore` 生成调试密钥（已 gitignore），换机器会换签名，升级安装需先卸载。

安卓端核心协议代码可以脱离模拟器自测（起本地假 IMAP / SMTP 服务器跑真实收信发信流程）：

```powershell
cd android
javac -encoding UTF-8 -cp C:\path\to\json.jar -d build\coretest ^
  app\src\com\kikimail\app\{Mime,Imap,Smtp,Query,OAuthCore,RulePackCore}.java test\CoreTest.java
java -cp "build\coretest;C:\path\to\json.jar" com.kikimail.app.CoreTest
```

## 数据与安全

- 邮件、账户、规则都在本机 SQLite（`mail.db`），不上传任何服务器；本项目没有后端。
- 密码不明文落库：Windows 用 DPAPI（绑定当前 Windows 账户），安卓用 AES/CBC，密钥由 `ANDROID_ID` + 包名派生，只存在设备上。
- 只走 IMAP/SMTP 的 SSL（993/465）或 STARTTLS（587），不做明文连接。
- 换机 / 重装系统后密码需要重填，邮件缓存需要重新收取。

## 已知限制

- Gmail / Outlook 的授权登录要先自己注册应用凭据（一次性），程序不自带任何第三方 client_id；不填就只能走应用专用密码。
- 安卓端是「打开即收 + 手动下拉/点刷新」，没有后台常驻推送和通知栏提醒；Windows 端可按间隔自动收信。
- 安卓端列表聚合只合并条目并在主题前标「(N 封)」，点开看的是最新一封；整串会话一起读在 Windows 端。
- 规则包更新要联网；离线时继续用已装的规则，不会清空。规则包只做关键词级过滤，不是贝叶斯/ML 判别。
- 验证码卡片只在 Windows 端做（安卓端没有常驻通知栏，收信时才会看到列表）；正文里的码需要抓正文才能认，所以一次同步最多为此多抓 3 封新邮件。
- 首次收信按账户里设的「同步最近 N 天」（默认 30 天）拉，更早的历史邮件不会自动进本地库；要看更早的把天数调大再收一次。
- 不支持 Exchange / 企业 IMAP 的特殊扩展（如 Gmail 的 All Mail 归并）。
- 附件可下载到本机（Windows），安卓端目前只显示附件名与正文，不带附件发送。
- 安卓切外观风格会重建界面（列表回到顶部）；「跟随系统」只在打开 / 回到前台时判定，没有后台监听。
- 正文翻译只在 Windows 端做，安卓端还没有；免费接口有速率限制，短时间连着翻很多封可能被临时限流（过一会儿再点即可），也偶尔会把长句翻得生硬，专业内容以原文为准。
- 侧栏「设为快捷视图」「新建子文件夹（IMAP 层级）」「修复搜索索引」这三项网易邮箱大师的菜单没有照搬：KikiMail 没有快捷视图与搜索索引概念，文件夹在界面上是平铺的；「设置自动分类规则…」打开的是同一套规则对话框，但不会按当前文件夹预填条件。
- Windows 开机自启是登录级（计划任务或启动项），不是系统服务；要开机不登录就收信，得另做无界面守护进程。
- 聚合阅读页只在 Windows 端做，安卓端还是一次只看一封；聚合页里的「翻译」译的是最上面那封，不是整组。
- 侧栏拖动排序要长按约 0.3 秒，或按住行尾 ⋮⋮ 把手；直接按住就甩鼠标不会开始拖（避免又把账户点开）。

## 目录

```
kikimail/            Windows 端 Python 包（config / db / netmail / oauth / rules / rulepack / workers / autostart / ui）
main.py              Windows 入口，也是打包入口
build.ps1            Windows 打包脚本
rules/               过滤规则包（packs.json 索引 + 每个包一个 JSON），改完推送客户端自动更新
tests/selftest.py    Windows 端自检（262 项，含 OAuth / 规则包 / 聚合页排版）
tools/               截图与冒烟脚本（screenshot.py 主界面、shot_menu.py 菜单、smoke.py 行为冒烟）
android/app/src/     安卓端 Java 源码（Imap / Smtp / Mime / OAuth / OAuthCore / Db / Query / Rules / RulePackCore / RulePacks / Sync / Ui / Crypto / 三个 Activity）
android/build.ps1    安卓打包脚本（aapt2 + javac + d8 + apksigner）
android/test/        安卓协议层桌面自测（147 项）
docs/screenshots/    界面截图
```

## 许可

MIT，见 [LICENSE](LICENSE)。





