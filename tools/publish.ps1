# KikiMail 发布脚本：提版 → 编译 → 打包 → 双推 → 打 tag → 建 Release
#
# 用法（在仓库根目录执行）：
#   pwsh tools\publish.ps1 -Version 1.0.1 -Message "1.0.1: 修 xxx"
# 可选：
#   -SkipBuild      复用已有的 target\release\KikiMail.exe
#   -SkipRelease    只推代码和 tag，不建 Release
#   -DryRun         只打印将要做的事，不改文件不推送
#
# 凭据只读用户级环境变量：GITHUB_TOKEN、GITEE_USER、GITEE_TOKEN。
# 令牌不会出现在命令行参数、remote URL 或仓库文件里。

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Version,
    [Parameter(Mandatory = $true)][string]$Message,
    [switch]$SkipBuild,
    [switch]$SkipRelease,
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root

$ghRepo = 'vuens/kikimail'
$gtRepo = 'vuens/kikimail'
$tag = "v$Version"
$exe = Join-Path $root 'target\release\KikiMail.exe'
$packDir = Join-Path $root "dist\KikiMail-$Version-win64"
$zipVer = Join-Path $root "dist\KikiMail-$Version-win64.zip"
$zipLatest = Join-Path $root 'dist\KikiMail-win64.zip'

function Say($m) { Write-Host "== $m" }

# 1. 提版本号：workspace Cargo.toml、tauri.conf.json、界面上那行小字
if (-not $DryRun) {
    Say "改版本号 → $Version"
    $cargo = Join-Path $root 'Cargo.toml'
    (Get-Content -LiteralPath $cargo -Raw) -replace '(?m)(\[workspace\.package\][\s\S]*?version = ")[^"]+(")', "`${1}$Version`${2}" |
        Set-Content -LiteralPath $cargo -NoNewline -Encoding utf8

    $conf = Join-Path $root 'app\src-tauri\tauri.conf.json'
    (Get-Content -LiteralPath $conf -Raw) -replace '("version":\s*")[^"]+(")', "`${1}$Version`${2}" |
        Set-Content -LiteralPath $conf -NoNewline -Encoding utf8

    # 界面上那行版本号由后端 app_version 写进 #abVer（关于窗口），index.html 里不再有硬编码文本
}

# 2. 编译（exe 被占用会失败，先停掉正在跑的实例）
if (-not $SkipBuild) {
    Say '编译 release'
    Get-Process KikiMail -ErrorAction SilentlyContinue | Stop-Process -Force
    if ($DryRun) { Write-Host '  (dry-run) cargo build --release -p kikimail-rs' }
    else {
        cargo build --release -p kikimail-rs
        if ($LASTEXITCODE -ne 0) { throw '编译失败' }
    }
}

# 3. 打包：exe + 说明，zip 里不带任何本机路径
if (-not (Test-Path -LiteralPath $exe) -and -not $DryRun) { throw "找不到 $exe" }
Say '打包'
if (-not $DryRun) {
    Remove-Item -LiteralPath $packDir -Recurse -Force -ErrorAction SilentlyContinue
    New-Item -ItemType Directory -Force -Path $packDir | Out-Null
    Copy-Item -LiteralPath $exe -Destination (Join-Path $packDir 'KikiMail.exe')
    $readme = @"
KikiMail 奇奇邮 $Version

双击 KikiMail.exe 直接运行，无需安装（Win10/11 自带 WebView2）。

第一次用
  点左下角「+ 账户」添加邮箱：
    · live.com / outlook / hotmail：点「用微软账号登录」，按提示在浏览器里
      输入 8 位码并同意，不用填密码。
    · QQ / 163：填邮箱 + 授权码（邮箱网页版设置里开 IMAP 后拿到）。
    · Gmail：填邮箱 + 应用专用密码。
  IMAP / SMTP 服务器留空会自动按域名推断。

打开就在「常用收件箱」
  侧栏账户行尾点 ★，标成常用；打开软件默认停在常用收件箱，那里只聚合 ★ 账户。
  设置 → 常规：「常用收件箱间隔」默认 30 秒（比整轮快），勾上「挂 IMAP IDLE 长连接」
  新信几十秒内就推过来（Gmail 实测 20~50 秒），平时每 5 分钟兜底收一次。

窗口
  默认屏幕居中、两栏；点开邮件才向右展开阅读栏（列表不被压缩，整体仍然居中）。
  栏宽拖乱了：设置 → 窗口与外观 → 恢复默认窗口布局。

数据在哪
  %APPDATA%\KikiMail\ 下（想换位置：设环境变量 KIKIMAIL_HOME）。
  同机可以和别的邮箱客户端并存，互不影响。

快捷键（设置 → 快捷键 里每条都能改，两列一屏、不用滚动）
  Ctrl+N 写信   Ctrl+R 回复   Ctrl+Shift+R 回复全部   Ctrl+Shift+F 转发
  Ctrl+Enter 快速回复发送   F5 收取   Ctrl+F 搜索   Ctrl+, 设置
  Ctrl+L 锁定   Ctrl+Q 退出   F1 快捷键表   j / k 上下走一封
  Ctrl+Shift+D 切亮 / 暗

能干什么
  · 列表里任意一行点右键：已读、星标、移动到…、归档、删除（删整组也行）、
    翻译、朗读、长截图、导出 PDF、复制主题
  · 侧栏账号名可以拖着换顺序，松手就记住
  · 只有收件箱里的新邮件才弹 Windows 通知（垃圾、已删除不提醒，设置里能关）
"@
    Set-Content -LiteralPath (Join-Path $packDir '说明.txt') -Value $readme -Encoding utf8
    Remove-Item -LiteralPath $zipVer, $zipLatest -Force -ErrorAction SilentlyContinue
    Compress-Archive -Path (Join-Path $packDir '*') -DestinationPath $zipVer -Force
    Copy-Item -LiteralPath $zipVer -Destination $zipLatest
    Say ("zip " + [math]::Round((Get-Item -LiteralPath $zipVer).Length / 1MB, 2) + ' MB')
}

