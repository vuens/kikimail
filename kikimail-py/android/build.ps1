<#
.SYNOPSIS
    用 aapt2 + javac + d8 + apksigner 手工构建 KikiMail 安卓 APK，不依赖 Gradle 与网络。

.DESCRIPTION
    依赖：JDK 17（含 javac/keytool）、Android SDK（platforms;android-34、build-tools;34.0.0）。
    路径优先从参数读取，其次环境变量 JAVA_HOME / ANDROID_SDK_ROOT / ANDROID_HOME，最后试几个常见目录。

.EXAMPLE
    pwsh -File build.ps1
    pwsh -File build.ps1 -JavaHome D:\jdk -SdkRoot D:\android-sdk
#>
[CmdletBinding()]
param(
    [string]$JavaHome = $env:JAVA_HOME,
    [string]$SdkRoot = $(if ($env:ANDROID_SDK_ROOT) { $env:ANDROID_SDK_ROOT } else { $env:ANDROID_HOME }),
    [string]$BuildTools = "34.0.0",
    [string]$Platform = "android-34",
    [string]$VersionName = "",
    [int]$VersionCode = 0,
    [string]$MinSdk = "26",
    [string]$TargetSdk = "34"
)

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Push-Location $here
try {
    function Find-Dir([string]$given, [string[]]$candidates, [string]$probe) {
        if ($given -and (Test-Path -LiteralPath (Join-Path $given $probe))) { return (Resolve-Path -LiteralPath $given).Path }
        foreach ($c in $candidates) {
            if ($c -and (Test-Path -LiteralPath (Join-Path $c $probe))) { return (Resolve-Path -LiteralPath $c).Path }
        }
        throw "找不到包含 $probe 的目录，请用 -JavaHome / -SdkRoot 指定。已尝试：$($candidates -join '; ')"
    }

    $java = Find-Dir $JavaHome @(
        "$env:USERPROFILE\android-build\jdk",
        "$env:LOCALAPPDATA\Programs\Eclipse Adoptium\jdk-17*",
        "C:\Program Files\Eclipse Adoptium\jdk-17*",
        "C:\Program Files\Java\jdk-17*"
    ) "bin\javac.exe"

    $sdk = Find-Dir $SdkRoot @(
        "$env:USERPROFILE\android-build\sdk",
        "$env:LOCALAPPDATA\Android\Sdk",
        "C:\Android\Sdk"
    ) "build-tools\$BuildTools\aapt2.exe"

    $bt = Join-Path $sdk "build-tools\$BuildTools"
    $androidJar = Join-Path $sdk "platforms\$Platform\android.jar"
    foreach ($p in @($androidJar, (Join-Path $bt "aapt2.exe"), (Join-Path $bt "d8.bat"),
            (Join-Path $bt "zipalign.exe"), (Join-Path $bt "apksigner.bat"))) {
        if (-not (Test-Path -LiteralPath $p)) { throw "缺少构建组件：$p" }
    }

    $javac = Join-Path $java "bin\javac.exe"
    $keytool = Join-Path $java "bin\keytool.exe"
    # d8.bat / apksigner.bat 自己会找 JAVA_HOME 或 PATH 里的 java；脚本已经摸到 JDK 了，
    # 直接把这两个指过去，省得用户还得先手设环境变量（否则 d8 一步会报“JAVA_HOME is not set”）
    $env:JAVA_HOME = $java
    $env:PATH = (Join-Path $java "bin") + ";" + $env:PATH

    # 版本号默认取 AndroidManifest.xml，避免包名和清单对不上
    $manifest = Join-Path $here "AndroidManifest.xml"
    if (-not $VersionName) {
        $m = Select-String -Path $manifest -Pattern 'android:versionName="([^"]+)"'
        if ($m) { $VersionName = $m.Matches[0].Groups[1].Value } else { $VersionName = "1.0.0" }
    }
    if ($VersionCode -le 0) {
        $m = Select-String -Path $manifest -Pattern 'android:versionCode="([^"]+)"'
        if ($m) { $VersionCode = [int]$m.Matches[0].Groups[1].Value } else { $VersionCode = 1 }
    }
    Write-Host "JDK    : $java"
    Write-Host "SDK    : $sdk"
    Write-Host "版本   : $VersionName ($VersionCode)"

    $build = Join-Path $here "build"
    $dist = Join-Path $here "dist"
    foreach ($d in @($build, $dist)) {
        if (Test-Path -LiteralPath $d) { Remove-Item -LiteralPath $d -Recurse -Force }
        New-Item -ItemType Directory -Path $d | Out-Null
    }
    $classes = Join-Path $build "classes"
    $gen = Join-Path $build "gen"
    $dexDir = Join-Path $build "dex"
    foreach ($d in @($classes, $gen, $dexDir)) { New-Item -ItemType Directory -Path $d | Out-Null }

    # 1. 编译资源
    Write-Host "==> aapt2 compile"
    $resDir = Join-Path $here "app\res"
    $resZip = Join-Path $build "res.zip"
    & (Join-Path $bt "aapt2.exe") compile --dir $resDir -o $resZip
    if ($LASTEXITCODE -ne 0) { throw "aapt2 compile 失败" }

    # 2. 链接资源 + 生成 R.java
    Write-Host "==> aapt2 link"
    $unsigned = Join-Path $build "app-unsigned.apk"
    & (Join-Path $bt "aapt2.exe") link -o $unsigned -I $androidJar `
        --manifest (Join-Path $here "AndroidManifest.xml") -R $resZip --java $gen `
        --min-sdk-version $MinSdk --target-sdk-version $TargetSdk `
        --version-code $VersionCode --version-name $VersionName
    if ($LASTEXITCODE -ne 0) { throw "aapt2 link 失败" }

    # 3. javac
    Write-Host "==> javac"
    $sources = @()
    $sources += Get-ChildItem -LiteralPath (Join-Path $here "app\src") -Recurse -Filter *.java | ForEach-Object { $_.FullName }
    $sources += Get-ChildItem -LiteralPath $gen -Recurse -Filter *.java | ForEach-Object { $_.FullName }
    & $javac --release 8 -encoding UTF-8 -nowarn -classpath $androidJar -d $classes @sources
    if ($LASTEXITCODE -ne 0) { throw "javac 编译失败" }

    # 4. d8 转 dex
    Write-Host "==> d8"
    $classFiles = Get-ChildItem -LiteralPath $classes -Recurse -Filter *.class | ForEach-Object { $_.FullName }
    & (Join-Path $bt "d8.bat") --release --min-api $MinSdk --lib $androidJar --output $dexDir @classFiles
    if ($LASTEXITCODE -ne 0) { throw "d8 失败" }

    # 5. 把 classes.dex 塞进 APK
    Write-Host "==> 打包 classes.dex"
    Add-Type -AssemblyName System.IO.Compression, System.IO.Compression.FileSystem
    $zip = [System.IO.Compression.ZipFile]::Open($unsigned, [System.IO.Compression.ZipArchiveMode]::Update)
    try {
        foreach ($dex in (Get-ChildItem -LiteralPath $dexDir -Filter *.dex)) {
            $entry = $zip.CreateEntry($dex.Name, [System.IO.Compression.CompressionLevel]::Optimal)
            $stream = $entry.Open()
            $bytes = [System.IO.File]::ReadAllBytes($dex.FullName)
            $stream.Write($bytes, 0, $bytes.Length)
            $stream.Dispose()
        }
    }
    finally { $zip.Dispose() }

    # 6. 对齐
    Write-Host "==> zipalign"
    $aligned = Join-Path $build "app-aligned.apk"
    & (Join-Path $bt "zipalign.exe") -f -p 4 $unsigned $aligned
    if ($LASTEXITCODE -ne 0) { throw "zipalign 失败" }

    # 7. 签名（首次生成调试用 keystore，保存在 keystore 目录，不进仓库）
    $ksDir = Join-Path $here "keystore"
    if (-not (Test-Path -LiteralPath $ksDir)) { New-Item -ItemType Directory -Path $ksDir | Out-Null }
    $ks = Join-Path $ksDir "kikimail-debug.jks"
    if (-not (Test-Path -LiteralPath $ks)) {
        Write-Host "==> 生成签名密钥"
        & $keytool -genkeypair -keystore $ks -alias kikimail -keyalg RSA -keysize 2048 `
            -validity 10000 -storepass android -keypass android `
            -dname "CN=KikiMail, OU=KikiMail, O=KikiMail, L=CN, C=CN"
        if ($LASTEXITCODE -ne 0) { throw "keytool 生成密钥失败" }
    }

    Write-Host "==> apksigner"
    $apk = Join-Path $dist "KikiMail-$VersionName.apk"
    & (Join-Path $bt "apksigner.bat") sign --ks $ks --ks-pass pass:android --key-pass pass:android `
        --min-sdk-version $MinSdk --out $apk $aligned
    if ($LASTEXITCODE -ne 0) { throw "apksigner 签名失败" }

    Write-Host "==> 校验签名"
    & (Join-Path $bt "apksigner.bat") verify --print-certs $apk
    if ($LASTEXITCODE -ne 0) { throw "APK 签名校验失败" }

    $size = [math]::Round((Get-Item -LiteralPath $apk).Length / 1KB, 1)
    Write-Host ""
    Write-Host "BUILD-OK  $apk  ($size KB)"
}
finally {
    Pop-Location
}
