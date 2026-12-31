<#
.SYNOPSIS
    打包 KikiMail Windows 版：PyInstaller 出目录版（onedir），输出到 release 目录并压成 zip。

    目录版：exe 与 Chromium 内核同目录，启动两三秒；单文件版每次启动都要把
    170MB 解到临时目录，得二十秒，所以从 1.4.51 起改成目录版发布。

.EXAMPLE
    pwsh -File build.ps1
    pwsh -File build.ps1 -NoZip
    pwsh -File build.ps1 -OneFile      # 需要单文件 exe 时
    pwsh -File build.ps1 -DropSoftwareGL   # 再剃掉 19.7MB 的软件 OpenGL 兜底（虚拟机/无显卡驱动机器会起不来）
#>
[CmdletBinding()]
param(
    [string]$Version = "",
    [switch]$NoZip,
    [switch]$SkipTest,
    [switch]$OneFile,
    [switch]$DropSoftwareGL
)

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Push-Location $here
try {
    if (-not $Version) {
        $Version = (Select-String -Path (Join-Path $here "kikimail\version.py") -Pattern 'APP_VERSION = "([^"]+)"').Matches[0].Groups[1].Value
    }
    $build = (Select-String -Path (Join-Path $here "kikimail\version.py") -Pattern 'APP_BUILD = "([^"]+)"').Matches[0].Groups[1].Value
    Write-Host "打包 KikiMail $Version ($build)"

    if (-not (Test-Path -LiteralPath (Join-Path $here "assets\kikimail.ico"))) {
        Write-Host "==> 生成图标"
        python (Join-Path $here "tools\make_icon.py")
    }

    $dll = Join-Path $here "native\kiframe.dll"
    if (-not (Test-Path -LiteralPath $dll)) {
        Write-Host "==> 编译无边框窗口外挂（kiframe.dll）"
        pwsh -NoProfile -File (Join-Path $here "native\build-kiframe.ps1")
        if (-not (Test-Path -LiteralPath $dll)) { throw "kiframe.dll 没编出来" }
    }

    if (-not $SkipTest) {
        Write-Host "==> 自检"
        python -m tests.selftest
        if ($LASTEXITCODE -ne 0) { throw "自检未通过，停止打包" }
    }

    $mode = if ($OneFile) { "--onefile" } else { "--onedir" }
    Write-Host "==> PyInstaller ($mode)"
    python -m PyInstaller --noconfirm --clean $mode --windowed --name KikiMail `
        --icon "assets\kikimail.ico" `
        --add-data "assets;assets" `
        --add-binary "native\kiframe.dll;native" `
        --exclude-module tkinter --exclude-module PyQt6.QtQml `
        main.py
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller 打包失败" }

    $releaseRoot = Join-Path $here "release"
    $outDir = Join-Path $releaseRoot "KikiMail-$Version-win64"
    if (Test-Path -LiteralPath $outDir) { Remove-Item -LiteralPath $outDir -Recurse -Force }
    New-Item -ItemType Directory -Path $outDir -Force | Out-Null
    if ($OneFile) {
        Copy-Item -LiteralPath (Join-Path $here "dist\KikiMail.exe") -Destination $outDir
    }
    else {
        # dist\KikiMail\ 里是 exe + _internal（Chromium 内核全在里面）
        Copy-Item -Path (Join-Path $here "dist\KikiMail\*") -Destination $outDir -Recurse -Force
    }
    Copy-Item -LiteralPath (Join-Path $here "README.md") -Destination $outDir -ErrorAction SilentlyContinue
    Copy-Item -LiteralPath (Join-Path $here "LICENSE") -Destination $outDir -ErrorAction SilentlyContinue

    # ---- 瘦身：PyInstaller 会把 WebEngine 的调试资源和 188 个翻译一起收进来，占一半体积
    $before = [math]::Round(((Get-ChildItem -LiteralPath $outDir -Recurse -File | Measure-Object Length -Sum).Sum) / 1MB, 1)
    $qtRoot = Join-Path $outDir "_internal\PyQt6\Qt6"
    $resDir = Join-Path $qtRoot "resources"
    if (Test-Path -LiteralPath $resDir) {
        # *.debug.pak（Chromium 符号资源，仅调试用）+ devtools 前端 + debug 快照，全是运行时不读的
        Remove-Item -Path (Join-Path $resDir "*.debug.pak") -Force -ErrorAction SilentlyContinue
        Remove-Item -Path (Join-Path $resDir "qtwebengine_devtools_resources.pak") -Force -ErrorAction SilentlyContinue
        Remove-Item -Path (Join-Path $resDir "v8_context_snapshot.debug.bin") -Force -ErrorAction SilentlyContinue
    }
    $trDir = Join-Path $qtRoot "translations"
    if (Test-Path -LiteralPath $trDir) {
        # 只留中文翻译，其余 180 多个语种用不上
        Get-ChildItem -LiteralPath $trDir -File | Where-Object { $_.Name -notmatch '_zh' } |
            Remove-Item -Force -ErrorAction SilentlyContinue
        # Chromium 自带的界面语言包有 60 多种（43MB），只留简繁中文和英文
        $locDir = Join-Path $trDir "qtwebengine_locales"
        if (Test-Path -LiteralPath $locDir) {
            Get-ChildItem -LiteralPath $locDir -File |
                Where-Object { $_.Name -notmatch '^(zh-CN|zh-TW|en-US|en-GB)\.pak$' } |
                Remove-Item -Force -ErrorAction SilentlyContinue
        }
    }
    $swGl = Join-Path $outDir "_internal\PyQt6\Qt6\bin\opengl32sw.dll"
    if ($DropSoftwareGL -and (Test-Path -LiteralPath $swGl)) {
        # 软件 OpenGL 兜底，只有显卡驱动缺失的机器（部分虚拟机/远程桌面）才用得上
        Remove-Item -LiteralPath $swGl -Force
    }
    $after = [math]::Round(((Get-ChildItem -LiteralPath $outDir -Recurse -File | Measure-Object Length -Sum).Sum) / 1MB, 1)
    Write-Host ("==> 瘦身 $($before - $after) MB：$before → $after MB")

    $size = [math]::Round(((Get-ChildItem -LiteralPath $outDir -Recurse -File |
        Measure-Object Length -Sum).Sum) / 1MB, 1)
    Write-Host "==> 包大小 $size MB（解压后）"

    if (-not $NoZip) {
        $zip = Join-Path $releaseRoot "KikiMail-$Version-win64.zip"
        if (Test-Path -LiteralPath $zip) { Remove-Item -LiteralPath $zip -Force }
        # 压缩包里带一层同名文件夹，用户解压出来就是一整个程序目录
        Compress-Archive -Path $outDir -DestinationPath $zip
        $zsize = [math]::Round((Get-Item -LiteralPath $zip).Length / 1MB, 1)
        Write-Host "==> zip $zip（$zsize MB）"
    }

    Write-Host ""
    Write-Host "BUILD-OK  $outDir"
}
finally {
    Pop-Location
}
