"""把本程序登记成 Windows 的默认邮箱客户端（`mailto:` 协议）。

Windows 上「默认邮件客户端」就是谁接管 `mailto:` 链接：网页上的「发邮件」、
别的程序里的邮件地址、`mailto:` 快捷方式，点下去会交给注册了 `mailto` 的程序。
这里做三件事，全部写在 HKCU 下（普通用户权限就够，不需要管理员）：

1. 注册一个协议程序 KikiMail.mailto，open 命令是 `<exe> --mailto "%1"`；
2. 在 Capabilities 里声明「我能处理 mailto」，并把它挂到 RegisteredApplications，
   这样 Windows 的「设置 → 应用 → 默认应用」里能看见 KikiMail 并被选为邮件客户端；
3. 把自己的 open 命令写进 `mailto` 协议本身（写之前先把系统原来的命令备份一份，
   取消时原样还回去）。

默认不开启：只有用户在设置里勾了才登记，勾掉就撤销。
"""

from __future__ import annotations

import sys
from pathlib import Path
from urllib.parse import parse_qs, unquote

PROG_ID = "KikiMail.mailto"
CLASSES = r"Software\Classes"
MAILTO_KEY = r"Software\Classes\mailto\shell\open\command"
PROG_KEY = r"Software\Classes\KikiMail.mailto"
CAP_KEY = r"Software\KikiMail\Capabilities"
CAP_URL_KEY = r"Software\KikiMail\Capabilities\UrlAssociations"
BACKUP_KEY = r"Software\KikiMail"
BACKUP_VALUE = "mailto_prev_command"
REG_APPS = r"Software\RegisteredApplications"
APP_NAME = "KikiMail 奇奇邮"


def _frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def executable() -> str:
    """真正要拉起的程序。源码运行时用 pythonw，免得弹黑框。"""
    if _frozen():
        return sys.executable
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    return str(pythonw if pythonw.exists() else exe)


def command_line() -> str:
    """写进注册表的命令行：`"KikiMail.exe" --mailto "%1"`。"""
    parts = [f'"{executable()}"']
    if not _frozen():
        entry = Path(__file__).resolve().parent.parent / "main.py"
        parts.append(f'"{entry}"')
    parts.append("--mailto")
    parts.append('"%1"')
    return " ".join(parts)


# ---------------------------------------------------------------- 注册表小工具
def _winreg():
    import winreg  # 只在 Windows 上有；非 Windows 直接抛错让调用方兜底

    return winreg


def _set(key_path: str, value: str, name: str = "") -> None:
    winreg = _winreg()
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_WRITE) as key:
        winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)


def _get(key_path: str, name: str = "") -> str | None:
    try:
        winreg = _winreg()
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            value, _kind = winreg.QueryValueEx(key, name)
            return str(value)
    except (OSError, ImportError):
        return None


def _delete(key_path: str, name: str | None = None) -> None:
    winreg = _winreg()
    try:
        if name is None:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key_path)
            return
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, name)
    except FileNotFoundError:
        pass


def _delete_tree(path: str) -> None:
    """整棵删掉（Capabilities 下面的子键一并清）。"""
    winreg = _winreg()

    def walk(root, sub: str) -> None:
        try:
            with winreg.OpenKey(root, sub, 0, winreg.KEY_READ) as key:
                names = []
                i = 0
                while True:
                    try:
                        names.append(winreg.EnumKey(key, i))
                        i += 1
                    except OSError:
                        break
        except FileNotFoundError:
            return
        for one in names:
            walk(root, f"{sub}\\{one}")
        try:
            winreg.DeleteKey(root, sub)
        except OSError:
            pass

    walk(winreg.HKEY_CURRENT_USER, path)


# ---------------------------------------------------------------- 对外
def enabled() -> bool:
    """现在是不是我们在接管 mailto（看 mailto 的 open 命令是不是本程序）。"""
    value = (_get(MAILTO_KEY) or "").lower()
    exe = Path(executable()).name.lower()
    return bool(value) and exe in value and "--mailto" in value


