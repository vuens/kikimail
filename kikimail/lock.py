"""应用安全锁：启动时用本机 PIN 拦一道。

防的是"别人顺手打开这台电脑上的邮件"，不是加密——库文件本身没加密，
真要防取证得靠 BitLocker。PIN 只在本机存加盐哈希，不落到任何服务器。
"""

from __future__ import annotations

import hashlib
import hmac
import os

SETTING = "lock_pin"


def _digest(pin: str, salt: str) -> str:
    return hashlib.sha256(f"{salt}|{pin}".encode("utf-8")).hexdigest()


def enabled(store) -> bool:
    return bool((store.get_setting(SETTING, "") or "").strip())


def set_pin(store, pin: str) -> str:
    """设置 PIN；传空串等于取消。返回存进去的值（空串=已取消）。"""
    pin = (pin or "").strip()
    if not pin:
        store.set_setting(SETTING, "")
        return ""
    if len(pin) < 4:
        raise ValueError("PIN 至少 4 位")
    salt = os.urandom(8).hex()
    value = f"{salt}${_digest(pin, salt)}"
    store.set_setting(SETTING, value)
    return value


def verify(store, pin: str) -> bool:
    stored = (store.get_setting(SETTING, "") or "").strip()
    if not stored:
        return True
    salt, _, digest = stored.partition("$")
    if not digest:
        return False
    return hmac.compare_digest(digest, _digest((pin or "").strip(), salt))


def clear(store) -> None:
    store.set_setting(SETTING, "")
