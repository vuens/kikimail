"""正文翻译：不依赖任何密钥，按顺序尝试几个公开的免费接口。

- Google 公开端（gtx）：质量最好，单次可分片到 1800 字符
- MyMemory：备用，单次 450 字符以内
两个都失败时抛 TranslateError，界面提示「翻译失败」而不是静默。

译文按（邮件 id, 目标语言）落库缓存，同一封邮件第二次打开不再走网络。
"""

from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) KikiMail"
CJK = re.compile(r"[\u4e00-\u9fff]")
SPLIT = re.compile(r"(?<=[。！？；!?;\.\n])")

LANGS = {"zh-CN": "中文", "en": "英文", "ja": "日文", "ko": "韩文", "ru": "俄文"}
GGL_LANGS = {"zh-CN": "zh-CN", "en": "en", "ja": "ja", "ko": "ko", "ru": "ru"}
MM_LANGS = {"zh-CN": "zh-CN", "en": "en-GB", "ja": "ja-JP", "ko": "ko-KR", "ru": "ru-RU"}


class TranslateError(Exception):
    pass


def looks_chinese(text: str) -> bool:
    """粗略判断：中文字符占比超过 12% 就当它是中文。"""
    sample = (text or "")[:2000]
    letters = [ch for ch in sample if ch.isalpha() or CJK.match(ch)]
    if not letters:
        return False
    return len(CJK.findall(sample)) / max(1, len(letters)) > 0.12


def pick_target(text: str, preferred: str = "") -> str:
    """默认中文↔英文互译：正文是中文就译成英文，否则译成中文。"""
    if preferred in LANGS:
        return preferred
    return "en" if looks_chinese(text) else "zh-CN"


def split_chunks(text: str, limit: int) -> list[str]:
    """按句切开再拼到 limit 以内，尽量不把一句话切两半。"""
    text = (text or "").replace("\r\n", "\n").strip()
    if not text:
        return []
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    buf = ""
    for piece in SPLIT.split(text):
        if not piece:
            continue
        while len(piece) > limit:      # 单句就超长，硬切
            head, piece = piece[:limit], piece[limit:]
            if buf:
                chunks.append(buf)
                buf = ""
            chunks.append(head)
        if len(buf) + len(piece) <= limit:
            buf += piece
        else:
            if buf:
                chunks.append(buf)
            buf = piece
    if buf:
        chunks.append(buf)
    return [c for c in chunks if c.strip()]


def _system_proxy() -> dict:
    """取系统代理（Windows 注册表里的 Clash/v2ray 之类）。

    注意：进程环境里只要有任何 *_PROXY 变量，urllib 的 getproxies() 就不再读注册表，
    所以这里先手动读注册表，读不到才退回环境变量。
    """
    proxies: dict = {}
    try:
        import winreg

        path = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            enable = winreg.QueryValueEx(key, "ProxyEnable")[0]
            server = winreg.QueryValueEx(key, "ProxyServer")[0]
        if enable and server:
            server = str(server).split(";")[0]
            if "=" in server:
                server = server.split("=", 1)[1]
            if not server.startswith("http"):
                server = "http://" + server
            proxies = {"http": server, "https": server}
    except Exception:  # noqa: BLE001 非 Windows 或没配代理
        proxies = {}
    if proxies:
        return proxies
    env = urllib.request.getproxies()
    for scheme in ("http", "https"):
        if env.get(scheme):
            proxies[scheme] = env[scheme]
    return proxies


def _http_get(url: str, timeout: float = 12.0) -> str:
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler(_system_proxy()),
        urllib.request.HTTPSHandler(),
    )
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with opener.open(req, timeout=timeout) as resp:  # noqa: S310
        return resp.read().decode("utf-8", "replace")


def _google(chunk: str, target: str, timeout: float) -> str:
    query = urllib.parse.urlencode({
        "client": "gtx", "sl": "auto", "tl": GGL_LANGS.get(target, "zh-CN"),
        "dt": "t", "q": chunk,
    })
    raw = _http_get("https://translate.googleapis.com/translate_a/single?" + query, timeout)
    data = json.loads(raw)
    parts = [seg[0] for seg in (data[0] or []) if seg and seg[0]]
    out = "".join(parts).strip()
    if not out:
        raise TranslateError("Google 没有返回译文")
    return out


def _mymemory(chunk: str, target: str, timeout: float) -> str:
    query = urllib.parse.urlencode({
        "q": chunk, "langpair": "autodetect|" + MM_LANGS.get(target, "zh-CN"),
    })
    raw = _http_get("https://api.mymemory.translated.net/get?" + query, timeout)
    data = json.loads(raw)
    if int(data.get("responseStatus") or 0) != 200:
        raise TranslateError(str(data.get("responseDetails") or "MyMemory 拒绝了请求"))
    out = ((data.get("responseData") or {}).get("translatedText") or "").strip()
    if not out or "MYMEMORY WARNING" in out.upper():
        raise TranslateError("MyMemory 配额用尽")
    return out


# name, 单次上限, 实现
PROVIDERS = [
    ("google", 1800, _google),
    ("mymemory", 450, _mymemory),
]


def translate_text(text: str, target: str = "zh-CN", timeout: float = 12.0,
                   progress=None) -> str:
    """把 text 译成 target；先 Google 再 MyMemory，整段都失败才报错。"""
    text = (text or "").strip()
    if not text:
        return ""
    if target.startswith("zh") and looks_chinese(text):
        return text  # 本来就是中文，不必来回折腾
    last = ""
    for _name, limit, fn in PROVIDERS:
        chunks = split_chunks(text, limit)
        outs: list[str] = []
        try:
            for i, chunk in enumerate(chunks):
                outs.append(fn(chunk, target, timeout))
                if progress:
                    progress(i + 1, len(chunks))
            out = "\n".join(outs).strip()
            if out:
                return out
        except Exception as exc:  # noqa: BLE001 换下一个接口
            last = f"{type(exc).__name__}: {exc}"
            continue
    raise TranslateError("所有翻译接口都不可用（" + last + "）")


def body_text_of(row: dict) -> str:
    """取正文纯文本：优先 body_text，没有就把 HTML 压成文本。"""
    from .mailparse import html_to_text

    text = (row.get("body_text") or "").strip()
    if text:
        return text
    html = row.get("body_html") or ""
    if not html.strip():
        return ""
    return html_to_text(html).strip()
