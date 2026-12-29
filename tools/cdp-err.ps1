# 抓住页面加载时的异常/console 错误：连 CDP -> Runtime/Log/Page 打开 -> reload -> 收 8 秒事件
param([string]$Port = '9333', [int]$Seconds = 8)

$ErrorActionPreference = 'Stop'
$targets = Invoke-RestMethod "http://127.0.0.1:$Port/json"
$page = $targets | Where-Object { $_.type -eq 'page' } | Select-Object -First 1
if (-not $page) { throw '没找到 page 类型的目标' }

$ws = New-Object System.Net.WebSockets.ClientWebSocket
$ws.ConnectAsync([Uri]$page.webSocketDebuggerUrl, [Threading.CancellationToken]::None).Wait()

function Send-Cmd([int]$id, [string]$method, $params) {
    $msg = @{ id = $id; method = $method; params = $params } | ConvertTo-Json -Depth 8 -Compress
    $bytes = [Text.Encoding]::UTF8.GetBytes($msg)
    $ws.SendAsync([ArraySegment[byte]]::new($bytes), 'Text', $true, [Threading.CancellationToken]::None).Wait()
}

Send-Cmd 1 'Runtime.enable' @{}
Send-Cmd 2 'Log.enable' @{}
Send-Cmd 3 'Page.enable' @{}
Send-Cmd 4 'Page.reload' @{ ignoreCache = $true }

$buf = New-Object byte[] 262144
$seg = [ArraySegment[byte]]::new($buf)
$deadline = (Get-Date).AddSeconds($Seconds)
while ((Get-Date) -lt $deadline) {
    $task = $ws.ReceiveAsync($seg, [Threading.CancellationToken]::None)
    if (-not $task.Wait(1200)) { continue }
    $r = $task.Result
    $text = [Text.Encoding]::UTF8.GetString($buf, 0, $r.Count)
    try { $obj = $text | ConvertFrom-Json } catch { continue }
    switch ($obj.method) {
        'Runtime.exceptionThrown' {
            $d = $obj.params.exceptionDetails
            "EXC $($d.text) :: $($d.exception.description) @ line $($d.lineNumber)"
        }
        'Log.entryAdded' {
            $e = $obj.params.entry
            if ($e.level -in @('error', 'warning')) { "LOG[$($e.level)] $($e.text) @ $($e.url):$($e.lineNumber)" }
        }
        'Runtime.consoleAPICalled' {
            if ($obj.params.type -in @('error', 'warning')) {
                "CONSOLE[$($obj.params.type)] " + (($obj.params.args | ForEach-Object { $_.value ?? $_.description }) -join ' ')
            }
        }
    }
}
$ws.Dispose()
'--- done ---'