def user_choice() -> str:
    """Windows 里「邮件」的默认应用（UserChoice 的 ProgId）。

    这个优先级比协议键高：它指向别的邮件客户端时，我们写的 mailto 命令不生效，
    只能请用户去「设置 → 默认应用」里改。没有这个键就说明没别的程序占着。
    """
    uri_key = (r"Software\Microsoft\Windows\Shell\Associations"
               r"\UrlAssociations\mailto\UserChoice")
    return _get(uri_key, "ProgId") or ""


def needs_confirm() -> bool:
    """登记之后是否还得让用户去 Windows 设置里点一下。"""
    choice = user_choice()
    return bool(choice) and choice.lower() != PROG_ID.lower()


def apply(on: bool) -> tuple[bool, str]:
    """登记 / 撤销默认邮箱客户端。返回 (是否成功, 给用户看的说明)。"""
    try:
        _winreg()
    except Exception:  # noqa: BLE001
        return False, "只有 Windows 才支持设为默认邮件客户端"
    try:
        if on:
            _register()
            if needs_confirm():
                who = user_choice()
                return True, (f"已登记成邮件客户端。不过 Windows 里「邮件」的默认应用现在指向"
                              f" {who}，去「设置 → 默认应用 → 邮件」选成 {APP_NAME} 才会真正生效。")
            return True, "已设为默认邮箱客户端，网页和别的程序里的邮件链接都会用本程序打开。"
        _unregister()
        return True, "已取消默认邮箱客户端"
    except OSError as exc:
        return False, f"写入注册表失败：{exc}"


def _register() -> None:
    cmd = command_line()
    icon = f'"{executable()}",0'
    # 1) 协议程序本体
    _set(PROG_KEY, f"URL:{PROG_ID} 协议")
    _set(PROG_KEY, "", "URL Protocol")
    _set(PROG_KEY, APP_NAME, "FriendlyTypeName")
    _set(PROG_KEY + r"\DefaultIcon", icon)
    _set(PROG_KEY + r"\shell\open\command", cmd)
    # 2) 让「设置 → 默认应用」认识我们
    _set(CAP_KEY, APP_NAME, "ApplicationName")
    _set(CAP_KEY, "收发邮件、处理 mailto 链接", "ApplicationDescription")
    _set(CAP_KEY, icon, "ApplicationIcon")
    _set(CAP_URL_KEY, PROG_ID, "mailto")
    _set(REG_APPS, CAP_KEY, "KikiMail")
    # 3) 接管 mailto（先把系统原来的命令留一份，取消时还回去）
    prev = _get(MAILTO_KEY)
    if prev and not enabled():
        _set(BACKUP_KEY, prev, BACKUP_VALUE)
    _set(MAILTO_KEY, cmd)


def _unregister() -> None:
    _delete(REG_APPS, "KikiMail")
    _delete_tree(CAP_KEY)
    _delete_tree(r"Software\Classes\KikiMail.mailto")
    if enabled():
        prev = _get(BACKUP_KEY, BACKUP_VALUE)
        if prev:
            _set(MAILTO_KEY, prev)
        else:
            _delete_tree(r"Software\Classes\mailto\shell\open\command")
    _delete(BACKUP_KEY, BACKUP_VALUE)


def parse(uri: str) -> dict:
    """把 `mailto:a@b.com?subject=..&body=..` 拆成写信窗口要的字段。"""
    text = (uri or "").strip()
    if text.lower().startswith("mailto:"):
        text = text[7:]
    head, _, query = text.partition("?")
    addrs = [unquote(x).strip() for x in head.split(",") if x.strip()]
    out = {"to": ", ".join(addrs), "cc": "", "bcc": "", "subject": "", "body": ""}
    if query:
        params = parse_qs(query, keep_blank_values=True)
        for key, field in (("cc", "cc"), ("bcc", "bcc"), ("subject", "subject"), ("body", "body")):
            if key in params:
                out[field] = params[key][0]
    return out
