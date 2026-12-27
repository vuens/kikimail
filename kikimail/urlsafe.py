"""链接安全检测：先跑本地规则，需要时再查 VirusTotal 威胁情报 / BOCE 是否被墙。

本地规则不联网、不花钱，覆盖邮件里最常见的钓鱼特征（punycode 冒充、IP 直连、
"@" 混淆、短链、可疑后缀、登录关键词等）。填了 VirusTotal 的 key，才把域名送去
查「恶意 / 钓鱼」（70+ 引擎）；填了 BOCE 的 key，再补一条「有没有被运营商/防火墙
拦掉、在不在工信部备案黑名单」——这两个是唯一会往外发数据的地方，默认都不启用。
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request

RISK = "risk"          # 明确可疑
WARN = "warn"          # 可疑，提醒一下
SAFE = "safe"          # 本地没看出问题
UNKNOWN = "unknown"    # 没查（没 key 或查失败）

LEVEL_LABELS = {RISK: "有风险", WARN: "可疑", SAFE: "未发现风险", UNKNOWN: "未检测"}
LEVEL_TAGS = {RISK: "risk", WARN: "warn", SAFE: "safe", UNKNOWN: "unknown"}

# 常见短链服务：跳转目标看不见，一律按可疑处理
SHORTENERS = {
    "bit.ly", "t.co", "tinyurl.com", "goo.gl", "ow.ly", "is.gd", "buff.ly",
    "rebrand.ly", "cutt.ly", "shorturl.at", "t.cn", "url.cn", "suo.im",
    "dwz.cn", "sina.lt", "ht.ly", "rb.gy", "short.io", "linktr.ee",
}

# 钓鱼站爱用的后缀（正常业务也会用，所以只给"可疑"不给"有风险"）
RISKY_TLDS = {
    "top", "xyz", "click", "link", "work", "buzz", "rest", "icu", "cam",
    "surf", "bar", "quest", "monster", "lol", "cfd", "sbs", "bond", "cyou",
}

# 钓鱼页面常见的路径词：只在"域名不是知名站点"时才当信号
LURE_WORDS = (
    "login", "signin", "verify", "verification", "secure", "security", "account",
    "update", "password", "passwd", "unlock", "confirm", "billing", "invoice",
    "payment", "wallet", "auth", "session", "reset", "support",
)

# 这些域名出现时不做"关键词"判断，避免把正常邮件吓人
KNOWN_DOMAINS = (
    "qq.com", "tencent.com", "weixin.qq.com", "alipay.com", "taobao.com", "tmall.com",
    "jd.com", "baidu.com", "163.com", "126.com", "aliyun.com", "huaweicloud.com",
    "microsoft.com", "live.com", "outlook.com", "office.com", "apple.com", "icloud.com",
    "google.com", "gmail.com", "youtube.com", "github.com", "gitee.com", "gitlab.com",
    "amazon.com", "paypal.com", "stripe.com", "cloudflare.com", "gov.cn",
    "gov.uk", "gov", "edu.cn", "edu", "org.cn", "ac.cn",
)

_URL_RE = re.compile(r"https?://[^\s<>\"'）】》，。；、]+", re.I)
_HREF_RE = re.compile(r"""href\s*=\s*["']?(https?://[^"'\s>]+)""", re.I)
_TAG_RE = re.compile(r"<[^>]+>")


class UrlSafeError(Exception):
    """检测失败，消息直接给用户看。"""


# ------------------------------------------------------------------ 取链接
def extract_links(text: str, limit: int = 300) -> list[str]:
    """从正文（HTML 或纯文本）里抠出 http(s) 链接，去重保序。"""
    if not text:
        return []
    # 先取 <a href="...">，否则去标签时把地址一起删了
    found = [m.group(1) for m in _HREF_RE.finditer(text)]
    plain = _TAG_RE.sub(" ", text)
    # HTML 里的 &amp; 还原，否则链接尾巴会带 amp;
    plain = plain.replace("&amp;", "&").replace("&nbsp;", " ")
    found.extend(_URL_RE.findall(plain))
    out: list[str] = []
    seen: set[str] = set()
    for raw in found:
        url = (raw or "").replace("&amp;", "&").rstrip(".,;:!?)]}\"'")
        if not url or url in seen:
            continue
        seen.add(url)
        out.append(url)
        if len(out) >= limit:
            break
    return out


def host_of(url: str) -> str:
    try:
        host = urllib.parse.urlsplit(url).hostname or ""
    except ValueError:
        return ""
    return host.strip().strip(".").lower()


def is_ip(host: str) -> bool:
    if not host:
        return False
    if re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", host):
        return True
    return ":" in host and re.fullmatch(r"[0-9a-f:.]+", host) is not None


def _is_known(host: str) -> bool:
    host = host.lower()
    for known in KNOWN_DOMAINS:
        if host == known or host.endswith("." + known):
            return True
    return False


# ------------------------------------------------------------------ 本地规则
def check_local(url: str) -> dict:
    """只看 URL 本身，不联网。返回 {url, host, level, reasons}。"""
    host = host_of(url)
    reasons: list[str] = []
    level = SAFE

    if not host:
        return {"url": url, "host": "", "level": WARN, "reasons": ["链接里解析不出域名"]}

    if is_ip(host):
        level = WARN
        reasons.append("直接用 IP 地址访问，没有域名")
    if "\u3002" in url or "。" in url:
        level = WARN
        reasons.append("域名里混了中文句号，是常见的仿冒写法")
    if "@" in url.split("://", 1)[-1].split("/")[0]:
        level = RISK
        reasons.append("地址里带「@」，真实域名会被藏在后面")
    if host.startswith("xn--") or ".xn--" in host:
        level = RISK
        reasons.append("punycode 域名（形近字仿冒，看着像正规站其实不是）")
    if host.count("-") >= 3:
        level = WARN if level != RISK else level
        reasons.append("域名里连字符过多，常见的随机生成站")
    if len(host) > 40:
        level = WARN if level != RISK else level
        reasons.append("域名超长")
    tld = host.rsplit(".", 1)[-1] if "." in host else ""
    if tld in RISKY_TLDS:
        level = WARN if level != RISK else level
        reasons.append(f".{tld} 是钓鱼站高发后缀")
    if host in SHORTENERS or any(host.endswith("." + s) for s in SHORTENERS):
        level = WARN if level != RISK else level
        reasons.append("短链接，点开前看不到真实目标")
    path = urllib.parse.urlsplit(url).path.lower()
    if not _is_known(host):
        hit = [w for w in LURE_WORDS if w in path or w in url.lower()]
        if hit:
            level = WARN if level != RISK else level
            reasons.append("域名不熟悉，路径却在要你「" + "、".join(hit[:3]) + "」")
    if url.lower().startswith("http://") and level == SAFE:
        reasons.append("不是 https，内容可能被中途看到")
        level = WARN
    return {"url": url, "host": host, "level": level, "reasons": reasons}


# ------------------------------------------------------------------ BOCE 云查
BOCE_LABELS = {"wall": "是否被墙", "blacklist": "备案黑名单"}


def _boce(kind: str, hosts: list[str], key: str, timeout: int = 20) -> dict:
    if not hosts:
        return {}
    query = urllib.parse.urlencode({"key": key, "host": ",".join(hosts)})
    url = f"https://api.boce.com/v3/task/create/{kind}?{query}"
    req = urllib.request.Request(url, method="GET")
    req.add_header("User-Agent", "KikiMail-UrlSafe/1.0")
    req.add_header("Accept", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        raise UrlSafeError(f"BOCE 返回 {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise UrlSafeError(f"连不上 api.boce.com：{exc.reason}") from exc
    except OSError as exc:
        raise UrlSafeError(f"网络错误：{exc}") from exc
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise UrlSafeError("BOCE 返回的不是 JSON") from exc
    if int(data.get("error_code") or 0) != 0:
        msg = (data.get("error") or "").strip() or f"error_code={data.get('error_code')}"
        raise UrlSafeError(f"BOCE 报错：{msg}")
    out = data.get("data") or {}
    return out if isinstance(out, dict) else {}


def boce_check(hosts: list[str], key: str, timeout: int = 20) -> dict:
    """查「是否被运营商/防火墙拦截」和「是否在工信部备案黑名单」。

    返回 {host: {"wall": 0|1, "blacklist": 1|2, "checked": [...]}}：
    wall 0=正常、1=被墙；blacklist 1=正常、2=在黑名单。
    两个接口不必都申请：哪个报错（没申请、没额度）就跳过哪个，另一个照常出结论。
    """
    key = (key or "").strip()
    if not key:
        raise UrlSafeError("没填 BOCE 的 key（到 boce.com 申请后填进设置）")
    hosts = [h for h in dict.fromkeys(hosts) if h]
    if not hosts:
        return {}
    hosts = hosts[:20]          # 接口一次最多 20 个域名
    out: dict[str, dict] = {h: {"wall": 0, "blacklist": 1} for h in hosts}
    checked: list[str] = []
    errors: list[str] = []
    for kind in ("wall", "blacklist"):
        try:
            data = _boce(kind, hosts, key, timeout)
        except UrlSafeError as exc:
            errors.append(f"{BOCE_LABELS[kind]}接口：{exc}")
            continue
        checked.append(kind)
        for host in hosts:
            value = data.get(host)
            if value is None:
                continue
            # wall 只有 0/1；blacklist 只有 1/2。怪值当"没给出结论"，不改写默认
            try:
                out[host][kind] = int(value)
            except (TypeError, ValueError):
                continue
    if not checked:
        raise UrlSafeError("；".join(errors) or "BOCE 没返回结果")
    for host in hosts:
        out[host]["checked"] = checked
    return out


# ------------------------------------------------------------------ VirusTotal 云查
VT_DOMAIN_API = "https://www.virustotal.com/api/v3/domains/"


def _vt_one(host: str, key: str, timeout: int = 15) -> dict | None:
    """查一个域名；库里没有这条返回 None。"""
    url = VT_DOMAIN_API + urllib.parse.quote(host, safe="")
    req = urllib.request.Request(url, method="GET")
    req.add_header("x-apikey", (key or "").strip())
    req.add_header("Accept", "application/json")
    req.add_header("User-Agent", "KikiMail-UrlSafe/1.0")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        if exc.code in (401, 403):
            raise UrlSafeError("VirusTotal 的 key 不对或没权限（401/403）") from exc
        if exc.code == 429:
            raise UrlSafeError("VirusTotal 免费额度用完了（4 次/分钟），等一分钟再查") from exc
        raise UrlSafeError(f"VirusTotal 返回 {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise UrlSafeError(f"连不上 virustotal.com：{exc.reason}") from exc
    except OSError as exc:
        raise UrlSafeError(f"网络错误：{exc}") from exc
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    attrs = ((data.get("data") or {}).get("attributes") or {})
    stats = attrs.get("last_analysis_stats") or {}
    if not stats:
        return None
    return {
        "malicious": int(stats.get("malicious") or 0),
        "suspicious": int(stats.get("suspicious") or 0),
        "harmless": int(stats.get("harmless") or 0),
        "reputation": int(attrs.get("reputation") or 0),
        "checked": True,
    }


def vt_check(hosts: list[str], key: str, timeout: int = 15) -> dict:
    """按域名查 VirusTotal，返回 {host: {malicious, suspicious, ...}}。库里没记录的直接跳过。"""
    key = (key or "").strip()
    if not key:
        raise UrlSafeError("没填 VirusTotal 的 key")
    out: dict[str, dict] = {}
    for host in list(dict.fromkeys(h for h in hosts if h))[:20]:
        info = _vt_one(host, key, timeout)
        if info:
            out[host] = info
    return out


def merge_cloud(rows: list[dict], cloud: dict) -> list[dict]:
    """把云查结果合进本地结果。

    口径：VirusTotal「有 N 个引擎判恶意」→ 有风险，只有"可疑"→ 可疑；
    BOCE wall 1=被墙、blacklist 2=在黑名单 → 有风险；
    旧版 qq/wechat 1=正常 2=被拦截 3=检测失败（保留兼容）。
    """
    names = {"qq": "QQ", "wechat": "微信"}
    for row in rows:
        info = cloud.get(row.get("host") or "")
        if not info:
            continue
        row["cloud"] = info
        extra: list[str] = []
        risk = False
        warn = False

        vt = info.get("vt") or {}
        if vt.get("malicious"):
            risk = True
            extra.append(f"VirusTotal：{vt['malicious']} 个引擎判为恶意网站")
        elif vt.get("suspicious"):
            warn = True
            extra.append(f"VirusTotal：{vt['suspicious']} 个引擎判为可疑")
        elif vt.get("checked") and row.get("level") == SAFE:
            extra.append("VirusTotal 未发现恶意记录")

        if info.get("wall") == 1:
            risk = True
            extra.append("已被运营商/防火墙拦截（国内打不开）")
        if info.get("blacklist") == 2:
            risk = True
            extra.append("在工信部备案黑名单里")

        checked = info.get("checked") or [k for k in ("qq", "wechat") if info.get(k)]
        marks = [f"已被 {names[k]} 拦截" for k in ("qq", "wechat") if info.get(k) == 2]
        fails = [f"{names[k]}检测失败（服务器没给出结论）"
                 for k in ("qq", "wechat") if info.get(k) == 3]
        if marks:
            risk = True
            extra.extend(marks)
        elif (checked and set(checked) <= {"qq", "wechat"} and not extra
              and all(info.get(k) == 1 for k in checked) and row.get("level") == SAFE):
            extra.append(" / ".join(names[k] for k in checked) + " 能正常打开")
        extra.extend(fails)

        if risk:
            row["level"] = RISK
        elif warn and row.get("level") == SAFE:
            row["level"] = WARN
        if extra:
            row["reasons"] = list(row.get("reasons") or []) + extra
    return rows


def check_text(text: str, store=None, use_cloud: bool = True) -> list[dict]:
    """正文 → 逐条链接的检测结果。

    设置里关掉本地规则就整项不干活；云查还要额外勾上那项，并至少填了
    VirusTotal 或 BOCE 其中一个 key。
    """
    if store is not None and store.get_setting("urlsafe_enabled", "1") != "1":
        return []
    urls = extract_links(text)
    rows = [check_local(u) for u in urls]
    if not use_cloud or store is None or not rows:
        return rows
    if store.get_setting("urlsafe_cloud", "0") != "1":
        return rows
    vt_key = (store.get_setting("vt_key", "") or "").strip()
    boce_key = (store.get_setting("boce_key", "") or "").strip()
    if not vt_key and not boce_key:
        return rows
    hosts = [r["host"] for r in rows if r.get("host") and not is_ip(r["host"])]
    if not hosts:
        return rows
    cloud: dict[str, dict] = {}
    error = ""
    if vt_key:
        try:
            for host, info in vt_check(hosts, vt_key).items():
                cloud.setdefault(host, {})["vt"] = info
        except UrlSafeError as exc:
            error = str(exc)
    if boce_key:
        try:
            for host, info in boce_check(hosts, boce_key).items():
                cloud.setdefault(host, {}).update(info)
        except UrlSafeError as exc:
            error = (error + "；" if error else "") + str(exc)
    if not cloud:
        if error:
            for row in rows:
                row["error"] = error
        return rows
    rows = merge_cloud(rows, cloud)
    if error:
        for row in rows:
            row["error"] = error
    return rows


# ------------------------------------------------------------------ 汇总
def summarize(rows: list[dict]) -> str:
    """一句话结论，给状态栏/弹窗标题用。"""
    if not rows:
        return "这封邮件里没有可点的链接"
    risk = sum(1 for r in rows if r.get("level") == RISK)
    warn = sum(1 for r in rows if r.get("level") == WARN)
    if risk:
        return f"{len(rows)} 个链接，{risk} 个有风险" + (f"、{warn} 个可疑" if warn else "")
    if warn:
        return f"{len(rows)} 个链接，{warn} 个可疑"
    return f"{len(rows)} 个链接，本地没发现问题"


def level_text(row: dict) -> str:
    return LEVEL_LABELS.get(row.get("level") or UNKNOWN, "未检测")
