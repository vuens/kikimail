"""规则包。

规则内容不写死在程序里，放在仓库的 rules/*.json，客户端定期拉取，
装进本地 rules 表（source 记成 pack:<id>），可整体停用/更新。

拉取失败时沿用上一次成功的缓存和已装规则，不影响收发信。
"""

from __future__ import annotations

import base64
import json
import pathlib
import time
import urllib.error
import urllib.parse
import urllib.request

from .config import app_home
from .rules import ACTIONS, FIELDS, OPS

GH = "https://cdn.jsdelivr.net/gh/vuens/kikimail@main/rules/"
GH_RAW = "https://raw.githubusercontent.com/vuens/kikimail/main/rules/"
GITEE_API = "https://gitee.com/api/v5/repos/vuens/kikimail/contents/rules/"

# 按顺序试：jsdelivr（国内直连稳定）→ GitHub raw → Gitee API（base64 取内容）
SOURCES = (
    {"name": "jsdelivr", "kind": "raw", "index": GH + "packs.json"},
    {"name": "github", "kind": "raw", "index": GH_RAW + "packs.json"},
    {"name": "gitee", "kind": "gitee", "index": GITEE_API + "packs.json"},
)

# 老代码里按名字引用的入口，保留成第一个源的地址
INDEX_URLS = tuple(s["index"] for s in SOURCES)

CACHE_NAME = "rulepacks.json"
AUTO_KEY = "rulepacks_auto"
LAST_KEY = "rulepacks_last"
AUTO_INTERVAL_DAYS = 3
BASE_PRIORITY = {"spam-cn": 10, "promo": 30, "bills": 40, "digest": 50}


def cache_path() -> pathlib.Path:
    return app_home() / CACHE_NAME


def _get(url: str, timeout: int = 15) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "KikiMail", "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _gitee_file(url: str, timeout: int = 15) -> bytes:
    """Gitee contents 接口：{content: base64, encoding: base64}。"""
    data = json.loads(_get(url + "?ref=main", timeout).decode("utf-8"))
    content = data.get("content") or ""
    return base64.b64decode(content)


def fetch_text(src: dict, file: str = "", timeout: int = 15) -> str:
    """按源类型取索引或某个包文件，统一返回 UTF-8 文本。"""
    if src["kind"] == "raw":
        url = src["index"] if not file else pack_url(src["index"], file)
        return _get(url, timeout).decode("utf-8-sig")
    # gitee：索引是 .../contents/rules/packs.json，包文件同目录
    base = src["index"].rsplit("/", 1)[0] + "/"
    return _gitee_file(base + (file or "packs.json"), timeout).decode("utf-8-sig")


def _pack_text(src: dict, file: str, timeout: int = 15) -> str:
    """单个包文件：优先用索引所在的源，失败就换其余源再试，全不通才抛。"""
    order = [src] + [s for s in SOURCES if s is not src]
    last: Exception | None = None
    for one in order:
        try:
            return fetch_text(one, file, min(timeout, 10))
        except (urllib.error.URLError, OSError, ValueError, json.JSONDecodeError) as exc:
            last = exc
    raise last if last else ValueError("取不到规则包")


