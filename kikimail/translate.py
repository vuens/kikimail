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


def html_to_text_of(html: str) -> str:
    """HTML 压成纯文本（译文缓存里那份 text 就是它，线程视图、朗读还要用）。"""
    from .mailparse import html_to_text

    return html_to_text(html or "").strip()


# ---------------------------------------------------------------- 原位翻译（HTML）
# 「直接在原文上翻译」：只替换 HTML 里的文字，标签、表格、按钮、内联样式全留着，
# 排出来的版式跟原文一模一样，只是字变了。做法是按标签把 HTML 切成碎片，
# 只翻纯文本碎片，然后把译文填回原来的位置。
SEP = "\u241f"                      # 单元分隔符：一段拼一起翻，回来再按它切开
_TAG_SPLIT = re.compile(r"(<[^>]*>)")
_TAG_NAME = re.compile(r"<\s*(/?)\s*([a-zA-Z0-9]+)")
_SKIP_TAGS = {"style", "script", "head", "title", "noscript", "template"}
_ENTITY = re.compile(r"&[a-zA-Z#0-9]{1,8};")
_URLISH = re.compile(r"^(?:https?://|www\.|mailto:|\S+@\S+\.\S+$)", re.IGNORECASE)
_HAS_LETTER = re.compile(r"[A-Za-z\u4e00-\u9fff]")


def html_text_parts(html: str) -> tuple[list[str], list[int]]:
    """按标签把 HTML 切成碎片，返回 (碎片, 可翻译的文本碎片下标)。

    跳过 style/script/head/title 里的内容（CSS、JS 不是给人读的），
    跳过纯符号、纯数字、`&nbsp;` 这类实体、URL、邮箱地址。
    """
    parts = _TAG_SPLIT.split(html or "")
    skip = 0
    idxs: list[int] = []
    for i, part in enumerate(parts):
        if i % 2:                                  # 奇数位是标签
            m = _TAG_NAME.match(part)
            if m and m.group(2).lower() in _SKIP_TAGS:
                skip = max(0, skip + (-1 if m.group(1) else 1))
            continue
        if skip or not part.strip():
            continue
        core = part.strip()
        if len(core) < 2 or not _HAS_LETTER.search(_ENTITY.sub("", core)):
            continue        # 纯 `&nbsp;` 之类的空白实体、纯符号：不翻
        if _ENTITY.fullmatch(core) or _URLISH.match(core):
            continue
        idxs.append(i)
    return parts, idxs


def _needs_translation(text: str, target: str) -> bool:
    """这段文字是否「该被翻掉」：译成中文却仍是纯英文 / 译成英文却仍是纯中文。"""
    if not text.strip():
        return False
    has_latin = bool(re.search(r"[A-Za-z]", text))
    has_cjk = bool(CJK.search(text))
    if target.startswith("zh"):
        return has_latin and not has_cjk
    return has_cjk


def translate_html(html: str, target: str = "zh-CN", timeout: float = 12.0,
                   progress=None) -> str:
    """在原 HTML 上就地翻：只换文字，不动结构。返回翻好的 HTML。

    一段一段翻太慢、也容易被限流，所以把相邻文本碎片用分隔符拼成一批（1400 字以内）
    发一次；分隔符没带回来（极少见）就退回逐段翻。某段彻底翻不动就保留原文，
    不让整封邮件废掉。
    """
    html = html or ""
    if not html.strip():
        return ""
    from .mailparse import html_to_text

    if target.startswith("zh") and looks_chinese(html_to_text(html)):
        return html
    parts, idxs = html_text_parts(html)
    if not idxs:
        return html

    batches: list[list[int]] = []
    cur: list[int] = []
    size = 0
    for i in idxs:
        n = len(parts[i])
        if cur and size + n > 1400:
            batches.append(cur)
            cur, size = [], 0
        cur.append(i)
        size += n + 1
    if cur:
        batches.append(cur)

    done = 0
    total = len(idxs)
    for batch in batches:
        texts = [parts[i].strip() for i in batch]
        joined = (" " + SEP + " ").join(texts)
        pieces: list[str] = []
        try:
            out = translate_text(joined, target, timeout)
            pieces = [p.strip() for p in out.split(SEP)]
            if len(pieces) != len(batch):
                pieces = []
        except TranslateError:
            pieces = []
        if not pieces:                            # 分隔符被吃掉：逐段翻
            for t in texts:
                try:
                    pieces.append(translate_text(t, target, timeout))
                except TranslateError:
                    pieces.append(t)
                done += 1
                if progress:
                    progress(done, total)
        else:
            done += len(batch)
            if progress:
                progress(done, total)
        # 批量发过去时，个别短句会被原样抄回来（接口偷懒）。这类单独补翻一次。
        fixed: list[str] = []
        for text, piece in zip(texts, pieces):
            if piece and piece.strip() == text.strip() and _needs_translation(text, target):
                try:
                    piece = translate_text(text, target, timeout)
                except TranslateError:
                    piece = text
            fixed.append(piece)
        pieces = fixed
        for idx, piece in zip(batch, pieces):
            original = parts[idx]
            lead = original[:len(original) - len(original.lstrip())]
            trail = original[len(original.rstrip()):]
            parts[idx] = lead + (piece or original.strip()) + trail
    return "".join(parts)
