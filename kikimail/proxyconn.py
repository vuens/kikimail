"""让 IMAP / SMTP 也能走代理：http(s) 走 CONNECT 隧道，socks5 走 SOCKS5 握手。

imaplib / smtplib 本身不认代理，只肯用 socket.create_connection 建裸连接；
这里把那个函数临时换掉，建出来的 socket 已经是穿过代理的隧道，SSL 再在它上面握手，
证书校验仍按目标域名做，所以不会因为代理而报证书错。
"""

from __future__ import annotations

import contextlib
import socket
import struct

from . import netproxy

DIRECT_HOSTS = ("127.0.0.1", "localhost", "::1", "0.0.0.0")

# 没被替换过的原始建连函数：连代理自己必须用它，否则自己套自己会无限递归
_REAL_CREATE = socket.create_connection


def _raw_connect(address, timeout=None, source_address=None):
    return _REAL_CREATE(address, timeout, source_address)


def parse(proxy: str) -> tuple[str, str, int]:
    """http://127.0.0.1:7897 → ('http', '127.0.0.1', 7897)。"""
    url = (proxy or "").strip()
    if not url:
        return "", "", 0
    scheme = "http"
    if "://" in url:
        scheme, url = url.split("://", 1)
    scheme = scheme.lower()
    if ":" in url:
        host, port = url.rsplit(":", 1)
        try:
            port_no = int(port.strip("/ "))
        except ValueError:
            port_no = 0
    else:
        host, port_no = url, 0
    host = host.strip("/ ")
    if not port_no:
        port_no = 1080 if scheme.startswith("socks") else 8080
    return scheme, host, port_no


def _http_connect(ph: str, pp: int, host: str, port: int, timeout: float) -> socket.socket:
    sock = _raw_connect((ph, pp), timeout)
    try:
        req = (f"CONNECT {host}:{port} HTTP/1.1\r\n"
               f"Host: {host}:{port}\r\n"
               f"User-Agent: KikiMail\r\n\r\n")
        sock.sendall(req.encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = sock.recv(512)
            if not chunk:
                raise OSError("代理没有回应 CONNECT")
            head += chunk
            if len(head) > 8192:
                raise OSError("代理回应过长")
        status = head.split(b"\r\n", 1)[0].decode("latin-1", "replace")
        if " 200" not in status:
            raise OSError(f"代理拒绝建立隧道：{status}")
        return sock
    except Exception:
        sock.close()
        raise


def _socks5_connect(ph: str, pp: int, host: str, port: int, timeout: float) -> socket.socket:
    sock = _raw_connect((ph, pp), timeout)
    try:
        sock.sendall(b"\x05\x01\x00")
        if sock.recv(2) != b"\x05\x00":
            raise OSError("SOCKS5 代理不接受无密码连接")
        try:
            addr = socket.inet_aton(host)
            payload = b"\x01" + addr
        except OSError:
            name = host.encode()
            payload = b"\x03" + bytes([len(name)]) + name
        sock.sendall(b"\x05\x01\x00" + payload + struct.pack(">H", port))
        head = sock.recv(4)
        if len(head) < 4 or head[1] != 0:
            raise OSError(f"SOCKS5 代理拒绝连接（码 {head[1] if len(head) > 1 else '?'}）")
        kind = head[3]
        if kind == 1:
            sock.recv(4)
        elif kind == 3:
            ln = sock.recv(1)[0]
            sock.recv(ln)
        elif kind == 4:
            sock.recv(16)
        sock.recv(2)
        return sock
    except Exception:
        sock.close()
        raise


def connect(host: str, port: int, proxy: str, timeout: float = 45) -> socket.socket:
    """按代理建一条到 host:port 的隧道；代理为空就直连。"""
    scheme, ph, pp = parse(proxy)
    if not scheme or not ph or not pp or (host or "").strip() in DIRECT_HOSTS:
        return _raw_connect((host, port), timeout)
    if scheme.startswith("socks"):
        return _socks5_connect(ph, pp, host, port, timeout)
    return _http_connect(ph, pp, host, port, timeout)


@contextlib.contextmanager
def tunnel(proxy: str = ""):
    """在这个上下文里，所有 socket.create_connection 都先穿代理。"""
    if not (proxy or "").strip():
        yield
        return
    original = socket.create_connection

    def patched(address, timeout=None, source_address=None, *args, **kwargs):
        host, port = address[0], address[1]
        return connect(host, port, proxy, timeout or 45)

    socket.create_connection = patched
    try:
        yield
    finally:
        socket.create_connection = original


def active_proxy() -> str:
    """当前进程生效的代理（由 netproxy.install 记下来的那个）。"""
    return getattr(netproxy, "ACTIVE", "") or ""

