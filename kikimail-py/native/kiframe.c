/* KikiMail 的无边框窗口外挂（kiframe.dll）。
 *
 * 为什么要它：Windows 的窗口要能「拖边缩放」「贴边分屏」「有系统阴影」，样式里就必须有
 * WS_THICKFRAME / WS_CAPTION；可有了这些样式，系统又会自己画一圈非客户区。Qt 的
 * FramelessWindowHint 两头都不占：既没有能拖的边，也没有阴影。
 *
 * 做法是把窗口过程挂上，只拦三条消息：
 *   WM_NCCALCSIZE     非客户区算成 0 —— 外观上看不到系统边框，客户区铺满整窗
 *   WM_GETMINMAXINFO  最大化只到工作区 —— 不压任务栏、不往屏幕外溢出一圈
 *   WM_NCHITTEST      四边十几像素交回 HTLEFT/HTRIGHT/… —— 交给系统做缩放、贴边
 * 其余消息原样 CallWindowProc 丢给 Qt 自己的窗口过程，不参与任何界面逻辑。
 *
 * 不在 PyQt 的 nativeEvent 里拦，是因为本机 PyQt6 只要重写 nativeEvent，窗口一显示就
 * 0xC000041D 崩掉；走 C ABI 的独立 DLL 才稳。
 *
 * 构建：native/build-kiframe.ps1（VS 2022 的 cl.exe，/LD 出 DLL）。
 */

#define WIN32_LEAN_AND_MEAN
#include <windows.h>

/* 边上多少像素算「要缩放」（物理像素；150% 缩放下约等于 8 个逻辑像素） */
#define EDGE 12

static WNDPROC g_orig = NULL;
static HWND g_main = NULL;
static int g_min_w = 0;
static int g_min_h = 0;
/* 是不是最大化：Qt 用 SetWindowPos 摆的最大化，IsZoomed() 有时候看不出来，
 * 所以由 Python 那边在切状态时告诉这里一声。 */
static int g_maxed = 0;

static LRESULT hit_test(HWND hwnd, int x, int y) {
    RECT r;
    if (!GetWindowRect(hwnd, &r)) {
        return 0;
    }
    int left = x < r.left + EDGE;
    int right = x >= r.right - EDGE;
    int top = y < r.top + EDGE;
    int bottom = y >= r.bottom - EDGE;
    if (top && left) return HTTOPLEFT;
    if (top && right) return HTTOPRIGHT;
    if (bottom && left) return HTBOTTOMLEFT;
    if (bottom && right) return HTBOTTOMRIGHT;
    if (left) return HTLEFT;
    if (right) return HTRIGHT;
    if (top) return HTTOP;
    if (bottom) return HTBOTTOM;
    return 0;
}

static LRESULT CALLBACK kiframe_proc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    switch (msg) {
    case WM_NCCALCSIZE:
        if (wp != 0) {
            /* 最大化时 Windows 会给带边框的窗口多留一圈（DWM 的隐形边），
               客户区不缩回来的话标题栏会被顶出屏幕；这里把这圈让出来。 */
            if (IsZoomed(hwnd) || g_maxed) {
                NCCALCSIZE_PARAMS *p = (NCCALCSIZE_PARAMS *)lp;
                if (p != NULL) {
                    int padx = GetSystemMetrics(SM_CXSIZEFRAME)
                               + GetSystemMetrics(SM_CXPADDEDBORDER);
                    int pady = GetSystemMetrics(SM_CYSIZEFRAME)
                               + GetSystemMetrics(SM_CXPADDEDBORDER);
                    p->rgrc[0].left += padx;
                    p->rgrc[0].right -= padx;
                    p->rgrc[0].top += pady;
                    p->rgrc[0].bottom -= pady;
                }
            }
            return 0;
        }
        break;
    case WM_GETMINMAXINFO: {
        /* 先让 Qt 自己的窗口过程把结构填满，再覆盖最大化的位置和大小：
           反过来的话，Qt 会把 ptMaxSize 又按「带边框」算回去，最大化多出一圈。 */
        LRESULT handled = (g_orig != NULL)
            ? CallWindowProcW(g_orig, hwnd, msg, wp, lp)
            : DefWindowProcW(hwnd, msg, wp, lp);
        MINMAXINFO *mmi = (MINMAXINFO *)lp;
        if (mmi != NULL) {
            HMONITOR mon = MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST);
            MONITORINFO info;
            info.cbSize = sizeof(info);
            if (GetMonitorInfoW(mon, &info)) {
                mmi->ptMaxPosition.x = info.rcWork.left;
                mmi->ptMaxPosition.y = info.rcWork.top;
                mmi->ptMaxSize.x = info.rcWork.right - info.rcWork.left;
                mmi->ptMaxSize.y = info.rcWork.bottom - info.rcWork.top;
            }
            if (g_min_w > 0) mmi->ptMinTrackSize.x = g_min_w;
            if (g_min_h > 0) mmi->ptMinTrackSize.y = g_min_h;
        }
        return handled;
    }
    case WM_NCHITTEST:
        if (!IsZoomed(hwnd) && !g_maxed) {
            int x = (int)(short)(lp & 0xFFFF);
            int y = (int)(short)((lp >> 16) & 0xFFFF);
            LRESULT hit = hit_test(hwnd, x, y);
            if (hit != 0) {
                return hit;
            }
        }
        break;
    }
    if (g_orig != NULL) {
        return CallWindowProcW(g_orig, hwnd, msg, wp, lp);
    }
    return DefWindowProcW(hwnd, msg, wp, lp);
}

