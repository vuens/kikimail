param(
  [string]$Exe = 'target\debug\kikimail-rs.exe',
  [int]$Port = 9333,
  [int]$X = -4000,
  [int]$Y = -4000,
  [int]$W = 1680,
  [int]$H = 1050
)
# 把 KikiMail RS 启动到屏幕外（用户看不到、不抢焦点），只供 CDP 离屏截图
Add-Type -Namespace W -Name U -MemberDefinition @'
[DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, System.IntPtr lParam);
public delegate bool EnumWindowsProc(System.IntPtr hWnd, System.IntPtr lParam);
[DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(System.IntPtr hWnd, out uint pid);
[DllImport("user32.dll")] public static extern bool SetWindowPos(System.IntPtr hWnd, System.IntPtr after, int X, int Y, int cx, int cy, uint flags);
[DllImport("user32.dll")] public static extern bool ShowWindow(System.IntPtr hWnd, int cmd);
[DllImport("user32.dll")] public static extern bool IsWindowVisible(System.IntPtr hWnd);
'@ -ErrorAction SilentlyContinue

$env:WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS = "--remote-debugging-port=$Port --disable-backgrounding-occluded-windows --disable-renderer-backgrounding --disable-features=CalculateNativeWinOcclusion,IntensiveWakeUpThrottling"
$exePath = (Resolve-Path $Exe).Path
$p = Start-Process -FilePath $exePath -WorkingDirectory (Split-Path $exePath) -WindowStyle Hidden -PassThru
$target = [uint32]$p.Id
$found = [IntPtr]::Zero
for ($i = 0; $i -lt 40; $i++) {
  Start-Sleep -Milliseconds 250
  $cb = [W.U+EnumWindowsProc]{
    param($h, $l)
    $pid2 = [uint32]0
    [W.U]::GetWindowThreadProcessId($h, [ref]$pid2) | Out-Null
    if ($pid2 -eq $target) {
      $script:found = $h
      return $false
    }
    return $true
  }
  [W.U]::EnumWindows($cb, [IntPtr]::Zero) | Out-Null
  if ($found -ne [IntPtr]::Zero) { break }
}
if ($found -eq [IntPtr]::Zero) { Write-Output "no-window pid=$($p.Id)"; exit 1 }
# SWP_NOACTIVATE(0x10) | SWP_SHOWWINDOW(0x40)
[W.U]::ShowWindow($found, 4) | Out-Null   # SW_SHOWNOACTIVATE
[W.U]::SetWindowPos($found, [IntPtr]::Zero, $X, $Y, $W, $H, 0x10 -bor 0x40) | Out-Null
Write-Output "pid=$($p.Id) hwnd=$found at $X,$Y"
