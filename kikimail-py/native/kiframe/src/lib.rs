//! KikiMail 的无边框窗口外挂（kiframe.dll），Rust 版，和 `native/kiframe.c` 同一套逻辑。
//!
//! 为什么要它：Windows 的窗口要能「拖边缩放」「贴边分屏」「有系统阴影」，样式里就必须有
//! WS_THICKFRAME / WS_CAPTION；可有了这些样式，系统又会自己画一圈非客户区。Qt 的
//! FramelessWindowHint 两头都不占：既没有能拖的边，也没有阴影。
//!
//! 做法是把窗口过程挂上，只拦三条消息：
//!   WM_NCCALCSIZE     非客户区算成 0 —— 外观上看不到系统边框，客户区铺满整窗
//!   WM_GETMINMAXINFO  最大化只到工作区 —— 不压任务栏、不往屏幕外溢出一圈
//!   WM_NCHITTEST      四边十几像素交回 HTLEFT/HTRIGHT/… —— 交给系统做缩放、贴边
//! 其余消息原样丢给 Qt 自己的窗口过程，不参与任何界面逻辑。
//!
//! 不在 PyQt 的 nativeEvent 里拦，是因为本机 PyQt6 只要重写 nativeEvent，窗口一显示就
//! 0xC000041D 崩掉；走 C ABI 的独立 DLL 才稳。
//!
//! 构建：`pwsh -NoProfile -File .\native\build-kiframe.ps1`（优先 cargo，没有 cargo 时退回 cl）。

#![allow(non_snake_case, non_camel_case_types)]

use std::ffi::c_void;
use std::sync::atomic::{AtomicI32, AtomicIsize, Ordering};

type HWND = isize;
type LRESULT = isize;
type WNDPROC = unsafe extern "system" fn(HWND, u32, usize, isize) -> LRESULT;

#[repr(C)]
struct RECT {
    left: i32,
    top: i32,
    right: i32,
    bottom: i32,
}

#[repr(C)]
struct POINT {
    x: i32,
    y: i32,
}

#[repr(C)]
struct MINMAXINFO {
    pt_reserved: POINT,
    pt_max_size: POINT,
    pt_max_position: POINT,
    pt_min_track_size: POINT,
    pt_max_track_size: POINT,
}

#[repr(C)]
struct NCCALCSIZE_PARAMS {
    rgrc: [RECT; 3],
    lppos: *mut c_void,
}

#[repr(C)]
struct MONITORINFO {
    cb_size: u32,
    rc_monitor: RECT,
    rc_work: RECT,
    dw_flags: u32,
}

const EDGE: i32 = 12;

const HTCLIENT: isize = 0; // 只是给文档用，实际中间位置返回 0
const HTLEFT: isize = 10;
const HTRIGHT: isize = 11;
const HTTOP: isize = 12;
const HTTOPLEFT: isize = 13;
const HTTOPRIGHT: isize = 14;
const HTBOTTOM: isize = 15;
const HTBOTTOMLEFT: isize = 16;
const HTBOTTOMRIGHT: isize = 17;

const WM_NCCALCSIZE: u32 = 0x0083;
const WM_GETMINMAXINFO: u32 = 0x0024;
const WM_NCHITTEST: u32 = 0x0084;

const GWL_STYLE: i32 = -16;
const GWLP_WNDPROC: i32 = -4;

const WS_THICKFRAME: isize = 0x0004_0000;
const WS_CAPTION: isize = 0x00C0_0000;
const WS_SYSMENU: isize = 0x0008_0000;
const WS_MAXIMIZEBOX: isize = 0x0001_0000;
const WS_MINIMIZEBOX: isize = 0x0002_0000;

const SWP_NOSIZE: u32 = 0x0001;
const SWP_NOMOVE: u32 = 0x0002;
const SWP_NOZORDER: u32 = 0x0004;
const SWP_NOACTIVATE: u32 = 0x0010;
const SWP_FRAMECHANGED: u32 = 0x0020;

const SM_CYSIZEFRAME: i32 = 33;
const SM_CXSIZEFRAME: i32 = 32;
const SM_CXPADDEDBORDER: i32 = 92;
const MONITOR_DEFAULTTONEAREST: u32 = 2;

#[link(name = "user32")]
extern "system" {
    fn GetWindowRect(hwnd: HWND, rect: *mut RECT) -> i32;
    fn IsZoomed(hwnd: HWND) -> i32;
    fn GetSystemMetrics(index: i32) -> i32;
    fn CallWindowProcW(proc_: WNDPROC, hwnd: HWND, msg: u32, wp: usize, lp: isize) -> LRESULT;
    fn DefWindowProcW(hwnd: HWND, msg: u32, wp: usize, lp: isize) -> LRESULT;
    fn MonitorFromWindow(hwnd: HWND, flags: u32) -> isize;
    fn GetMonitorInfoW(monitor: isize, info: *mut MONITORINFO) -> i32;
    fn GetWindowLongPtrW(hwnd: HWND, index: i32) -> isize;
    fn SetWindowLongPtrW(hwnd: HWND, index: i32, value: isize) -> isize;
    fn SetWindowPos(
        hwnd: HWND,
        insert_after: isize,
        x: i32,
        y: i32,
        cx: i32,
        cy: i32,
        flags: u32,
    ) -> i32;
}

