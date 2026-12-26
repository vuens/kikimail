# KikiMail 奇奇邮

把 Gmail、Outlook / Live、QQ、163、126、iCloud 等常见邮箱收进一个窗口：多账户聚合收件箱 + 本地过滤规则，Windows 桌面版和安卓版都能用。

一套逻辑两种实现：Windows 端 Python + PyQt6 + SQLite，安卓端纯 Java + 手写 UI + SQLite，两端表结构一致，邮件全部存在本机，不经过任何第三方服务器。

![Windows 主界面](docs/screenshots/windows-main.png)

## 功能

- **多账户聚合**：一次添加多个邮箱，侧栏「全部收件箱 / 未读 / 星标 / 有附件」跨账户聚合，也可只看某个账户。
- **过滤规则**：按发件人、收件人、主题、摘要、是否带附件匹配（包含 / 不包含 / 等于 / 开头 / 结尾），命中后自动标为已读、加星标、打标签、移动到文件夹、进垃圾箱或删除。规则可限定某个账户。
- **本地搜索**：主题、发件人、摘要一次搜。
- **写信 / 回复 / 转发**：多账户切换发件人，抄送、附件、签名；发送后自动留档到「已发送」并 APPEND 回服务器。
- **正文安全**：HTML 邮件默认拦截远程图片（防追踪像素），点「显示图片」再加载。
- **本地存储**：SQLite 单文件，密码用系统能力加密（Windows DPAPI / 安卓 AES + 设备标识派生密钥）。
- **深浅两套主题**，托盘常驻，可按间隔自动收信。

| 账户管理 | 规则编辑 |
| --- | --- |
| ![账户](docs/screenshots/windows-account.png) | ![规则](docs/screenshots/windows-rules.png) |

| 写邮件 | 深色主题 |
| --- | --- |
| ![写信](docs/screenshots/windows-compose.png) | ![深色](docs/screenshots/windows-main-dark.png) |

## 支持的邮箱

| 邮箱 | IMAP | SMTP | 密码怎么填 |
| --- | --- | --- | --- |
| Gmail | imap.gmail.com:993 | smtp.gmail.com:465 | 需开两步验证后用**应用专用密码**（普通密码会被拒） |
| Outlook / Live / Hotmail / MSN | outlook.office365.com:993 | smtp-mail.outlook.com:587 STARTTLS | 需**应用密码**（微软已停用基本认证） |
| QQ 邮箱 | imap.qq.com:993 | smtp.qq.com:465 | 设置里开 IMAP 后用**授权码** |
| 163 / 126 / yeah | imap.163.com:993 | smtp.163.com:465 | 开 IMAP/SMTP 后用**客户端授权密码** |
| iCloud | imap.mail.me.com:993 | smtp.mail.me.com:587 STARTTLS | **App 专用密码** |
| 阿里云 / 新浪 / 139 / 189 / Foxmail / Yahoo | 见程序内预设 | 见程序内预设 | 多数需要授权码 |

添加账户时只要先填邮箱地址，服务器和端口会按域名自动带出来，再补密码即可（Windows「账户 → 添加」，安卓「账户 → 添加账户」）。

> 老邮箱如果开了「客户端授权码」，密码框里要填授权码而不是登录密码。

## Windows 版

**直接用**：解压 `KikiMail-1.0.0-win64.zip`，双击 `KikiMail.exe`。免安装，数据在 `%LOCALAPPDATA%\KikiMail`。

**源码运行**：

```powershell
pip install -r requirements.txt
python main.py               # 正常启动
python main.py --demo        # 演示数据（3 个假账户、15 封邮件），不碰真实邮箱
python main.py --theme dark  # 强制深色
```

**自己打包**：

```powershell
pwsh -File build.ps1         # 自检 → PyInstaller 单文件 exe → release\KikiMail-<版本>-win64.zip
```

## 安卓版

`KikiMail-1.0.0.apk`，最低 Android 8.0（API 26），只申请 `INTERNET` 权限。

```bash
adb install -r KikiMail-1.0.0.apk
```

也可以把 APK 传到手机上点开安装（需允许「安装未知来源应用」）。

界面：顶部是聚合视图 chip（全部 / 收件箱 / 未读 / 星标 / 附件 / 单账户），下面是搜索框和邮件列表；点开读信，长按列表项可标已读、加星、删除；底部是「写邮件 / 账户 / 规则」。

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
javac -encoding UTF-8 -d build\coretest app\src\com\kikimail\app\{Mime,Imap,Smtp}.java test\CoreTest.java
java -cp build\coretest com.kikimail.app.CoreTest
```

## 数据与安全

- 邮件、账户、规则都在本机 SQLite（`mail.db`），不上传任何服务器；本项目没有后端。
- 密码不明文落库：Windows 用 DPAPI（绑定当前 Windows 账户），安卓用 AES/CBC，密钥由 `ANDROID_ID` + 包名派生，只存在设备上。
- 只走 IMAP/SMTP 的 SSL（993/465）或 STARTTLS（587），不做明文连接。
- 换机 / 重装系统后密码需要重填，邮件缓存需要重新收取。

## 已知限制

- 不支持 OAuth2 登录，Gmail / Outlook 需用应用专用密码（免费版也支持）。
- 安卓端是「打开即收 + 手动下拉/点刷新」，没有后台常驻推送和通知栏提醒；Windows 端可按间隔自动收信。
- 不支持 Exchange / 企业 IMAP 的特殊扩展（如 Gmail 的 All Mail 归并）。
- 附件可下载到本机（Windows），安卓端目前只显示附件名与正文，不带附件发送。

## 目录

```
kikimail/            Windows 端 Python 包（config / db / netmail / rules / workers / ui）
main.py              Windows 入口，也是打包入口
build.ps1            Windows 打包脚本
tests/selftest.py    Windows 端自检（58 项）
tools/               截图与图标脚本
android/app/src/     安卓端 Java 源码（Imap / Smtp / Mime / Db / Rules / Sync / Ui / Crypto / 三个 Activity）
android/build.ps1    安卓打包脚本（aapt2 + javac + d8 + apksigner）
android/test/        安卓协议层桌面自测（51 项）
docs/screenshots/    界面截图
```

## 许可

MIT，见 [LICENSE](LICENSE)。
