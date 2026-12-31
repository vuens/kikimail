"""账户密码本地加密存储。

Windows 走 DPAPI（CryptProtectData，绑定当前 Windows 用户），
其它平台退化为本地密钥 XOR 混淆（只为避免明文落盘）。
"""

from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes as wt
import hashlib
import os
import pathlib

from .config import app_home

_CRYPTPROTECT_UI_FORBIDDEN = 0x01


class _BLOB(ctypes.Structure):
    _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(data: bytes) -> _BLOB:
    buf = ctypes.create_string_buffer(data, max(len(data), 1))
    return _BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))


def _dpapi(data: bytes, protect: bool) -> bytes:
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    blob_in = _blob(data)
    blob_out = _BLOB()
    if protect:
        ok = crypt32.CryptProtectData(
            ctypes.byref(blob_in), ctypes.c_wchar_p("KikiMail"), None,
            None, None, _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(blob_out),
        )
    else:
        ok = crypt32.CryptUnprotectData(
            ctypes.byref(blob_in), None, None,
            None, None, _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(blob_out),
        )
    if not ok:
        raise OSError("DPAPI 调用失败")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def _local_key() -> bytes:
    p = app_home() / "secret.key"
    if not p.exists():
        p.write_bytes(os.urandom(32))
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass
    return p.read_bytes()


def _xor(data: bytes) -> bytes:
    key = _local_key()
    stream = b""
    out = bytearray()
    counter = 0
    while len(stream) < len(data):
        stream += hashlib.sha256(key + counter.to_bytes(4, "big")).digest()
        counter += 1
    for i, b in enumerate(data):
        out.append(b ^ stream[i])
    return bytes(out)


def encrypt(plain: str) -> str:
    if not plain:
        return ""
    raw = plain.encode("utf-8")
    try:
        if hasattr(ctypes, "windll"):
            return "dpapi:" + base64.b64encode(_dpapi(raw, True)).decode()
    except Exception:
        pass
    return "local:" + base64.b64encode(_xor(raw)).decode()


def decrypt(token: str) -> str:
    if not token:
        return ""
    scheme, _, payload = token.partition(":")
    if not payload:
        return token
    try:
        raw = base64.b64decode(payload.encode())
        if scheme == "dpapi":
            return _dpapi(raw, False).decode("utf-8")
        if scheme == "local":
            return _xor(raw).decode("utf-8")
    except Exception:
        return ""
    return ""


def mask(secret: str) -> str:
    if not secret:
        return "（未设置）"
    if len(secret) <= 4:
        return "****"
    return secret[:2] + "*" * 6 + secret[-2:]