static ORIG: AtomicIsize = AtomicIsize::new(0);
static MAIN: AtomicIsize = AtomicIsize::new(0);
static MIN_W: AtomicI32 = AtomicI32::new(0);
static MIN_H: AtomicI32 = AtomicI32::new(0);
/// 是不是最大化：Qt 用 SetWindowPos 摆的最大化，IsZoomed() 有时候看不出来，
/// 所以由 Python 那边在切状态时告诉这里一声。
static MAXED: AtomicI32 = AtomicI32::new(0);

fn hit_test(hwnd: HWND, x: i32, y: i32) -> isize {
    let mut r = RECT {
        left: 0,
        top: 0,
        right: 0,
        bottom: 0,
    };
    if unsafe { GetWindowRect(hwnd, &mut r) } == 0 {
        return 0;
    }
    let left = x < r.left + EDGE;
    let right = x >= r.right - EDGE;
    let top = y < r.top + EDGE;
    let bottom = y >= r.bottom - EDGE;
    if top && left {
        return HTTOPLEFT;
    }
    if top && right {
        return HTTOPRIGHT;
    }
    if bottom && left {
        return HTBOTTOMLEFT;
    }
    if bottom && right {
        return HTBOTTOMRIGHT;
    }
    if left {
        return HTLEFT;
    }
    if right {
        return HTRIGHT;
    }
    if top {
        return HTTOP;
    }
    if bottom {
        return HTBOTTOM;
    }
    0
}

fn maxed(hwnd: HWND) -> bool {
    MAXED.load(Ordering::Relaxed) != 0 || unsafe { IsZoomed(hwnd) } != 0
}

unsafe extern "system" fn kiframe_proc(hwnd: HWND, msg: u32, wp: usize, lp: isize) -> LRESULT {
    match msg {
        WM_NCCALCSIZE => {
            if wp != 0 {
                // 最大化时 Windows 会给带边框的窗口多留一圈（DWM 的隐形边），
                // 客户区不缩回来的话标题栏会被顶出屏幕；这里把这圈让出来。
                if maxed(hwnd) {
                    let params = lp as *mut NCCALCSIZE_PARAMS;
                    if !params.is_null() {
                        let padx = unsafe { GetSystemMetrics(SM_CXSIZEFRAME) }
                            + unsafe { GetSystemMetrics(SM_CXPADDEDBORDER) };
                        let pady = unsafe { GetSystemMetrics(SM_CYSIZEFRAME) }
                            + unsafe { GetSystemMetrics(SM_CXPADDEDBORDER) };
                        let r: *mut RECT = unsafe { std::ptr::addr_of_mut!((*params).rgrc[0]) };
                        let r = unsafe { &mut *r };
                        r.left += padx;
                        r.right -= padx;
                        r.top += pady;
                        r.bottom -= pady;
                    }
                }
                return 0;
            }
        }
        WM_GETMINMAXINFO => {
            // 先让 Qt 自己的窗口过程把结构填满，再覆盖最大化的位置和大小：
            // 反过来的话，Qt 会把 ptMaxSize 又按「带边框」算回去，最大化多出一圈。
            let orig = ORIG.load(Ordering::Relaxed);
            let handled =
                unsafe { CallWindowProcW(std::mem::transmute::<isize, WNDPROC>(orig), hwnd, msg, wp, lp) };
            let mmi = lp as *mut MINMAXINFO;
            if !mmi.is_null() {
                let m = unsafe { MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST) };
                let mut info = MONITORINFO {
                    cb_size: std::mem::size_of::<MONITORINFO>() as u32,
                    rc_monitor: RECT {
                        left: 0,
                        top: 0,
                        right: 0,
                        bottom: 0,
                    },
                    rc_work: RECT {
                        left: 0,
                        top: 0,
                        right: 0,
                        bottom: 0,
                    },
                    dw_flags: 0,
                };
                if unsafe { GetMonitorInfoW(m, &mut info) } != 0 {
                    let mmi = unsafe { &mut *mmi };
                    mmi.pt_max_position.x = info.rc_work.left;
                    mmi.pt_max_position.y = info.rc_work.top;
                    mmi.pt_max_size.x = info.rc_work.right - info.rc_work.left;
                    mmi.pt_max_size.y = info.rc_work.bottom - info.rc_work.top;
                }
                let w = MIN_W.load(Ordering::Relaxed);
                let h = MIN_H.load(Ordering::Relaxed);
                if w > 0 {
                    unsafe { (*mmi).pt_min_track_size.x = w };
                }
                if h > 0 {
                    unsafe { (*mmi).pt_min_track_size.y = h };
                }
            }
            return handled;
        }
        WM_NCHITTEST => {
            if !maxed(hwnd) {
                let x = (lp & 0xFFFF) as i16 as i32;
                let y = ((lp >> 16) & 0xFFFF) as i16 as i32;
                let hit = hit_test(hwnd, x, y);
                if hit != 0 {
                    return hit;
                }
            }
        }
        _ => {}
    }
    let orig = ORIG.load(Ordering::Relaxed);
    if orig != 0 {
        return unsafe { CallWindowProcW(std::mem::transmute::<isize, WNDPROC>(orig), hwnd, msg, wp, lp) };
    }
    unsafe { DefWindowProcW(hwnd, msg, wp, lp) }
}