def load_cache() -> dict:
    try:
        return json.loads(cache_path().read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def save_cache(data: dict):
    try:
        cache_path().write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
    except OSError:
        pass


# ------------------------------------------------------------------ 解析/校验
def pack_url(base: str, file: str) -> str:
    return urllib.parse.urljoin(base, file)


def validate_rule(rule: dict) -> str:
    """返回错误说明，空串表示合法。"""
    if not str(rule.get("name") or "").strip():
        return "规则缺名字"
    conds = rule.get("conditions") or []
    if not isinstance(conds, list) or not conds:
        return f"「{rule.get('name')}」没有条件"
    for c in conds:
        if not isinstance(c, dict):
            return f"「{rule.get('name')}」条件格式不对"
        if c.get("field") not in FIELDS:
            return f"「{rule.get('name')}」字段 {c.get('field')} 不支持"
        if c.get("op") not in OPS:
            return f"「{rule.get('name')}」操作 {c.get('op')} 不支持"
        if c.get("field") != "has_attachment" and c.get("value") in (None, ""):
            return f"「{rule.get('name')}」条件缺值"
        if c.get("op") == "regex":
            import re

            try:
                re.compile(str(c.get("value")))
            except re.error:
                return f"「{rule.get('name')}」正则写错了"
    acts = rule.get("actions") or []
    if not isinstance(acts, list) or not acts:
        return f"「{rule.get('name')}」没有动作"
    for a in acts:
        if not isinstance(a, dict) or a.get("type") not in ACTIONS:
            return f"「{rule.get('name')}」动作 {a.get('type') if isinstance(a, dict) else a} 不支持"
        if a["type"] in ("label", "move") and not str(a.get("value") or "").strip():
            return f"「{rule.get('name')}」动作缺值"
    return ""


def parse_pack(data, fallback_id: str = "") -> dict:
    """把 JSON（dict 或 bytes/str）整理成标准包结构，非法就抛 ValueError。"""
    if isinstance(data, (bytes, bytearray)):
        data = data.decode("utf-8-sig")
    if isinstance(data, str):
        data = json.loads(data)
    if not isinstance(data, dict):
        raise ValueError("规则包不是 JSON 对象")
    pid = str(data.get("id") or fallback_id or "").strip()
    if not pid:
        raise ValueError("规则包缺 id")
    rules = []
    for raw in data.get("rules") or []:
        if not isinstance(raw, dict):
            continue
        rule = {
            "name": str(raw.get("name") or "").strip(),
            "match_all": 1 if raw.get("match_all", 1) else 0,
            "conditions": [
                {
                    "field": c.get("field"),
                    "op": c.get("op"),
                    "value": "" if c.get("value") is None else str(c.get("value")),
                }
                for c in (raw.get("conditions") or [])
                if isinstance(c, dict)
            ],
            "actions": [
                {"type": a.get("type"), "value": str(a.get("value") or "")}
                for a in (raw.get("actions") or [])
                if isinstance(a, dict)
            ],
        }
        err = validate_rule(rule)
        if err:
            raise ValueError(err)
        rules.append(rule)
    if not rules:
        raise ValueError("规则包里没有规则")
    return {
        "id": pid,
        "name": str(data.get("name") or pid),
        "version": str(data.get("version") or ""),
        "updated": str(data.get("updated") or ""),
        "note": str(data.get("note") or ""),
        "rules": rules,
    }


def parse_index(data) -> dict:
    if isinstance(data, (bytes, bytearray)):
        data = data.decode("utf-8-sig")
    if isinstance(data, str):
        data = json.loads(data)
    if not isinstance(data, dict) or not isinstance(data.get("packs"), list):
        raise ValueError("规则包索引格式不对")
    packs = []
    for item in data["packs"]:
        if not isinstance(item, dict):
            continue
        pid = str(item.get("id") or "").strip()
        file = str(item.get("file") or "").strip()
        if not pid or not file:
            continue
        packs.append({
            "id": pid,
            "name": str(item.get("name") or pid),
            "version": str(item.get("version") or ""),
            "file": file,
            "desc": str(item.get("desc") or ""),
        })
    if not packs:
        raise ValueError("索引里没有规则包")
    return {"schema": data.get("schema", 1), "updated": str(data.get("updated") or ""), "packs": packs}


# ------------------------------------------------------------------ 安装
def source_of(pack_id: str) -> str:
    return f"pack:{pack_id}"


def installed(store, pack_id: str) -> list[dict]:
    src = source_of(pack_id)
    return [r for r in store.rules() if (r.get("source") or "") == src]


def install(store, pack: dict) -> int:
    """把包写进 rules 表：同名的保留用户改过的启用状态，包内删掉的规则一并清掉。"""
    src = source_of(pack["id"])
    old = {r.get("name"): r for r in installed(store, pack["id"])}
    keep = set()
    base = BASE_PRIORITY.get(pack["id"], 80)
    for i, rule in enumerate(pack["rules"]):
        keep.add(rule["name"])
        prev = old.get(rule["name"])
        row = {
            "id": prev["id"] if prev else None,
            "name": rule["name"],
            "enabled": prev.get("enabled", 1) if prev else 1,
            "priority": base + i,
            "match_all": rule["match_all"],
            "account_id": None,
            "conditions": rule["conditions"],
            "actions": rule["actions"],
            "source": src,
        }
        store.save_rule(row)
    for name, prev in old.items():
        if name not in keep:
            store.delete_rule(prev["id"])
    return len(pack["rules"])


def pack_state(store, pid: str) -> dict:
    rows = installed(store, pid)
    return {
        "count": len(rows),
        "enabled": sum(1 for r in rows if r.get("enabled")),
    }


# ------------------------------------------------------------------ 拉取
def sync(store, force: bool = True, timeout: int = 15) -> dict:
    """拉索引 → 逐个下载 → 安装。返回 {ok, packs, error}。"""
    cache = load_cache()
    index, src, err = None, None, ""
    for one in SOURCES:
        try:
            index = parse_index(fetch_text(one, "", timeout))
            src = one
            break
        except (urllib.error.URLError, OSError, ValueError, json.JSONDecodeError) as exc:
            err = f"{one['name']}: {type(exc).__name__}: {exc}"
    if index is None:
        # 网络不通：记下失败原因，已装的规则照常生效
        return {"ok": False, "packs": [], "error": err or "网络不可用", "cached": bool(cache)}

    result = []
    fetched = {}
    errors = {}
    for item in index["packs"]:
        try:
            pack = parse_pack(_pack_text(src, item["file"], timeout), item["id"])
        except (urllib.error.URLError, OSError, ValueError, json.JSONDecodeError) as exc:
            errors[item["id"]] = f"{type(exc).__name__}: {exc}"
            result.append({**item, "ok": False, "error": errors[item["id"]], "count": 0})
            continue
        count = install(store, pack)
        fetched[pack["id"]] = {
            "version": pack["version"],
            "updated": pack["updated"],
            "count": count,
            "file": item["file"],
        }
        result.append({**item, "ok": True, "error": "", "count": count, "version": pack["version"]})

    store.set_setting(LAST_KEY, str(int(time.time())))
    store.set_setting("rulepack_meta", json.dumps(fetched, ensure_ascii=False))
    store.set_setting("rulepack_errors", json.dumps(errors, ensure_ascii=False))
    save_cache({"index": index, "source": src["name"], "packs": fetched,
                "errors": errors, "at": int(time.time())})
    return {"ok": True, "packs": result, "error": "", "cached": False, "errors": errors}


def meta(store) -> dict:
    try:
        return json.loads(store.get_setting("rulepack_meta", "{}") or "{}")
    except ValueError:
        return {}


def errors(store) -> dict:
    """上次拉取失败的原因：{包 id: 错误描述}。"""
    try:
        data = json.loads(store.get_setting("rulepack_errors", "{}") or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def last_check(store) -> int:
    try:
        return int(store.get_setting(LAST_KEY, "0") or 0)
    except ValueError:
        return 0


def auto_enabled(store) -> bool:
    return (store.get_setting(AUTO_KEY, "1") or "1") != "0"


def auto_sync(store) -> bool:
    """到点就更新；返回是否真的跑了。"""
    if not auto_enabled(store):
        return False
    if time.time() - last_check(store) < AUTO_INTERVAL_DAYS * 86400:
        return False
    try:
        sync(store)
    except Exception:  # 自动更新不许影响正常收信
        return False
    return True
