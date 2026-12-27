"""网络代理：给所有 urllib 请求装一个全局 opener。

只覆盖走 urllib 的部分：WebDAV 同步与云附件、翻译、链接安全检测、OAuth、规则包。
IMAP / SMTP 是裸 socket，imaplib 不支持代理，得靠系统或路由器层面设。
"""

from __future__ import annotations

import time
import urllib.error
import urllib.request


def proxy_url(store) -> str:
    return (store.get_setting("proxy_url", "") or "").strip()


def system_proxy() -> str:
    """读 Windows「Internet 选项」里的代理，返回 http://host:port（没有就空串）。

    ProxyServer 可能是 "127.0.0.1:7897"，也可能是 "http=...;https=..."，两种都认。
    """
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r"Software\Microsoft\Windows\CurrentVersion\Internet Settings")
        try:
            enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
        except OSError:
            enabled = 0
        try:
            server, _ = winreg.QueryValueEx(key, "ProxyServer")
        except OSError:
            server = ""
        finally:
            winreg.CloseKey(key)
        if not enabled or not server:
            return ""
        server = str(server).strip()
        if "=" in server:
            parts = {}
            for chunk in server.split(";"):
                if "=" in chunk:
                    k, v = chunk.split("=", 1)
                    parts[k.strip().lower()] = v.strip()
            server = parts.get("https") or parts.get("http") or ""
        if not server:
            return ""
        if "://" not in server:
            server = "http://" + server
        return server
    except Exception:
        return ""


def effective(store) -> str:
    """真正生效的代理：设置里填了就用它，没填就跟系统代理。"""
    return proxy_url(store) or system_proxy()


def proxy_host_of(url: str) -> str:
    """http://127.0.0.1:7897 → 127.0.0.1（拆给界面两个格子用）。"""
    url = (url or "").strip()
    if not url:
        return ""
    body = url.split("://", 1)[-1]
    return body.split(":", 1)[0].strip("/ ")


def proxy_port_of(url: str) -> int:
    url = (url or "").strip()
    if not url:
        return 0
    body = url.split("://", 1)[-1]
    if ":" not in body:
        return 0
    try:
        return int(body.split(":", 1)[1].strip("/ "))
    except ValueError:
        return 0


# 当前生效的代理地址，供 IMAP / SMTP 的隧道用（proxyconn 读它）
ACTIVE = ""


def install(store) -> str:
    """按当前设置重装全局 opener；返回生效的代理地址（空串表示直连）。"""
    global ACTIVE
    url = effective(store)
    ACTIVE = url
    if url:
        handler = urllib.request.ProxyHandler({"http": url, "https": url})
    else:
        handler = urllib.request.ProxyHandler({})      # 明确不给代理，免得又绕回注册表
    urllib.request.install_opener(urllib.request.build_opener(handler))
    return url


def check(url: str, timeout: int = 5) -> bool:
    """测试代理能不能用（连 www.msftconnecttest.com 的 204 页面）。"""
    url = (url or "").strip()
    if not url:
        return True
    try:
        req = urllib.request.Request("http://www.msftconnecttest.com/connecttest.txt",
                                     headers={"User-Agent": "KikiMail-ProxyCheck/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status == 200
    except OSError:
        return False


def probe(proxy: str, url: str = "https://www.gstatic.com/generate_204", timeout: int = 8):
    """用指定代理去连一次目标地址，返回 (是否通, 耗时秒, 说明)。

    单独建 opener，不动全局那个，界面上点「测试」不会影响正在跑的请求。
    """
    proxy = (proxy or "").strip()
    handlers = [urllib.request.ProxyHandler({"http": proxy, "https": proxy})] if proxy else \
               [urllib.request.ProxyHandler({})]
    opener = urllib.request.build_opener(*handlers)
    req = urllib.request.Request(url, headers={"User-Agent": "KikiMail-ProxyCheck/1.0"})
    started = time.time()
    try:
        with opener.open(req, timeout=timeout) as resp:
            return True, time.time() - started, f"已接通（HTTP {resp.status}）"
    except urllib.error.HTTPError as exc:
        # 4xx 也算通：说明代理把请求送出去了，只是这个地址不接受裸 GET
        return True, time.time() - started, f"已接通（HTTP {exc.code}）"
    except Exception as exc:
        return False, time.time() - started, str(exc)