# 3b. 安卓包：有就跟着一起发（apk 由 kikimail-py\android\build.ps1 产出）
$apkSrc = Join-Path $root "kikimail-py\android\dist\KikiMail-$Version.apk"
$apkVer = Join-Path $root "dist\KikiMail-$Version.apk"
$apkLatest = Join-Path $root 'dist\KikiMail.apk'
$hasApk = Test-Path -LiteralPath $apkSrc
if ($hasApk -and -not $DryRun) {
    Remove-Item -LiteralPath $apkVer, $apkLatest -Force -ErrorAction SilentlyContinue
    Copy-Item -LiteralPath $apkSrc -Destination $apkVer
    Copy-Item -LiteralPath $apkSrc -Destination $apkLatest
    Say ("apk " + [math]::Round((Get-Item -LiteralPath $apkVer).Length / 1KB, 1) + ' KB')
}
elseif (-not $hasApk) { Say '没有这一版的 apk，只发 Windows 包' }

$assets = @($zipVer, $zipLatest)
if ($hasApk -and -not $DryRun) { $assets += @($apkVer, $apkLatest) }

# 4. 提交 + 双推
Say '提交并推送两端'
if ($DryRun) { Write-Host "  (dry-run) git commit -m `"$Message`" && push origin/gitee main + tag $tag" }
else {
    # 推送走带令牌的临时 URL：不写进 remote 配置，也不留在仓库里
    $ghUrl = if ($env:GITHUB_TOKEN) { "https://x-access-token:$($env:GITHUB_TOKEN)@github.com/$ghRepo.git" } else { "https://github.com/$ghRepo.git" }
    $gtUrl = if ($env:GITEE_TOKEN) { "https://$($env:GITEE_USER):$($env:GITEE_TOKEN)@gitee.com/$gtRepo.git" } else { "https://gitee.com/$gtRepo.git" }

    git add -A
    git -c user.name=vuens -c user.email=vuens@users.noreply.github.com commit -q -m $Message
    git push $ghUrl main
    if ($LASTEXITCODE -ne 0) { throw 'GitHub 推送失败' }
    git push $gtUrl main
    if ($LASTEXITCODE -ne 0) { throw 'Gitee 推送失败' }

    git tag -f -a $tag -m "$Version" 2>$null
    if ($LASTEXITCODE -ne 0) { git tag -f $tag }
    git push -f $ghUrl $tag
    git push -f $gtUrl $tag

    $local = (git rev-parse HEAD).Trim()
    $gh = (git ls-remote $ghUrl main) -split "`t" | Select-Object -First 1
    $gt = (git ls-remote $gtUrl main) -split "`t" | Select-Object -First 1
    Say "sha local=$($local.Substring(0,7)) github=$($gh.Substring(0,7)) gitee=$($gt.Substring(0,7))"
    if ($local -ne $gh -or $local -ne $gt) { throw '两端 sha 对不上，排查后再重跑' }
}

# 5. 建 Release（两端各含带版本号的正身 + 不带版本号的 latest 副本）
if (-not $SkipRelease -and -not $DryRun) {
    Say "建 Release $tag"
    $notes = "$Message`n`n包内含 KikiMail.exe（双击即用，Win10/11 自带 WebView2）与 说明.txt；安卓版见 KikiMail-$Version.apk（Android 8.0+）。数据在 %APPDATA%\KikiMail\。"
    $ghHeaders = @{ Authorization = "Bearer $env:GITHUB_TOKEN"; 'User-Agent' = 'vuens'; Accept = 'application/vnd.github+json' }
    $rel = Invoke-RestMethod -Method Post -Uri "https://api.github.com/repos/$ghRepo/releases" -Headers $ghHeaders `
        -Body (@{ tag_name = $tag; name = $tag; body = $notes; target_commitish = 'main' } | ConvertTo-Json) -ContentType 'application/json'
    foreach ($f in $assets) {
        $n = Split-Path -Leaf $f
        $ctype = if ($n -like '*.apk') { 'application/vnd.android.package-archive' } else { 'application/zip' }
        Invoke-RestMethod -Method Post -Uri "https://uploads.github.com/repos/$ghRepo/releases/$($rel.id)/assets?name=$n" `
            -Headers @{ Authorization = "Bearer $env:GITHUB_TOKEN"; 'User-Agent' = 'vuens'; 'Content-Type' = $ctype } -InFile $f | Out-Null
    }
    Say 'GitHub Release 完成'

    $gtHeaders = @{ Authorization = "token $env:GITEE_TOKEN"; 'Content-Type' = 'application/json' }
    $rel2 = Invoke-RestMethod -Method Post -Uri "https://gitee.com/api/v5/repos/$gtRepo/releases" -Headers $gtHeaders `
        -Body (@{ tag_name = $tag; name = $tag; body = $notes; target_commitish = 'main'; prerelease = $false } | ConvertTo-Json)
    foreach ($f in $assets) {
        Invoke-RestMethod -Method Post -Uri "https://gitee.com/api/v5/repos/$gtRepo/releases/$($rel2.id)/attach_files" `
            -Headers @{ Authorization = "token $env:GITEE_TOKEN" } -Form @{ file = (Get-Item -LiteralPath $f) } | Out-Null
    }
    Say 'Gitee Release 完成'
    Say '提醒：两端 Release 只留最近几个（GitHub 6 个、Gitee 4 个，latest 副本只挂最新一版）'
}
Say '完成'
