# 编译无边框窗口外挂（kiframe.dll）。
# 用法：pwsh -NoProfile -File .\native\build-kiframe.ps1
#
# 优先用 Rust（native/kiframe 里的 crate，cargo 出 cdylib）；本机没有 cargo 时退回 VS 2022
# 的 cl.exe 编 native/kiframe.c。两条路都只认同一个 DLL 名与同一套导出，Python 侧不用改。
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path

$vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
if (-not (Test-Path $vswhere)) { throw "找不到 vswhere，先装 Visual Studio 生成工具 2022" }
$vs = & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (-not $vs) { throw "找不到带 C++ 工具的 Visual Studio" }
$vcvars = Join-Path $vs "VC\Auxiliary\Build\vcvars64.bat"
if (-not (Test-Path $vcvars)) { throw "找不到 vcvars64.bat：$vcvars" }

$cargo = Get-Command cargo -ErrorAction SilentlyContinue
if (-not $cargo) {
    foreach ($p in @("$env:CARGO_HOME\bin\cargo.exe", "$env:USERPROFILE\.cargo\bin\cargo.exe")) {
        if ($p -and (Test-Path -LiteralPath $p)) { $cargo = $p; break }
    }
}

if ($cargo) {
    Write-Host "==> cargo 编 Rust 版 kiframe"
    Push-Location (Join-Path $here "kiframe")
    try {
        $cmd = 'call "{0}" >nul && "{1}" build --release' -f $vcvars, $cargo
        cmd /c $cmd
        if ($LASTEXITCODE -ne 0) { throw "cargo 退出码 $LASTEXITCODE" }
        $built = Join-Path $here "kiframe\target\release\kiframe.dll"
        if (-not (Test-Path -LiteralPath $built)) { throw "cargo 没产出 kiframe.dll" }
        Copy-Item -LiteralPath $built -Destination (Join-Path $here "kiframe.dll") -Force
    } finally {
        Pop-Location
    }
} else {
    Write-Host "==> 没有 cargo，用 cl 编 C 版 kiframe"
    Push-Location $here
    try {
        $cmd = 'call "{0}" >nul && cl /nologo /utf-8 /O2 /W3 /LD /Fe:kiframe.dll kiframe.c /link user32.lib' -f $vcvars
        cmd /c $cmd
        if ($LASTEXITCODE -ne 0) { throw "cl 退出码 $LASTEXITCODE" }
    } finally {
        Pop-Location
        Remove-Item (Join-Path $here "kiframe.obj"), (Join-Path $here "kiframe.exp"),
            (Join-Path $here "kiframe.lib") -ErrorAction SilentlyContinue
    }
}

$dll = Join-Path $here "kiframe.dll"
if (-not (Test-Path $dll)) { throw "没生成 kiframe.dll" }
$size = (Get-Item $dll).Length
Write-Host "==> kiframe.dll 生成完毕，$([math]::Round($size / 1kb, 1)) KB"
