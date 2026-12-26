<#
.SYNOPSIS
    打包 KikiMail Windows 版：PyInstaller 出单文件 exe，输出到 release 目录并压成 zip。

.EXAMPLE
    pwsh -File build.ps1
    pwsh -File build.ps1 -NoZip
#>
[CmdletBinding()]
param(
    [string]$Version = "",
    [switch]$NoZip,
    [switch]$SkipTest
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

    if (-not $SkipTest) {
        Write-Host "==> 自检"
        python -m tests.selftest
        if ($LASTEXITCODE -ne 0) { throw "自检未通过，停止打包" }
    }

    Write-Host "==> PyInstaller"
    python -m PyInstaller --noconfirm --clean --onefile --windowed --name KikiMail `
        --icon "assets\kikimail.ico" `
        --add-data "assets;assets" `
        --exclude-module tkinter --exclude-module PyQt6.QtWebEngineCore `
        --exclude-module PyQt6.QtWebEngineWidgets --exclude-module PyQt6.QtQml `
        main.py
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller 打包失败" }

    $releaseRoot = Join-Path $here "release"
    $outDir = Join-Path $releaseRoot "KikiMail-$Version-win64"
    if (Test-Path -LiteralPath $outDir) { Remove-Item -LiteralPath $outDir -Recurse -Force }
    New-Item -ItemType Directory -Path $outDir -Force | Out-Null
    Copy-Item -LiteralPath (Join-Path $here "dist\KikiMail.exe") -Destination $outDir
    Copy-Item -LiteralPath (Join-Path $here "README.md") -Destination $outDir -ErrorAction SilentlyContinue
    Copy-Item -LiteralPath (Join-Path $here "LICENSE") -Destination $outDir -ErrorAction SilentlyContinue

    $size = [math]::Round((Get-Item -LiteralPath (Join-Path $outDir "KikiMail.exe")).Length / 1MB, 1)
    Write-Host "==> exe 大小 $size MB"

    if (-not $NoZip) {
        $zip = Join-Path $releaseRoot "KikiMail-$Version-win64.zip"
        if (Test-Path -LiteralPath $zip) { Remove-Item -LiteralPath $zip -Force }
        Compress-Archive -Path (Join-Path $outDir "*") -DestinationPath $zip
        Write-Host "==> zip $zip"
    }

    Write-Host ""
    Write-Host "BUILD-OK  $outDir"
}
finally {
    Pop-Location
}
