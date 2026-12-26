"""从邮件主题 / 正文里抠验证码。

只做一件事：在一段文本里找「验证码」这类词后面紧跟的数字串（4～8 位），
找不到就退一步找「主题里明显是验证码」的独立 6 位数字。
不联网、不猜，宁可不给也不给错。
"""

from __future__ import annotations

import re

# 「验证码」的各种叫法，中英文都覆盖
KEYWORDS = (
    "验证码", "校验码", "验 证 码", "动态码", "动态密码", "确认码", "安全码",
    "登录码", "激活码", "一次性密码", "授权码",
    "verification code", "verify code", "confirmation code", "security code",
    "one-time code", "one time code", "login code", "sign-in code",
    "passcode", "otp", "code",
)

# 关键词后面允许夹杂的字符，然后再吃 4～8 位数字（容忍 123 456 这种分组写法）
_AFTER = re.compile(r"[^0-9]{0,32}?(\d{4,8})(?!\d)")
_SPACED = re.compile(r"[^0-9]{0,24}?(\d{3})[ \-](\d{3})(?!\d)")

# 主题/正文里孤零零的 6 位数字（很多邮件正文只有一行码）
_ALONE6 = re.compile(r"(?<!\d)(\d{6})(?!\d)")

# 明显不是验证码的数字：金额、电话、日期、订单号片段
_BAD = re.compile(r"^(?:19|20)\d\d$")


def _norm(text: str) -> str:
    out = (text or "").replace("\u00a0", " ").replace("\u3000", " ")
    return re.sub(r"\s+", " ", out)


def _sane(code: str) -> bool:
    if not code or not code.isdigit():
        return False
    if len(code) < 4 or len(code) > 8:
        return False
    if _BAD.match(code):
        return False
    if len(set(code)) == 1:  # 0000、888888 这类基本不是
        return False
    return True


def extract_code(text: str, *, allow_alone: bool = True) -> str:
    """返回抠到的验证码，抠不到返回空串。"""
    body = _norm(text)
    if not body:
        return ""
    low = body.lower()
    for kw in KEYWORDS:
        pos = 0
        while True:
            hit = low.find(kw, pos)
            if hit < 0:
                break
            pos = hit + len(kw)
            tail = body[pos:pos + 48]
            spaced = _SPACED.search(tail)
            direct = _AFTER.search(tail)
            for m in (spaced, direct):
                if not m:
                    continue
                code = "".join(g for g in m.groups() if g)
                if _sane(code):
                    return code
    if allow_alone:
        # 没有关键词时，只在文本很短（主题/一句话）或位数唯一时兜底
        cands = [c for c in _ALONE6.findall(body) if _sane(c)]
        if len(set(cands)) == 1:
            return cands[0]
    return ""
