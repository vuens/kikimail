# 直接问 WebView2 要一张页面截图（走 CDP 的 Page.captureScreenshot）。
# 好处：完全不依赖窗口是否在前台、不受别的窗口遮挡、也不受 PowerShell DPI 虚拟化影响，
# 分辨率 = 页面真实像素（视口 x dpr）。做界面验收就用它。
# 前置：程序要以 $env:WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS='--remote-debugging-port=9333' 启动。
param(
    [string]$Port = '9333',
    [Parameter(Mandatory = $true)][string]$Out,
    [switch]$FullPage
)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing

$targets = Invoke-RestMethod "http://127.0.0.1:$Port/json"
$page = $targets | Where-Object { $_.type -eq 'page' } | Select-Object -First 1
if (-not $page) { throw '没找到 page 目标（确认程序是带调试端口启动的）' }

$ws = New-Object System.Net.WebSockets.ClientWebSocket
$ws.ConnectAsync([Uri]$page.webSocketDebuggerUrl, [Threading.CancellationToken]::None).Wait()

function Receive-Msg {
    $buf = New-Object byte[] 262144
    $seg = [ArraySegment[byte]]::new($buf)
    $sb = New-Object Text.StringBuilder
    do {
        $r = $ws.ReceiveAsync($seg, [Threading.CancellationToken]::None).Result
        [void]$sb.Append([Text.Encoding]::UTF8.GetString($buf, 0, $r.Count))
    } while (-not $r.EndOfMessage)
    $sb.ToString()
}

function Send-Cmd([int]$id, [string]$method, $params) {
    $msg = @{ id = $id; method = $method; params = $params } | ConvertTo-Json -Depth 8 -Compress
    $bytes = [Text.Encoding]::UTF8.GetBytes($msg)
    $ws.SendAsync([ArraySegment[byte]]::new($bytes), 'Text', $true, [Threading.CancellationToken]::None).Wait()
    for ($i = 0; $i -lt 200; $i++) {
        $obj = (Receive-Msg) | ConvertFrom-Json
        if ($obj.id -eq $id) { return $obj }
    }
    throw "等 $method 响应超时"
}

try {
    $null = Send-Cmd 1 'Page.enable' @{}
    $shot = Send-Cmd 2 'Page.captureScreenshot' @{ format = 'png'; captureBeyondViewport = [bool]$FullPage }
    if ($shot.error) { throw ($shot.error | ConvertTo-Json -Compress) }
    $bytes = [Convert]::FromBase64String($shot.result.data)
    New-Item -ItemType Directory -Force -Path (Split-Path $Out) | Out-Null
    [IO.File]::WriteAllBytes($Out, $bytes)
    $img = [System.Drawing.Image]::FromFile($Out)
    "$Out  $($img.Width) x $($img.Height)"
    $img.Dispose()
}
finally { $ws.Dispose() }
