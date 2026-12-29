# 在同一个 CDP 连接里：先执行一段 JS（比如打开某个菜单），等 250ms，再截图。
# 用来做「菜单/弹窗」的界面验收，避免分两次调用被关闭事件打断。
param(
    [string]$Port = '9333',
    [string]$Expr,
    [string]$Menu,
    [string]$Sub,
    [Parameter(Mandatory = $true)][string]$Out,
    [int]$Delay = 250
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing

if ($Menu -and -not $Expr) {
    $exprParts = @'
(()=>{
  km.hideMenu();
  const anchor = document.querySelector('.mitem[data-menu="%M%"]');
  km.showMenu("%M%", anchor);
  const out = [...document.querySelectorAll('#mDrop button')].map(b=>b.textContent.replace(/\s+/g,' ').trim());
  return out.join(' | ');
})()
'@
    $Expr = $exprParts.Replace('%M%', $Menu)
    if ($Sub) {
        $Expr = $Expr.Replace("const out =", "document.querySelectorAll('#mDrop .has-sub')[" + $Sub + "].dispatchEvent(new MouseEvent('mouseover',{bubbles:true})); const out =")
    }
}

$targets = Invoke-RestMethod "http://127.0.0.1:$Port/json"
$page = $targets | Where-Object { $_.type -eq 'page' } | Select-Object -First 1
if (-not $page) { throw '没找到 page 目标' }

$ws = New-Object System.Net.WebSockets.ClientWebSocket
$ws.ConnectAsync([Uri]$page.webSocketDebuggerUrl, [Threading.CancellationToken]::None).Wait()

function Receive-Msg {
    $buf = New-Object byte[] 4194304
    $seg = [ArraySegment[byte]]::new($buf)
    $sb = New-Object Text.StringBuilder
    do {
        $r = $ws.ReceiveAsync($seg, [Threading.CancellationToken]::None).Result
        [void]$sb.Append([Text.Encoding]::UTF8.GetString($buf, 0, $r.Count))
    } while (-not $r.EndOfMessage)
    $sb.ToString()
}

function Send-Cmd([int]$id, [string]$method, $params) {
    $msg = @{ id = $id; method = $method; params = $params } | ConvertTo-Json -Depth 12 -Compress
    $bytes = [Text.Encoding]::UTF8.GetBytes($msg)
    $ws.SendAsync([ArraySegment[byte]]::new($bytes), 'Text', $true, [Threading.CancellationToken]::None).Wait()
    for ($i = 0; $i -lt 400; $i++) {
        $obj = (Receive-Msg) | ConvertFrom-Json
        if ($obj.id -eq $id) { return $obj }
    }
    throw "等 $method 响应超时"
}

try {
    $null = Send-Cmd 1 'Page.enable' @{}
    $ev = Send-Cmd 2 'Runtime.evaluate' @{ expression = $Expr; returnByValue = $true; awaitPromise = $true }
    Start-Sleep -Milliseconds $Delay
    $shot = Send-Cmd 3 'Page.captureScreenshot' @{ format = 'png' }
    if ($shot.error) { throw ($shot.error | ConvertTo-Json -Compress) }
    $bytes = [Convert]::FromBase64String($shot.result.data)
    New-Item -ItemType Directory -Force -Path (Split-Path $Out) | Out-Null
    [IO.File]::WriteAllBytes($Out, $bytes)
    $img = [System.Drawing.Image]::FromFile($Out)
    "$Out  $($img.Width) x $($img.Height)"
    if ($ev.result.exceptionDetails) { "JS异常: " + ($ev.result.exceptionDetails.exception.description -split "`n")[0] }
    elseif ($ev.result.result.value) { "JS: " + $ev.result.result.value }
    $img.Dispose()
}
finally { $ws.Dispose() }