/// 挂上窗口过程。返回 0 成功，1 已经挂过，负数失败。
#[no_mangle]
pub extern "C" fn km_frame_install(hwnd: *mut c_void) -> i32 {
    if hwnd.is_null() {
        return -1;
    }
    let h = hwnd as isize;
    let old = unsafe { GetWindowLongPtrW(h, GWLP_WNDPROC) };
    if old == 0 {
        return -2;
    }
    let ours = kiframe_proc as unsafe extern "system" fn(HWND, u32, usize, isize) -> LRESULT as isize;
    // 这个 HWND 的窗口过程已经是我们自己：只要记住它，别再套一层（否则自己调自己，直接死循环）
    if old == ours {
        MAIN.store(h, Ordering::Relaxed);
        return 1;
    }
    // 注意：判断「是不是挂过」只能看 MAIN 是不是这个 HWND。
    // Qt 的所有窗口共用一个窗口过程，两个不同 HWND 的「原过程」地址一模一样，
    // 以前拿地址比 → 新窗口被误判成「已经挂过」，钩子其实还留在旧 HWND 上：
    // 四边不能拖、只剩系统自带的右下角。窗口重建过之后就会踩到这个坑。
    ORIG.store(old, Ordering::Relaxed);
    MAIN.store(h, Ordering::Relaxed);
    unsafe {
        SetWindowLongPtrW(
            h,
            GWLP_WNDPROC,
            kiframe_proc as unsafe extern "system" fn(HWND, u32, usize, isize) -> LRESULT as isize,
        )
    };
    0
}

/// 把 WS_THICKFRAME / WS_CAPTION 这些样式加回去（缩放、贴边、阴影都靠它们）。
#[no_mangle]
pub extern "C" fn km_frame_apply_style(hwnd: *mut c_void) -> i32 {
    if hwnd.is_null() {
        return -1;
    }
    let h = hwnd as isize;
    let style = unsafe { GetWindowLongPtrW(h, GWL_STYLE) };
    let style = style | WS_THICKFRAME | WS_CAPTION | WS_SYSMENU | WS_MAXIMIZEBOX | WS_MINIMIZEBOX;
    unsafe { SetWindowLongPtrW(h, GWL_STYLE, style) };
    unsafe {
        SetWindowPos(
            h,
            0,
            0,
            0,
            0,
            0,
            SWP_NOSIZE | SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED,
        )
    };
    0
}

/// 告诉 DLL 当前是不是最大化：最大化状态下四边不再当缩放区。
#[no_mangle]
pub extern "C" fn km_frame_set_maximized(on: i32) {
    MAXED.store(if on != 0 { 1 } else { 0 }, Ordering::Relaxed);
}

/// 最小尺寸（物理像素），WM_GETMINMAXINFO 里照这个挡。
#[no_mangle]
pub extern "C" fn km_frame_set_min(w: i32, h: i32) {
    MIN_W.store(w, Ordering::Relaxed);
    MIN_H.store(h, Ordering::Relaxed);
}

/// 给屏幕坐标问「这里算不算边框」，返回 HT* 码或 0；自检用。
#[no_mangle]
pub extern "C" fn km_frame_hit_test(hwnd: *mut c_void, x: i32, y: i32) -> isize {
    if hwnd.is_null() {
        return 0;
    }
    let h = hwnd as isize;
    if maxed(h) {
        return 0; // 最大化时四边不算缩放区
    }
    hit_test(h, x, y)
}

/// 装了没有（自检用）。
#[no_mangle]
pub extern "C" fn km_frame_installed(hwnd: *mut c_void) -> i32 {
    if hwnd.is_null() {
        return 0;
    }
    if MAIN.load(Ordering::Relaxed) == hwnd as isize {
        1
    } else {
        0
    }
}

#[allow(dead_code)]
fn _keep_htclient() -> isize {
    HTCLIENT
}
