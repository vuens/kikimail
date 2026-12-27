"""网络代理：给所有 urllib 请求装一个全局 opener。

只覆盖走 urllib 的部分：WebDAV 同步与云附件、翻译、链接安全检测、OAuth、规则包。
IMAP / SMTP 是裸 socket，imaplib 不支持代理，得靠系统或路由器层面设。
"""

from __future__ import annotations

import urllib.request


def proxy_url(store) -> str:
    return (store.get_setting("proxy_url", "") or "").strip()


def install(store) -> str:
    """按当前设置重装全局 opener；返回生效的代理地址（空串表示直连/跟系统）。"""
    url = proxy_url(store)
    if url:
        handler = urllib.request.ProxyHandler({"http": url, "https": url})
    else:
        handler = urllib.request.ProxyHandler()      # 无参 = 跟环境变量 / 系统设置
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
