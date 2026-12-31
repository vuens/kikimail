"""暗色阅读：去掉邮件自己写死的浅色底，文字统一成阅读色。

以前的做法是把整段正文 `invert(1) hue-rotate(180deg)` 反色：白底确实变深了，但
品牌黄（GitGuardian 那种黄条）被反成橄榄绿、深色卡片反成灰白、按钮底色变得又脏又花，
用户看着就是「配色很丑」。这里不反色，只做三件事：

1. 邮件里写死的**浅色底**（白卡片、浅灰分隔条、`bgcolor="#fff"`）去掉，露出阅读区底色；
2. 文字统一成当前主题的正文色、链接用强调色，靠 `!important` 压过邮件自带的深色字；
3. 图片一个都不调色 —— 品牌 logo、图表保持原样。

深色底（本来就是黑底白字的设计）保留，浅色底一律透明化。渐变背景只有全部色标都浅
才整块去掉，避免把品牌色渐变弄没。
"""

from __future__ import annotations

import colorsys
import re

# 只列常见的浅色系名字；不认识的色名一律当「深色」原样留着，宁可保守
_NAMED = {
    "white": (255, 255, 255), "snow": (255, 250, 250), "ivory": (255, 255, 240),
    "whitesmoke": (245, 245, 245), "gainsboro": (220, 220, 220),
    "lightgray": (211, 211, 211), "lightgrey": (211, 211, 211),
    "silver": (192, 192, 192), "ghostwhite": (248, 248, 255),
    "aliceblue": (240, 248, 255), "lavender": (230, 230, 250),
    "beige": (245, 245, 220), "linen": (250, 240, 230),
    "seashell": (255, 245, 238), "oldlace": (253, 245, 230),
    "floralwhite": (255, 250, 240), "honeydew": (240, 255, 240),
    "mintcream": (245, 255, 250), "azure": (240, 255, 255),
    "cornsilk": (255, 248, 220), "lemonchiffon": (255, 250, 205),
    "lightyellow": (255, 255, 224), "lightcyan": (224, 255, 255),
    "palegoldenrod": (238, 232, 170), "mistyrose": (255, 228, 225),
    "black": (0, 0, 0), "gray": (128, 128, 128), "grey": (128, 128, 128),
    "dimgray": (105, 105, 105), "dimgrey": (105, 105, 105),
    "darkgray": (169, 169, 169), "darkgrey": (169, 169, 169),
}

# 相对亮度到多少算「浅色底」：0.38 能吃掉 #f6f8fc / #eee / #ccc 这类，
# 又不会把中等灰、品牌蓝误伤成透明
LIGHT_CUT = 0.38

# 保留下来的深色底再压一层：品牌蓝按钮（亮度 0.6）压到 0.2 就变成深蓝，
# 上面的浅色字才看得清；本来就很黑的黑卡片基本不变
DIM_TO = 0.2

_HEX_RE = re.compile(r"#([0-9a-fA-F]{3,8})\b")
_FUNC_RE = re.compile(r"rgba?\(([^)]*)\)", re.I)
_GRAD_RE = re.compile(r"(?:repeating-)?(?:linear|radial|conic)-gradient\([^()]*\)", re.I)
_CSS_BG_RE = re.compile(r"(?<![-\w])(background(?:-color)?)\s*:\s*([^;{}\"']+)", re.I)
_CSS_BORDER_RE = re.compile(r"(?<![-\w])(border(?:-(?:top|right|bottom|left))?(?:-color)?)\s*:\s*([^;{}\"']+)", re.I)
_BGCOLOR_ATTR_RE = re.compile(r"(\sbgcolor\s*=\s*)(\"[^\"]*\"|'[^']*'|[^\s>]+)", re.I)


def _from_hex(text: str):
    h = text.lstrip("#")
    if len(h) in (3, 4):
        try:
            return (int(h[0] * 2, 16), int(h[1] * 2, 16), int(h[2] * 2, 16))
        except ValueError:
            return None
    if len(h) in (6, 8):
        try:
            return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
        except ValueError:
            return None
    return None


def _from_func(inner: str):
    parts = [p for p in re.split(r"[,\s/]+", inner.strip()) if p]
    if len(parts) < 3:
        return None
    vals = []
    for p in parts[:3]:
        try:
            if p.endswith("%"):
                vals.append(max(0, min(255, round(float(p[:-1]) * 2.55))))
            else:
                vals.append(max(0, min(255, int(round(float(p))))))
        except ValueError:
            return None
    return tuple(vals)


def parse_color(token: str):
    """把 `#fff` / `#ffffff` / `rgb(1,2,3)` / `rgba(...)` / 常见色名解成 RGB。"""
    t = (token or "").strip().strip("\"'").lower()
    if not t:
        return None
    if t in ("transparent", "none", "inherit", "initial", "currentcolor", "unset"):
        return None
    if t.startswith("#"):
        return _from_hex(t)
    m = _FUNC_RE.fullmatch(t)
    if m:
        return _from_func(m.group(1))
    return _NAMED.get(t)


def _linear(rgb) -> float:
    def chan(c: int) -> float:
        v = c / 255.0
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = rgb
    return 0.2126 * chan(r) + 0.7152 * chan(g) + 0.0722 * chan(b)


def is_light(token: str) -> bool:
    """这个颜色当背景算不算「浅色」。解析不出来就当深色（不动它）。"""
    rgb = parse_color(token)
    if rgb is None:
        return False
    return _linear(rgb) >= LIGHT_CUT


