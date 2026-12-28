# 用 WebView2 的远程调试端口问页面自己：视口多大、栅格溢出了多少。
# 用法：先 $env:WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS='--remote-debugging-port=9333' 再启动 kikimail-rs.exe，然后跑本脚本。
param([string]$Port = '9333', [string]$Expr = 'JSON.stringify({iw:innerWidth,ih:innerHeight,dpr:devicePixelRatio,sw:document.documentElement.scrollWidth,app:document.querySelector(".app").getBoundingClientRect().width})')

$ErrorActionPreference = 'Stop'
$targets = Invoke-RestMethod "http://127.0.0.1:$Port/json"
$page = $targets | Where-Object { $_.type -eq 'page' } | Select-Object -First 1
if (-not $page) { $targets | ForEach-Object { "$($_.type) $($_.url)" }; throw '没找到 page 类型的目标' }

$ws = New-Object System.Net.WebSockets.ClientWebSocket
$ws.ConnectAsync([Uri]$page.webSocketDebuggerUrl, [Threading.CancellationToken]::None).Wait()

function Receive-Msg {
    $buf = New-Object byte[] 131072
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
    for ($i = 0; $i -lt 60; $i++) {
        $raw = Receive-Msg
        $obj = $raw | ConvertFrom-Json
        if ($obj.id -eq $id) { return $obj }
    }
    throw "等 $method 的响应超时"
}

try {
    $null = Send-Cmd 1 'Runtime.enable' @{}
    $res = Send-Cmd 2 'Runtime.evaluate' @{ expression = $Expr; returnByValue = $true; awaitPromise = $true }
    if ($res.result.exceptionDetails) { $res.result.exceptionDetails | ConvertTo-Json -Depth 6 }
    else { $res.result.result.value }
}
finally { $ws.Dispose() }
