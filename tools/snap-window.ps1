# 截某个进程的主窗口，给界面验收用。
# 两个坑都踩过：
# 1) PowerShell 默认不是 DPI 感知的，4K+150% 缩放时 Screen.Bounds 只报 1920x1080，截出来只有屏幕左上 3/4
#    —— 界面右侧看着像被裁掉了，其实只是截图没截全。
# 2) 目标窗口被别的窗口压着时，CopyFromScreen 抓到的是压在上面的那个窗口。
#    所以先 SetWindowPos 置顶并确认它真的是前台窗口，再抓。
param(
    [Parameter(Mandatory = $true)][string]$Process,
    [Parameter(Mandatory = $true)][string]$Out,
    [switch]$WholeScreen
)

Add-Type @'
using System;
using System.Runtime.InteropServices;
public class Snap32 {
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr h);
    [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr h, IntPtr after, int x, int y, int cx, int cy, uint flags);
}
'@

Add-Type -AssemblyName System.Drawing
[void][Snap32]::SetProcessDPIAware()

$p = Get-Process -Name $Process -ErrorAction Stop | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1
if (-not $p) { throw "进程 $Process 没有可见主窗口" }
$h = $p.MainWindowHandle

# 置顶并争取前台，最多试 6 次；拿到前台才截，否则宁可报错也不要截一张别人的窗口
$front = $false
for ($i = 0; $i -lt 6; $i++) {
    # -1 = HWND_TOPMOST，0x0003 = SWP_NOMOVE | SWP_NOSIZE
    [void][Snap32]::SetWindowPos($h, [IntPtr](-1), 0, 0, 0, 0, 0x0003)
    [void][Snap32]::BringWindowToTop($h)
    [void][Snap32]::SetForegroundWindow($h)
    Start-Sleep -Milliseconds 600
    if ([Snap32]::GetForegroundWindow() -eq $h) { $front = $true; break }
}
if (-not $front) { Write-Warning '没抢到前台窗口，截图可能被别的窗口盖住' }

if ($WholeScreen) {
    $rect = @{ Left = 0; Top = 0; Right = 3840; Bottom = 2160 }
    $b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
    $rect = @{ Left = 0; Top = 0; Right = $b.Width; Bottom = $b.Height }
} else {
    $r = New-Object Snap32+RECT
    if (-not [Snap32]::GetWindowRect($h, [ref]$r)) { throw 'GetWindowRect 失败' }
    $rect = @{ Left = $r.Left; Top = $r.Top; Right = $r.Right; Bottom = $r.Bottom }
}

$w = $rect.Right - $rect.Left
$hh = $rect.Bottom - $rect.Top
if ($w -le 0 -or $hh -le 0) { throw "窗口矩形异常：$w x $hh" }

Start-Sleep -Milliseconds 300
$bmp = New-Object System.Drawing.Bitmap $w, $hh
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen($rect.Left, $rect.Top, 0, 0, (New-Object System.Drawing.Size $w, $hh))
New-Item -ItemType Directory -Force -Path (Split-Path $Out) | Out-Null
$bmp.Save($Out, [System.Drawing.Imaging.ImageFormat]::Png)
$g.Dispose(); $bmp.Dispose()
"$Out  $w x $hh  front=$front"