def _colors_in(text: str):
    found = []
    for m in _HEX_RE.finditer(text):
        rgb = _from_hex(m.group(0))
        if rgb:
            found.append(rgb)
    for m in _FUNC_RE.finditer(text):
        rgb = _from_func(m.group(1))
        if rgb:
            found.append(rgb)
    return found


def _split_important(value: str):
    v = value.strip()
    m = re.search(r"!\s*important\s*$", v, re.I)
    if m:
        return v[:m.start()].strip(), v[m.start():].strip()
    return v, ""


def dim_color(token: str, to: float = DIM_TO) -> str:
    """把保留下来的深色底再压暗：色相不动，亮度封顶到 `to`。"""
    rgb = parse_color(token)
    if rgb is None:
        return token
    h, l, s = colorsys.rgb_to_hls(rgb[0] / 255, rgb[1] / 255, rgb[2] / 255)
    if l <= to:
        return token
    r, g, b = colorsys.hls_to_rgb(h, to, s)
    return "#%02x%02x%02x" % (round(r * 255), round(g * 255), round(b * 255))


def _dim_tokens(text: str) -> str:
    """渐变里每个色标都压一层暗。"""
    text = _HEX_RE.sub(lambda m: dim_color(m.group(0)), text)
    return _FUNC_RE.sub(lambda m: dim_color(m.group(0)), text)


def map_bg_value(value: str) -> str:
    """把一个 background / background-color 的值改成「暗色下该留的样子」。"""
    body, important = _split_important(value)
    low = body.lower()
    if not low:
        return value

    # 图片背景：图片留着，前面垫底的浅色去掉
    if "url(" in low:
        head = re.match(r"^([^,]*?)\s+(?=url\()", body)
        if head:
            rgb = parse_color(head.group(1).strip())
            if rgb is not None and _linear(rgb) >= LIGHT_CUT:
                rest = body[head.end():].strip()
                return (rest + (" " + important if important else "")).strip()
        return value

    # 渐变：色标全浅就整块去掉；有品牌色就留着，只把每个色标压暗
    grads = _GRAD_RE.findall(body)
    if grads:
        colors = []
        for g in grads:
            colors += _colors_in(g)
        if colors and all(_linear(c) >= LIGHT_CUT for c in colors):
            return "transparent" + (" " + important if important else "")
        return _dim_tokens(body) + (" " + important if important else "")

    rgb = parse_color(body)
    if rgb is None:
        return value
    if _linear(rgb) >= LIGHT_CUT:
        return "transparent" + (" " + important if important else "")
    return dim_color(body) + (" " + important if important else "")


def map_border_value(value: str, border_color: str) -> str:
    """边框里的浅色（白框、浅灰分隔线）换成主题的线色，深色边框压暗一点。"""
    body, important = _split_important(value)
    out = []
    changed = False
    for token in re.split(r"(\s+)", body):
        if not token.strip():
            out.append(token)
            continue
        rgb = parse_color(token)
        if rgb is None:
            out.append(token)
            continue
        if _linear(rgb) >= LIGHT_CUT:
            out.append(border_color)
            changed = True
        else:
            out.append(dim_color(token, 0.28))
            changed = True
    text = "".join(out) if changed else body
    return text + (" " + important if important else "")


def _css_repl(m: re.Match) -> str:
    return f"{m.group(1)}: {map_bg_value(m.group(2))};"


def _border_repl(border_color: str):
    def repl(m: re.Match) -> str:
        return f"{m.group(1)}: {map_border_value(m.group(2), border_color)};"
    return repl


def _attr_repl(m: re.Match) -> str:
    raw = m.group(2).strip("\"'")
    rgb = parse_color(raw)
    if rgb is None:
        return m.group(0)
    if _linear(rgb) >= LIGHT_CUT:
        return ""          # 浅色 bgcolor 直接去掉，不要留个 "transparent" 让老引擎犯迷糊
    dim = dim_color(raw)   # 深色底也压一层，按钮上的浅色字才清楚
    if dim == raw:
        return m.group(0)
    return f'{m.group(1)}"{dim}"'


def darken_html(html: str, palette: dict) -> str:
    """暗色主题下把一段邮件正文处理成「深底浅字」。已经处理过的原样返回。"""
    if not html or palette.get("name") != "dark":
        return html
    if 'class="km-body"' in html:
        return html
    line = palette.get("border_strong") or palette.get("border") or "#3b4352"
    out = _CSS_BG_RE.sub(_css_repl, html)
    out = _CSS_BORDER_RE.sub(_border_repl(line), out)
    out = _BGCOLOR_ATTR_RE.sub(_attr_repl, out)
    return f'<div class="km-body">{out}</div>'


def dark_css(palette: dict) -> str:
    """配 `darken_html` 的那份样式：文字、链接、引用块的强制色。"""
    link = palette.get("accent_dark") or palette["accent"]
    return f"""
    <style>
      .km-body {{ background: transparent; }}
      .km-body, .km-body * {{ color: {palette['text']} !important; }}
      .km-body a, .km-body a * {{ color: {link} !important; }}
      .km-body blockquote, .km-body blockquote * {{ color: {palette['text_mid']} !important; }}
      .km-body img, .km-body video, .km-body svg {{ filter: none; }}
    </style>
    """
