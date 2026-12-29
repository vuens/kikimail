# 改完 app\ 里的前端（index.html / assets\*.js / assets\*.css）后必须跑这个，
# 不能直接 cargo build：tauri-build 只在 build.rs 或 tauri.conf.json 变动时才重新把
# frontendDist 嵌进 exe，否则改了半天前端页面还是旧的（症状：新加的 DOM 元素查不到）。
param([switch]$Debug, [switch]$Wait)
$root = Split-Path -Parent $PSScriptRoot
$env:PATH = "D:\Rust\cargo\bin;$env:PATH"
Set-Location (Join-Path $root 'app\src-tauri')
# 触碰 build.rs，让 build script 重跑、重新嵌入 ../ 里的前端
(Get-Item .\build.rs).LastWriteTime = Get-Date
$cargoArgs = @('build')
if (-not $Debug) { $cargoArgs += '--release' }
$out = 'D:\My\Temp\build_out.txt'
$err = 'D:\My\Temp\build_err.txt'
if ($Wait) {
  & cargo @cargoArgs 2>&1 | Tee-Object -FilePath $out
  exit $LASTEXITCODE
}
$p = Start-Process -FilePath "D:\Rust\cargo\bin\cargo.exe" -ArgumentList $cargoArgs -WorkingDirectory (Get-Location).Path `
  -RedirectStandardOutput $out -RedirectStandardError $err -WindowStyle Hidden -PassThru
Start-Sleep -Seconds 1
try { (Get-Process -Id $p.Id).PriorityClass = 'BelowNormal' } catch { }
"started pid=$($p.Id) -> 结果看 $err"
