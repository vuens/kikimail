"""无边框窗口的 Win32 外挂（native/kiframe.dll，C 写的，源码 native/kiframe.c）。

Qt 的 ``FramelessWindowHint`` 会把窗口变成「不能拖边缩放、不能贴边分屏、没有系统阴影」
的怪东西；可只要把 ``WS_THICKFRAME`` 加回去，系统又会自己画一圈非客户区。
这个 DLL 挂上窗口过程，只拦三条消息：非客户区裁成 0、最大化限制在工作区、
四边命中测试交回给系统。外观还是我们自己的标题栏，能力却是系统原生的。

DLL 找不到或加载失败时 :func:`install` 返回 False，界面退回 Qt 自己那套边角抓取条，
程序照常能用。
"""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path

_dll = None  # None = 还没试过；False = 试过但不可用


def _find_dll() -> Path | None:
    roots = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        roots.append(Path(meipass))
    roots.append(Path(__file__).resolve().parent.parent)  # 仓库根
    for root in roots:
        for rel in ("native/kiframe.dll", "native/bin/kiframe.dll"):
            path = root / rel
            if path.is_file():
                return path
    return None


def load():
    """加载 DLL（成功返回 CDLL，否则 None）；结果缓存。"""
    global _dll
    if _dll is not None:
        return _dll or None
    if sys.platform != "win32":
        _dll = False
        return None
    path = _find_dll()
    if path is None:
        _dll = False
        return None
    try:
        lib = ctypes.CDLL(str(path))
        lib.km_frame_install.argtypes = [ctypes.c_void_p]
        lib.km_frame_install.restype = ctypes.c_int
        lib.km_frame_apply_style.argtypes = [ctypes.c_void_p]
        lib.km_frame_apply_style.restype = ctypes.c_int
        lib.km_frame_set_min.argtypes = [ctypes.c_int, ctypes.c_int]
        lib.km_frame_set_min.restype = None
        lib.km_frame_set_maximized.argtypes = [ctypes.c_int]
        lib.km_frame_set_maximized.restype = None
        lib.km_frame_hit_test.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
        lib.km_frame_hit_test.restype = ctypes.c_ssize_t
        lib.km_frame_installed.argtypes = [ctypes.c_void_p]
        lib.km_frame_installed.restype = ctypes.c_int
    except OSError:
        _dll = False
        return None
    _dll = lib
    return lib


def install(win) -> bool:
    """给窗口挂上原生边框能力。返回 True 表示系统那套能用了。"""
    lib = load()
    if lib is None:
        return False
    try:
        hwnd = ctypes.c_void_p(int(win.winId()))
        ratio = float(win.devicePixelRatioF() or 1.0)
        lib.km_frame_set_min(
            int(round(win.minimumWidth() * ratio)), int(round(win.minimumHeight() * ratio)))
        ok_proc = lib.km_frame_install(hwnd) in (0, 1)
        ok_style = lib.km_frame_apply_style(hwnd) == 0
    except Exception:
        return False
    return ok_proc and ok_style


def ensure(win) -> bool:
    """确认外挂真的挂在**当前**窗口上，没挂就重挂一次。

    Qt 在显示 / 改窗口标志的时候会把 HWND 换掉（窗口过程跟着换成 Qt 自己的），
    DLL 里记的还是旧的那个 HWND —— 于是「装过」但四边其实没人管：四边不能拖、
    只剩下系统自带的右下角。所以每次显示、resize 都要用这个复核一遍。
    """
    if installed(win):
        return True
    return install(win)


def set_maximized(win, on: bool) -> None:
    """告诉 DLL 当前是不是最大化：最大化时四边不再当缩放区。"""
    lib = load()
    if lib is None:
        return
    try:
        lib.km_frame_set_maximized(1 if on else 0)
    except Exception:
        pass


def hit_test(win, x: int, y: int) -> int:
    """问 DLL「这个屏幕坐标算不算边框」，返回 HT* 码（0 表示不算）。自检用。"""
    lib = load()
    if lib is None:
        return -1
    return int(lib.km_frame_hit_test(ctypes.c_void_p(int(win.winId())), x, y))


def installed(win) -> bool:
    lib = load()
    if lib is None:
        return False
    return lib.km_frame_installed(ctypes.c_void_p(int(win.winId()))) == 1
