"""开机自动启动。

Windows 的图形程序没法注册成 session 0 的「系统服务」——服务进程没有用户桌面，
窗口根本起不来；所以这里用「登录时自动拉起」实现开机启动，起来后直接缩到托盘
常驻收信，使用观感与后台服务一致。（需要纯后台无界面收信守护时要另做守护进程。）

两条落点，优先计划任务，没权限就退到用户级启动项：
1. 计划任务 KikiMail-Autostart（ONLOGON，延迟 10 秒）—— 需要管理员权限才能创建；
2. HKCU\\...\\CurrentVersion\\Run 的 KikiMail 项 —— 普通用户即可写。

对外接口：
    enabled() -> bool            是否已经设置开机启动
    enable() / disable()         写入 / 撤销
    command_line() -> str        实际执行的命令行
    registered_command()         已登记的命令行（没登记返回 None）
    location() -> str            现在是计划任务还是启动项
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

TASK_NAME = "KikiMail-Autostart"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "KikiMail"
EXTRA_ARGS = ("--minimized", "--sync")
CREATE_NO_WINDOW = 0x08000000


def _frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def executable() -> str:
    """要拉起的主程序。打包后是 KikiMail.exe，源码运行时优先 pythonw（不弹黑框）。"""
    if _frozen():
        return sys.executable
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    return str(pythonw if pythonw.exists() else exe)


def command_line() -> str:
    """计划任务 / 注册表里写的完整命令行。"""
    parts = [f'"{executable()}"']
    if not _frozen():
        entry = Path(__file__).resolve().parent.parent / "main.py"
        parts.append(f'"{entry}"')
    parts.extend(EXTRA_ARGS)
    return " ".join(parts)


def _run(args) -> tuple[int, str]:
    try:
        done = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="mbcs",
            errors="replace",
            creationflags=CREATE_NO_WINDOW,
        )
        return done.returncode, f"{done.stdout or ''}{done.stderr or ''}"
    except Exception as exc:  # noqa: BLE001
        return 1, str(exc)


# ---------------------------------------------------------------- 注册表启动项
def _reg_run_value() -> str | None:
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            try:
                value, _kind = winreg.QueryValueEx(key, RUN_VALUE)
                return str(value)
            except FileNotFoundError:
                return None
    except OSError:
        return None


def _reg_write(value: str | None) -> tuple[bool, str]:
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if value is None:
                try:
                    winreg.DeleteValue(key, RUN_VALUE)
                except FileNotFoundError:
                    pass
            else:
                winreg.SetValueEx(key, RUN_VALUE, 0, winreg.REG_SZ, value)
        return True, ""
    except OSError as exc:
        return False, str(exc)


# ---------------------------------------------------------------- 计划任务
def task_enabled() -> bool:
    code, _out = _run(["schtasks", "/Query", "/TN", TASK_NAME])
    return code == 0


def _task_create() -> tuple[bool, str]:
    code, out = _run([
        "schtasks", "/Create", "/TN", TASK_NAME,
        "/TR", command_line(),
        "/SC", "ONLOGON", "/RL", "LIMITED", "/DELAY", "0000:10", "/F",
    ])
    return code == 0, out


def _task_delete() -> None:
    if task_enabled():
        _run(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"])


def _task_command() -> str | None:
    code, out = _run(["schtasks", "/Query", "/TN", TASK_NAME, "/XML"])
    if code != 0:
        return None
    command = re.search(r"<Command>(.*?)</Command>", out, re.S)
    arguments = re.search(r"<Arguments>(.*?)</Arguments>", out, re.S)
    if not command:
        return None
    text = command.group(1).strip().strip('"')
    if arguments:
        text = f"{text} {arguments.group(1).strip()}"
    return text


# ---------------------------------------------------------------- 对外
def location() -> str:
    if task_enabled():
        return "计划任务"
    if _reg_run_value():
        return "启动项"
    return "未设置"


def enabled() -> bool:
    return task_enabled() or bool(_reg_run_value())


def registered_command() -> str | None:
    return _task_command() or _reg_run_value()


def enable() -> tuple[bool, str]:
    ok, out = _task_create()
    if ok:
        _reg_write(None)
        return True, "已开启开机自动启动（计划任务，登录后约 10 秒在托盘静默收信）"
    written, err = _reg_write(command_line())
    if written:
        return True, "已开启开机自动启动（用户启动项，登录后直接在托盘静默收信）"
    reason = (out.strip().splitlines() or [""])[-1] if out.strip() else ""
    return False, f"设置失败：{reason or err or '没有写入权限'}"


def disable() -> tuple[bool, str]:
    _task_delete()
    ok, err = _reg_write(None)
    if not ok:
        return False, f"取消失败：{err}"
    return True, "已关闭开机自动启动"


def apply(enabled_flag: bool) -> tuple[bool, str]:
    return enable() if enabled_flag else disable()