/* 挂上窗口过程。返回 0 成功，1 已经挂过，负数失败。 */
__declspec(dllexport) int km_frame_install(void *hwnd) {
    if (hwnd == NULL) return -1;
    HWND h = (HWND)hwnd;
    LONG_PTR old = GetWindowLongPtrW(h, GWLP_WNDPROC);
    if (old == 0) return -2;
    /* 已经是我们的过程：只记住这个 HWND，别再套一层 */
    if (old == (LONG_PTR)kiframe_proc) { g_main = h; return 1; }
    /* 判断「挂过没有」只看 g_main 是不是这个 HWND：
       Qt 的窗口过程是共用的，不同 HWND 的原过程地址一样，
       拿地址比会把新窗口误判成「已经挂过」（钩子还在旧 HWND 上 → 四边拖不动） */
    g_orig = (WNDPROC)old;
    g_main = h;
    SetWindowLongPtrW(h, GWLP_WNDPROC, (LONG_PTR)kiframe_proc);
    return 0;
}

/* 把 WS_THICKFRAME / WS_CAPTION 这些样式加回去（缩放、贴边、阴影都靠它们）。 */
__declspec(dllexport) int km_frame_apply_style(void *hwnd) {
    if (hwnd == NULL) return -1;
    HWND h = (HWND)hwnd;
    LONG_PTR style = GetWindowLongPtrW(h, GWL_STYLE);
    style |= WS_THICKFRAME | WS_CAPTION | WS_SYSMENU | WS_MAXIMIZEBOX | WS_MINIMIZEBOX;
    SetWindowLongPtrW(h, GWL_STYLE, style);
    SetWindowPos(h, NULL, 0, 0, 0, 0,
                 SWP_NOSIZE | SWP_NOMOVE | SWP_NOZORDER | SWP_FRAMECHANGED);
    return 0;
}

/* 告诉 DLL 当前是不是最大化：最大化状态下四边不再当缩放区。 */
__declspec(dllexport) void km_frame_set_maximized(int on) {
    g_maxed = on ? 1 : 0;
}

/* 最小尺寸（物理像素），WM_GETMINMAXINFO 里照这个挡。 */
__declspec(dllexport) void km_frame_set_min(int w, int h) {
    g_min_w = w;
    g_min_h = h;
}

/* 给屏幕坐标问「这里算不算边框」，返回 HT* 码或 0；自检用。 */
__declspec(dllexport) INT_PTR km_frame_hit_test(void *hwnd, int x, int y) {
    if (hwnd == NULL) return 0;
    if (IsZoomed((HWND)hwnd) || g_maxed) return 0;   /* 最大化时四边不算缩放区 */
    return hit_test((HWND)hwnd, x, y);
}

/* 装了没有（自检用）。 */
__declspec(dllexport) int km_frame_installed(void *hwnd) {
    return (hwnd != NULL && g_main == (HWND)hwnd) ? 1 : 0;
}
