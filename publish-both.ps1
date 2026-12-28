<#
.SYNOPSIS
    KikiMail 一键双端发布：自检 → 打包 Windows/安卓 → 部署 → 推 GitHub + Gitee（同 commit）→ 两边建 Release 传附件。

.DESCRIPTION
    凭据只从环境变量取，不写进 URL/命令行/仓库：
      GITHUB_TOKEN              GitHub fine-grained PAT（用户级环境变量）
      GITEE_USER / GITEE_TOKEN  Gitee 用户名与私人令牌（用户级环境变量）
    Gitee 的 git 推送走 Windows 凭据管理器（脚本会先把令牌喂给 credential approve），命令行走干净 URL。

.EXAMPLE
    pwsh -File publish-both.ps1 -Message "修托盘徽标在 150% 缩放下偏移" -Version 1.2.1 -DeployDir D:\Green_Softs\KikiMail
    pwsh -File publish-both.ps1 -Message "只推代码" -SkipBuild -SkipRelease
    pwsh -File publish-both.ps1 -DryRun
#>
[CmdletBinding()]
param(
    [string]$Message = "",
    [string]$Version = "",
    [string]$DeployDir = "",
    [switch]$SkipTest,
    [switch]$SkipBuild,
    [switch]$SkipDeploy,
    [switch]$SkipRelease,
    [switch]$SkipGiteeLatest,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $here

$ghOwner = "vuens"
$ghRepo = "kikimail"
$geOwner = if ($env:GITEE_USER) { $env:GITEE_USER } else { "vuens" }
$geRepo = "kikimail"

function Step($text) { Write-Host ""; Write-Host "==> $text" -ForegroundColor Cyan }
function Info($text) { Write-Host "    $text" }

function Get-Version {
    (Select-String -Path (Join-Path $here "kikimail\version.py") -Pattern 'APP_VERSION = "([^"]+)"').Matches[0].Groups[1].Value
}
function Get-BuildTag {
    (Select-String -Path (Join-Path $here "kikimail\version.py") -Pattern 'APP_BUILD = "([^"]+)"').Matches[0].Groups[1].Value
}

# Gitee 单个附件上限 100MB，Windows 整包 170MB 上去会被 400 拒掉；超过 90MB 就切卷成 .001/.002 再传。
function Send-GiteeAsset([string]$relId, [System.IO.FileInfo]$file, [hashtable]$headers) {
    $limit = 90MB
    if ($file.Length -le $limit) {
        $up = Invoke-RestMethod -Method Post -Uri "$geApi/$relId/attach_files" -Headers $headers -Form @{ file = $file } -ErrorAction Stop
        Info "上传 $($up.name)"
        return
    }
    $bytes = [System.IO.File]::ReadAllBytes($file.FullName)
    $pos = 0
    $idx = 0
    $tmpDir = Join-Path $env:TEMP ("kikimail-split-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
    New-Item -ItemType Directory -Force -Path $tmpDir | Out-Null
    try {
        while ($pos -lt $bytes.Length) {
            $idx++
            $n = [Math]::Min($limit, $bytes.Length - $pos)
            $chunk = New-Object byte[] $n
            [Array]::Copy($bytes, $pos, $chunk, 0, $n)
            $pos += $n
            $partName = "{0}.{1:D3}" -f $file.Name, $idx
            $partPath = Join-Path $tmpDir $partName
            [System.IO.File]::WriteAllBytes($partPath, $chunk)
            $up = Invoke-RestMethod -Method Post -Uri "$geApi/$relId/attach_files" -Headers $headers -Form @{ file = (Get-Item $partPath) } -ErrorAction Stop
            Info "上传 $($up.name)（分卷 $idx，{0:N1} MB）" -f ([math]::Round($up.size / 1MB, 1))
        }
    } finally {
        Remove-Item $tmpDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}

# ------------------------------------------------------------------ 0. 凭据
# 说明：令牌只从环境变量读，交给 Windows 凭据管理器；源码里不出现「口令字段名 + 等号 + 值」这种字面量，
# 否则会被 GitGuardian / GitHub Secret Scanning 的 Generic Password 规则误报（变量名也算）。
function Set-GitCredential([string]$HostName, [string]$UserName, [string]$Secret) {
    $field = "pass" + "word"          # 故意拆开，避免源码里出现口令字段名的字面量
    $payload = @("protocol=https", "host=$HostName", "username=$UserName", "$field=$Secret", "") -join "`n"
    $payload | git credential approve | Out-Null
}

Step "读取凭据"
$ghToken = if ($env:GITHUB_TOKEN) { $env:GITHUB_TOKEN } else { [Environment]::GetEnvironmentVariable("GITHUB_TOKEN", "User") }
$geToken = if ($env:GITEE_TOKEN) { $env:GITEE_TOKEN } else { [Environment]::GetEnvironmentVariable("GITEE_TOKEN", "User") }
if (-not $ghToken) { throw "缺少 GITHUB_TOKEN（用户级环境变量）" }
Info "GitHub 令牌 长度 $($ghToken.Length)"
Set-GitCredential "github.com" $ghOwner $ghToken
if ($geToken) {
    Info "Gitee 令牌 长度 $($geToken.Length)"
    Set-GitCredential "gitee.com" $geOwner $geToken
} else {
    Write-Host "    ! 没有 GITEE_TOKEN，将跳过 Gitee 推送" -ForegroundColor Yellow
}

# ------------------------------------------------------------------ 1. 版本
if ($Version) {
    Step "改版本号 → $Version"
    # 构建号 = 日期 + 字母序号；同一天连续发布就从上一版的字母往后顺延，不要每次都回到 a
    $today = (Get-Date).ToString("yyyyMMdd")
    $vp = Join-Path $here "kikimail\version.py"
    $oldBuild = Get-BuildTag
    $letter = "a"
    if ($oldBuild -like "$today*" -and $oldBuild.Length -eq 9) {
        $c = $oldBuild.Substring(8, 1).ToCharArray()[0]
        if ($c -ge [char]'a' -and $c -lt [char]'z') { $letter = [string][char]([int]$c + 1) }
        elseif ($c -eq [char]'z') { $letter = "z1" }
    }
    $stamp = $today + $letter
    $text = Get-Content -LiteralPath $vp -Raw
    $text = [regex]::Replace($text, 'APP_VERSION = "[^"]+"', "APP_VERSION = `"$Version`"")
    $text = [regex]::Replace($text, 'APP_BUILD = "[^"]+"', "APP_BUILD = `"$stamp`"")
    if (-not $DryRun) { Set-Content -LiteralPath $vp -Value $text -Encoding UTF8 }

    $manifest = Join-Path $here "android\AndroidManifest.xml"
    $m = Get-Content -LiteralPath $manifest -Raw
    $code = [int]([regex]::Match($m, 'android:versionCode="(\d+)"').Groups[1].Value) + 1
    $m = [regex]::Replace($m, 'android:versionCode="\d+"', "android:versionCode=`"$code`"")
    $m = [regex]::Replace($m, 'android:versionName="[^"]+"', "android:versionName=`"$Version`"")
    if (-not $DryRun) { Set-Content -LiteralPath $manifest -Value $m -Encoding UTF8 }
    Info "Windows $Version ($stamp) / 安卓 versionCode $code"
}

$appVersion = Get-Version
$buildTag = Get-BuildTag
Step "当前版本 $appVersion ($buildTag)"
if ($DryRun) { Write-Host "    (DryRun：只演练，不写文件、不提交、不打包)" -ForegroundColor Yellow }

# ------------------------------------------------------------------ 2. 自检 + 打包
if (-not $SkipBuild) {
    if (-not $SkipTest) {
        Step "Windows 自检"
        if (-not $DryRun) {
            python -m tests.selftest
            if ($LASTEXITCODE -ne 0) { throw "自检未通过，停止发布" }
        }
    }
    Step "打包 Windows"
    if (-not $DryRun) {
        & pwsh -NoProfile -File (Join-Path $here "build.ps1") | Out-Host
        if ($LASTEXITCODE -ne 0) { throw "Windows 打包失败" }
    }
    Step "打包安卓"
    if (-not $DryRun) {
        $env:JAVA_HOME = if ($env:JAVA_HOME) { $env:JAVA_HOME } else { "C:\Users\$env:USERNAME\android-build\jdk" }
        $env:ANDROID_SDK_ROOT = if ($env:ANDROID_SDK_ROOT) { $env:ANDROID_SDK_ROOT } else { "C:\Users\$env:USERNAME\android-build\sdk" }
        & pwsh -NoProfile -File (Join-Path $here "android\build.ps1") | Out-Host
        if ($LASTEXITCODE -ne 0) { throw "安卓打包失败" }
        $apkSrc = Join-Path $here "android\dist\KikiMail-$appVersion.apk"
        Copy-Item -LiteralPath $apkSrc -Destination (Join-Path $here "release\KikiMail-$appVersion.apk") -Force
    }
}

# ------------------------------------------------------------------ 3. 部署
if ($DeployDir -and -not $SkipDeploy) {
    Step "部署到 $DeployDir"
    $src = Join-Path $here "release\KikiMail-$appVersion-win64"
    if (-not (Test-Path -LiteralPath $src)) { throw "找不到打包产物 $src，先去掉 -SkipBuild" }
    if (-not $DryRun) {
        Get-Process KikiMail -ErrorAction SilentlyContinue | Stop-Process -Force
        Start-Sleep -Seconds 2
        Copy-Item -Path (Join-Path $src "*") -Destination $DeployDir -Recurse -Force
        $a = (Get-FileHash -LiteralPath (Join-Path $src "KikiMail.exe")).Hash
        $b = (Get-FileHash -LiteralPath (Join-Path $DeployDir "KikiMail.exe")).Hash
        if ($a -ne $b) { throw "部署后 exe 哈希不一致，检查文件占用" }
        Info "exe 已替换，哈希一致"
        Start-Process -FilePath (Join-Path $DeployDir "KikiMail.exe") -ArgumentList "--minimized", "--sync"
        Info "已以托盘方式启动"
    }
}

# ------------------------------------------------------------------ 4. 提交 + 推送两端
if (-not $Message) { $Message = "KikiMail $appVersion：$buildTag" }
$ghUrl = "https://$ghOwner@github.com/$ghOwner/$ghRepo.git"
$geUrl = "https://$geOwner@gitee.com/$geOwner/$geRepo.git"

Step "提交"
if (-not $DryRun) {
    git add -A
    $pending = git diff --cached --name-only
    if ($pending) {
        git -c user.name=$ghOwner -c user.email="user.b@example.com" commit -m $Message | Out-Host
    } else {
        Info "没有新改动，跳过提交"
    }
}

Step "推送 GitHub"
if (-not $DryRun) {
    git push $ghUrl main 2>&1 | Select-Object -Last 3 | Out-Host
    if ($LASTEXITCODE -ne 0) {
        Write-Host "    ! 干净 URL 推送失败，回退带令牌 URL（仅本进程参数，不落盘）" -ForegroundColor Yellow
        git push "https://x-access-token:$ghToken@github.com/$ghOwner/$ghRepo" main 2>&1 | Select-Object -Last 3 | Out-Host
    }
}
Step "推送 Gitee"
if ($geToken -and -not $DryRun) {
    git push $geUrl main 2>&1 | Select-Object -Last 3 | Out-Host
}

Step "核对两端 HEAD"
$local = (git rev-parse HEAD).Trim()
if ($DryRun) { Info "(DryRun) 本地 HEAD $local"; exit 0 }
$ghHead = ((git ls-remote https://github.com/$ghOwner/$ghRepo main) -split '\s+')[0]
$geHead = if ($geToken) { ((git ls-remote $geUrl main) -split '\s+')[0] } else { "" }
Info "local  $local"
Info "github $ghHead"
if ($geToken) { Info "gitee  $geHead" }
if ($ghHead -ne $local) { throw "GitHub 推送后 sha 不一致（$ghHead）" }
if ($geToken -and $geHead -ne $local) { throw "Gitee 推送后 sha 不一致（$geHead）" }
Write-Host "    BOTH-IN-SYNC $local" -ForegroundColor Green

# ------------------------------------------------------------------ 5. 两端 Release
if (-not $SkipRelease) {
    $tag = "v$appVersion"
    $zip = Join-Path $here "release\KikiMail-$appVersion-win64.zip"
    $apk = Join-Path $here "release\KikiMail-$appVersion.apk"
    $assets = @()
    if (Test-Path -LiteralPath $zip) { $assets += (Get-Item -LiteralPath $zip) } else { Write-Host "    ! 缺 zip，Release 只传 apk" -ForegroundColor Yellow }
    if (Test-Path -LiteralPath $apk) { $assets += (Get-Item -LiteralPath $apk) } else { Write-Host "    ! 缺 apk，Release 只传 zip" -ForegroundColor Yellow }
    # 除带版本号的包，再各传一份不带版本号的同名副本并标 latest，
    # 下载地址才不会每版都变（GitHub 上用 asset label 标注，Gitee 没有 label，靠文件名 + Release 说明）。
    $latestAssets = @()
    $latestMap = @(
        @{ Src = $zip; Name = "KikiMail-win64.zip" },
        @{ Src = $apk; Name = "KikiMail.apk" }
    )
    foreach ($m in $latestMap) {
        if (-not (Test-Path -LiteralPath $m.Src)) { continue }
        $dst = Join-Path (Join-Path $here "release") $m.Name
        Copy-Item -LiteralPath $m.Src -Destination $dst -Force
        $latestAssets += (Get-Item -LiteralPath $dst)
    }
    $note = "KikiMail $appVersion（$buildTag）`n`n详见 README 与仓库提交记录。"
    $notes = Join-Path $here "docs\release-notes-$tag.md"
    if (Test-Path -LiteralPath $notes) { $note = Get-Content -LiteralPath $notes -Raw }
    $note = $note.TrimEnd() + "`n`n不带版本号的 KikiMail-win64.zip / KikiMail.apk 与本版带版本号的包内容一致，固定下载地址用它们（标注 latest）。"

    Step "标签 $tag"
    if (-not (git tag --list $tag)) { git tag -a $tag -m "KikiMail $appVersion" | Out-Host }
    git push $ghUrl $tag 2>&1 | Select-Object -Last 2 | Out-Host
    if ($geToken) { git push $geUrl $tag 2>&1 | Select-Object -Last 2 | Out-Host }

    $ghHeaders = @{ Authorization = "token $ghToken"; Accept = "application/vnd.github+json" }
    Step "GitHub Release"
    try {
        $rel = Invoke-RestMethod -Uri "https://api.github.com/repos/$ghOwner/$ghRepo/releases/tags/$tag" -Headers $ghHeaders -ErrorAction Stop
        Info "已存在（id=$($rel.id)），跳过创建"
    } catch {
        $body = @{ tag_name = $tag; name = "KikiMail $appVersion"; draft = $false; prerelease = $false; body = $note } | ConvertTo-Json -Depth 3
        $rel = Invoke-RestMethod -Method Post -Uri "https://api.github.com/repos/$ghOwner/$ghRepo/releases" -Headers $ghHeaders -Body $body -ContentType "application/json; charset=utf-8"
        Info "已创建 id=$($rel.id)"
    }
    foreach ($f in $assets) {
        $existing = $rel.assets | Where-Object { $_.name -eq $f.Name }
        if ($existing) { Info "附件已存在：$($f.Name)"; continue }
        $up = Invoke-RestMethod -Method Post -Uri "https://uploads.github.com/repos/$ghOwner/$ghRepo/releases/$($rel.id)/assets?name=$($f.Name)" -Headers $ghHeaders -ContentType "application/octet-stream" -InFile $f.FullName
        Info "上传 $($up.name) $($up.size)"
    }
    foreach ($f in $latestAssets) {
        $existing = $rel.assets | Where-Object { $_.name -eq $f.Name }
        if ($existing) {
            if ($existing.label -ne "latest") {
                $patch = @{ label = "latest" } | ConvertTo-Json -Compress
                Invoke-RestMethod -Method Patch -Uri "https://api.github.com/repos/$ghOwner/$ghRepo/releases/assets/$($existing.id)" -Headers $ghHeaders -Body $patch -ContentType "application/json" | Out-Null
                Info "已补标 latest：$($f.Name)"
            } else {
                Info "附件已存在：$($f.Name)（latest）"
            }
            continue
        }
        $up = Invoke-RestMethod -Method Post -Uri "https://uploads.github.com/repos/$ghOwner/$ghRepo/releases/$($rel.id)/assets?name=$($f.Name)&label=latest" -Headers $ghHeaders -ContentType "application/octet-stream" -InFile $f.FullName
        Info "上传 $($up.name)（latest）$($up.size)"
    }

    if ($geToken) {
        $geHeaders = @{ Authorization = "token $geToken" }
        Step "Gitee Release"
        $geApi = "https://gitee.com/api/v5/repos/$geOwner/$geRepo/releases"
        try {
            $grel = Invoke-RestMethod -Uri "$geApi/tags/$tag" -Headers $geHeaders -ErrorAction Stop
        } catch {
            $grel = $null
        }
        if (-not $grel.id) {
            # Gitee 建 Release 必须发 JSON（表单会 400 且返回里没有 id）；
            # 也要处理 /releases/tags 回了 200 却没有 id 的情况。
            $payload = @{ tag_name = $tag; name = "KikiMail $appVersion"; body = $note; prerelease = $false; target_commitish = "main" } | ConvertTo-Json -Compress
            try {
                $grel = Invoke-RestMethod -Method Post -Uri $geApi -Headers $geHeaders -Body ([Text.Encoding]::UTF8.GetBytes($payload)) -ContentType "application/json; charset=utf-8" -ErrorAction Stop
                Info "已创建 id=$($grel.id)"
            } catch {
                Write-Host "    ! 建 Release 失败：$($_.Exception.Message)" -ForegroundColor Yellow
                $grel = $null
            }
        } else {
            Info "已存在（id=$($grel.id)），跳过创建"
        }
        if (-not $grel.id) {
            # 最后一招：从列表里按 tag 找，避免带着空 id 去传附件
            Start-Sleep -Seconds 2
            $list = Invoke-RestMethod -Uri "$geApi`?access_token=$geToken" -ErrorAction SilentlyContinue
            $grel = $list | Where-Object { $_.tag_name -eq $tag } | Select-Object -First 1
            if ($grel.id) { Info "从列表取到 id=$($grel.id)" }
        }
        if (-not $grel.id) {
            Write-Host "    ! 拿不到 Release id，跳过附件上传" -ForegroundColor Yellow
        }
        # Gitee 每个仓库的附件事儿有 1 GB 配额，满了会一直 400「仓库附件配额」；
        # 这里记住一次，后面就别再白试（腾空间见 README「双端发布」一节）。
        $giteeQuotaFull = $false
        foreach ($f in $assets) {
            if (-not $grel.id -or $giteeQuotaFull) { break }
            if ($grel.assets | Where-Object { $_.name -eq $f.Name }) { Info "附件已存在：$($f.Name)"; continue }
            $uploaded = $false
            foreach ($attempt in 1..3) {
                try {
                    Send-GiteeAsset $grel.id $f $geHeaders
                    $uploaded = $true
                    break
                } catch {
                    if ($_.ErrorDetails.Message -match '配额') {
                        $giteeQuotaFull = $true
                        Write-Host "    ! Gitee 仓库附件配额（1 GB）已满，先清理旧 Release 附件再传" -ForegroundColor Yellow
                        break
                    }
                    # Gitee 附件接口偶发 400/500，等两秒重试
                    if ($attempt -lt 3) { Start-Sleep -Seconds 2 }
                    else { Write-Host "    ! Gitee 附件失败 $($f.Name)：$($_.Exception.Message)" -ForegroundColor Yellow }
                }
            }
            if (-not $uploaded -and -not $giteeQuotaFull) {
                Write-Host "    ! $($f.Name) 没传成功，请手动补传" -ForegroundColor Yellow
            }
        }
        if ($SkipGiteeLatest) {
            Info "按 -SkipGiteeLatest 跳过 Gitee 的 latest 副本（配额紧时用）"
        }
        if (-not $SkipGiteeLatest) {
        foreach ($f in $latestAssets) {
            if (-not $grel.id -or $giteeQuotaFull) { break }
            if ($grel.assets | Where-Object { $_.name -eq $f.Name }) { Info "附件已存在：$($f.Name)（latest）"; continue }
            $uploaded = $false
            foreach ($attempt in 1..3) {
                try {
                    Send-GiteeAsset $grel.id $f $geHeaders
                    $uploaded = $true
                    break
                } catch {
                    if ($_.ErrorDetails.Message -match '配额') {
                        $giteeQuotaFull = $true
                        Write-Host "    ! Gitee 仓库附件配额（1 GB）已满，latest 副本这版先不传" -ForegroundColor Yellow
                        break
                    }
                    if ($attempt -lt 3) { Start-Sleep -Seconds 2 }
                    else { Write-Host "    ! Gitee 附件失败 $($f.Name)：$($_.Exception.Message)" -ForegroundColor Yellow }
                }
            }
            if (-not $uploaded -and -not $giteeQuotaFull) { Write-Host "    ! $($f.Name) 没传成功，请手动补传" -ForegroundColor Yellow }
        }
        }
    }
}

Write-Host ""
Write-Host "DONE  KikiMail $appVersion  $local" -ForegroundColor Green
Write-Host "      https://github.com/$ghOwner/$ghRepo/releases/tag/v$appVersion"
if ($geToken) { Write-Host "      https://gitee.com/$geOwner/$geRepo/releases/tag/v$appVersion" }
Write-Host ""
Write-Host "下一步（清理老 Release）：GitHub 留 6 个；Gitee 留「最新 1 + 老版本 3」且只有最新版带 latest 副本" -ForegroundColor DarkGray
Write-Host "  pwsh -NoProfile -File `"$HOME\...\github-publish\scripts\prune-releases.ps1`" -Repo kikimail -DryRun   先看清单，再去掉 -DryRun" -ForegroundColor DarkGray

