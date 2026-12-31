"""OAuth2 授权登录（Gmail / Microsoft）。

设计要点：
- 走系统默认浏览器授权，绝不内嵌 WebView（Google 会以 disallowed_useragent 拒绝）。
- 授权完成后浏览器跳回本机回环地址 http://localhost:<随机端口>/callback，
  本进程临时起一个只响一次的 HTTP 服务接 code（同时听 127.0.0.1 与 ::1，
  免得系统把 localhost 解析成 IPv6 时接不到）。
- PKCE（S256）全程使用；Google 桌面客户端还要 client_secret，微软公共客户端可留空。
- 拿到的 refresh_token 交给 secret 模块加密后再落库。

客户端 ID 存在 <数据目录>/oauth_clients.json，由「授权应用设置」对话框维护。
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

from . import secret
from .config import app_home

TIMEOUT = 300

PROVIDERS: dict[str, dict] = {
    "google": {
        "label": "Google",
        "auth_url": "https://accounts.google.com/o/oauth2/v2/auth",
        "token_url": "https://oauth2.googleapis.com/token",
        "scope": "https://mail.google.com/ openid email",
        "extra": {"access_type": "offline", "prompt": "consent"},
        "domains": ("gmail.com", "googlemail.com"),
        "need_secret": True,
        "help": (
            "客户端 ID 已内置，只差两样：\n"
            "① 客户端密钥：控制台 →「客户端」→ 点开「桌面客户端」→ 复制「客户端密钥」（GOCSPX- 开头），填上格子里。\n"
            "② 代理：上面填 127.0.0.1:7897（或你自己的端口），测出绿标。\n"
            "然后点「直接授权登录」→ 浏览器选账号、点同意，回来自动继续。\n"
            "浏览器报 403「尚未完成 Google 验证流程」＝这个 Gmail 还没加进「受众 → 测试用户」，加上就好（测试模式 100 个账号够用）。"
        ),
        "console": "https://console.cloud.google.com/apis/credentials",
    },
    "microsoft": {
        "label": "Microsoft",
        "auth_url": "https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
        "token_url": "https://login.microsoftonline.com/common/oauth2/v2.0/token",
        "scope": ("offline_access openid email profile "
                  "https://outlook.office.com/IMAP.AccessAsUser.All "
                  "https://outlook.office.com/SMTP.Send"),
        "extra": {"prompt": "select_account"},
        "domains": ("outlook.com", "live.com", "hotmail.com", "msn.com",
                    "outlook.cn", "passport.com"),
        "need_secret": False,
        "device_url": "https://login.microsoftonline.com/common/oauth2/v2.0/devicecode",
        "help": (
            "什么都不用注册：客户端 ID 已内置、公共客户端不用密钥、也不用配回调地址。\n"
            "点「设备码登录」→ 浏览器里把界面上那串代码填进去 → 登录 → 点「允许」。"
            "个人 live.com / outlook.com / hotmail.com 账户同样适用。"
        ),
        "console": "https://portal.azure.com/#blade/Microsoft_AAD_IAM/ActiveDirectoryMenuBlade/RegisteredApps",
    },
}


class OAuthError(RuntimeError):
    pass


_GUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def check_client_id(provider: str, client_id: str) -> str:
    """检查填的客户端 ID 像不像样：返回空串表示没问题，否则返回给人看的一句话。

    微软的客户端 ID 一定是 GUID；最常见的错是把「客户端密钥」的值（里面带 ~）填进来，
    浏览器就会报 unauthorized_client: The client does not exist。
    """
    cid = (client_id or "").strip()
    if not cid:
        return "还没填客户端 ID"
    if provider != "microsoft":
        return ""
    if _GUID_RE.match(cid):
        return ""
    if "~" in cid:
        return ("这一串是「客户端密钥」的值，不是客户端 ID。客户端 ID 是一串像 "
                "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx 的 GUID，在应用「概述」页最上面"
                "「应用程序(客户端) ID」那一行；密钥这一版直接留空。")
    return ("客户端 ID 应该是一串 8-4-4-4-12 的 GUID（像 xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx），"
            "在应用「概述」页最上面「应用程序(客户端) ID」复制。")


# ------------------------------------------------------------------ 客户端配置
# 内置一份默认客户端，省掉「先去控制台注册应用」这一步。
# 客户端 ID 本身是公开信息（会出现在授权链接里）；客户端密钥才是隐私，Google 那份只能自己填在本机。
DEFAULT_CLIENTS = {
    "google": {
        "client_id": "900015021229-mamr55p8jkceloa67ebbfd3bjp3ja8j1.apps.googleusercontent.com",
        "client_secret": "",
    },
    "microsoft": {
        "client_id": "6c1b339b-55e2-47a2-89ec-81450d59bda9",
        "client_secret": "",
    },
}


def clients_path():
    return app_home() / "oauth_clients.json"


def load_clients() -> dict:
    p = clients_path()
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8")) or {}
    except Exception:
        return {}


def save_clients(data: dict):
    p = clients_path()
    p.write_text(json.dumps(data or {}, indent=2, ensure_ascii=False), encoding="utf-8")
    try:
        p.chmod(0o600)
    except OSError:
        pass


def client_of(provider: str) -> tuple[str, str]:
    cid, secret = custom_client_of(provider)
    builtin = DEFAULT_CLIENTS.get(provider) or {}
    return (cid or (builtin.get("client_id") or "")), (secret or (builtin.get("client_secret") or ""))


def custom_client_of(provider: str) -> tuple[str, str]:
    """用户自己填的那份凭据。跟内置的一样就等于没填（界面上不留明文）。"""
    cfg = (load_clients() or {}).get(provider) or {}
    cid = (cfg.get("client_id") or "").strip()
    secret = (cfg.get("client_secret") or "").strip()
    builtin = DEFAULT_CLIENTS.get(provider) or {}
    if cid and cid == (builtin.get("client_id") or ""):
        cid = ""
    return cid, secret


def using_builtin(provider: str) -> bool:
    return not custom_client_of(provider)[0] and bool((DEFAULT_CLIENTS.get(provider) or {}).get("client_id"))


def provider_for_email(email: str) -> str:
    domain = (email or "").split("@")[-1].strip().lower()
    for name, meta in PROVIDERS.items():
        if domain in meta["domains"]:
            return name
    return ""


def is_oauth_email(email: str) -> bool:
    return bool(provider_for_email(email))


# ------------------------------------------------------------------ PKCE / URL
def make_verifier(length: int = 64) -> str:
    raw = base64.urlsafe_b64encode(secrets.token_bytes(length)).decode().rstrip("=")
    return raw[:96]


def challenge_of(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def build_auth_url(provider: str, client_id: str, redirect_uri: str,
                   state: str, code_challenge: str) -> str:
    meta = PROVIDERS[provider]
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": meta["scope"],
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    params.update(meta.get("extra") or {})
    return meta["auth_url"] + "?" + urllib.parse.urlencode(params, quote_via=urllib.parse.quote)


def parse_callback(query: str) -> dict:
    """把回调 query 串解析成字典（code / state / error / error_description）。"""
    parsed = urllib.parse.parse_qs((query or "").lstrip("?"), keep_blank_values=True)
    return {k: v[0] for k, v in parsed.items()}


def token_payload(provider: str, client_id: str, client_secret: str, code: str,
                  redirect_uri: str, code_verifier: str) -> dict:
    """构造换 token 的表单，便于自检核对参数。"""
    data = {
        "grant_type": "authorization_code",
        "client_id": client_id,
        "code": code,
        "redirect_uri": redirect_uri,
        "code_verifier": code_verifier,
    }
    # 微软这类公共客户端不能带密钥，带了反而报 AADSTS700025，所以一律不发
    if client_secret and PROVIDERS.get(provider, {}).get("need_secret", True):
        data["client_secret"] = client_secret
    return data


def refresh_payload(provider: str, client_id: str, client_secret: str, refresh_token: str) -> dict:
    data = {
        "grant_type": "refresh_token",
        "client_id": client_id,
        "refresh_token": refresh_token,
    }
    if client_secret and PROVIDERS.get(provider, {}).get("need_secret", True):
        data["client_secret"] = client_secret
    if provider == "microsoft":
        data["scope"] = PROVIDERS["microsoft"]["scope"]
    return data


def _post_form(url: str, data: dict) -> dict:
    body = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "application/json",
        "User-Agent": "KikiMail/oauth",
    })
    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            return json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            payload = json.loads(exc.read().decode("utf-8") or "{}")
            detail = payload.get("error_description") or payload.get("error") or ""
        except Exception:
            pass
        raise OAuthError(f"授权服务器返回 {exc.code}：{detail or '未知错误'}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise OAuthError(f"连不上授权服务器：{exc}") from exc


# ------------------------------------------------------------------ 换 token
def exchange_code(provider: str, client_id: str, client_secret: str, code: str,
                  redirect_uri: str, code_verifier: str) -> dict:
    meta = PROVIDERS[provider]
    data = token_payload(provider, client_id, client_secret, code, redirect_uri, code_verifier)
    payload = _post_form(meta["token_url"], data)
    if not payload.get("refresh_token") and not payload.get("access_token"):
        raise OAuthError(payload.get("error_description") or "没有拿到令牌")
    return payload


def refresh_token_of(payload: dict) -> dict:
    """整理成落库用的结构。"""
    out = {
        "refresh_token": payload.get("refresh_token") or "",
        "email": "",
        "obtained": int(time.time()),
    }
    id_token = payload.get("id_token") or ""
    if id_token:
        claims = decode_id_token(id_token)
        out["email"] = claims.get("email") or claims.get("preferred_username") or ""
    if not out["email"]:
        out["email"] = payload.get("email") or ""
    return out


def decode_id_token(token: str) -> dict:
    """只读 payload 段，用来取邮箱地址（不验签，值只用于显示/比对）。"""
    try:
        parts = (token or "").split(".")
        if len(parts) < 2:
            return {}
        seg = parts[1]
        seg += "=" * (-len(seg) % 4)
        raw = base64.urlsafe_b64decode(seg.encode())
        return json.loads(raw.decode("utf-8"))
    except Exception:
        return {}


# ------------------------------------------------------------------ 回调服务
class _CallbackHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path.rstrip("/") not in ("/callback", ""):
            self.send_response(404)
            self.end_headers()
            return
        self.server.result = parse_callback(parsed.query)
        html = (
            "<!doctype html><meta charset='utf-8'>"
            "<title>KikiMail 授权完成</title>"
            "<div style='font:16px/1.7 system-ui;margin:12vh auto;max-width:520px;text-align:center'>"
            "<h2 style='color:#2f6fed'>授权成功</h2>"
            "<p>可以关闭这个页面，回到 KikiMail 继续。</p></div>"
        )
        body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class _V6CallbackServer(HTTPServer):
    """只听 ::1 的回调服务：系统把 localhost 解析成 IPv6 时靠它接 code。"""

    address_family = socket.AF_INET6


class LoginFlow:
    """一次授权流程：start() 拿到浏览器地址，wait() 阻塞等结果。"""

    def __init__(self, provider: str, client_id: str, client_secret: str = "", timeout: int = TIMEOUT):
        if provider not in PROVIDERS:
            raise OAuthError(f"不支持的授权服务商：{provider}")
        if not client_id:
            raise OAuthError("还没有配置 OAuth 客户端 ID")
        self.provider = provider
        self.client_id = client_id
        self.client_secret = client_secret
        self.timeout = timeout
        self.verifier = make_verifier()
        self.state = secrets.token_urlsafe(16)
        self.server: HTTPServer | None = None
        self.server6: HTTPServer | None = None
        self.port = 0
        self.redirect_uri = ""
        self.url = ""
        self._thread: threading.Thread | None = None
        self._thread6: threading.Thread | None = None

    def start(self) -> str:
        self.server = HTTPServer(("127.0.0.1", 0), _CallbackHandler)
        self.server.result = None  # type: ignore[attr-defined]
        self.port = int(self.server.server_address[1])
        try:
            self.server6 = _V6CallbackServer(("::1", self.port), _CallbackHandler)
            self.server6.result = None  # type: ignore[attr-defined]
        except OSError:
            self.server6 = None  # 没开 IPv6 也不影响 IPv4 那条
        self.redirect_uri = f"http://localhost:{self.port}/callback"
        self.url = build_auth_url(self.provider, self.client_id, self.redirect_uri,
                                  self.state, challenge_of(self.verifier))
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()
        if self.server6 is not None:
            self._thread6 = threading.Thread(target=self.server6.serve_forever, daemon=True)
            self._thread6.start()
        return self.url

    def stop(self):
        for name in ("server", "server6"):
            server = getattr(self, name)
            if server is None:
                continue
            try:
                server.shutdown()
            except Exception:
                pass
            try:
                server.server_close()
            except Exception:
                pass
            setattr(self, name, None)

    def wait(self) -> dict:
        """等浏览器回调，返回落库用的 {'refresh_token','email','access_token','expires_at'}。"""
        deadline = time.time() + self.timeout
        try:
            while time.time() < deadline:
                result = getattr(self.server, "result", None)
                if not result and self.server6 is not None:
                    result = getattr(self.server6, "result", None)
                if result:
                    if result.get("error"):
                        raise OAuthError(result.get("error_description") or result["error"])
                    if result.get("state") and result["state"] != self.state:
                        raise OAuthError("回调状态不匹配，请重试")
                    code = result.get("code") or ""
                    if not code:
                        raise OAuthError("回调里没有授权码")
                    payload = exchange_code(self.provider, self.client_id, self.client_secret,
                                            code, self.redirect_uri, self.verifier)
                    info = refresh_token_of(payload)
                    info["access_token"] = payload.get("access_token") or ""
                    info["expires_at"] = int(time.time()) + int(payload.get("expires_in") or 3600)
                    return info
                time.sleep(0.2)
        finally:
            self.stop()
        raise OAuthError("等待授权超时，请重新开始")

    # 供无界面环境（自检）使用
    def feed(self, query: str):
        if self.server is not None:
            self.server.result = parse_callback(query)  # type: ignore[attr-defined]


# ------------------------------------------------------------------ 设备码登录
class DeviceFlow:
    """设备码（device code）登录：不占端口、不配重定向 URI。

    应用只要打开「允许公共客户端流」就能用；用户在浏览器里填一串短码即完成授权。
    """

    def __init__(self, provider: str, client_id: str, timeout: int = 0):
        meta = PROVIDERS.get(provider) or {}
        if not meta.get("device_url"):
            raise OAuthError(f"{provider} 不支持设备码登录")
        if not client_id:
            raise OAuthError("还没有配置 OAuth 客户端 ID")
        self.provider = provider
        self.client_id = client_id
        # 0 = 跟随设备码本身的有效期（微软给 15 分钟），不自己提前放弃
        self.timeout = timeout
        self.device_code = ""
        self.user_code = ""
        self.verify_url = ""
        self.interval = 5
        self.expires_at = 0.0
        self._stopped = False

    def start(self) -> dict:
        meta = PROVIDERS[self.provider]
        payload = _post_form(meta["device_url"], {
            "client_id": self.client_id,
            "scope": meta["scope"],
        })
        self.device_code = payload.get("device_code") or ""
        self.user_code = payload.get("user_code") or ""
        self.verify_url = (payload.get("verification_uri") or
                           payload.get("verification_url") or
                           "https://microsoft.com/devicelogin")
        if not self.device_code or not self.user_code:
            raise OAuthError(payload.get("error_description") or "拿不到设备码")
        self.interval = max(2, int(payload.get("interval") or 5))
        self.expires_at = time.time() + int(payload.get("expires_in") or 900)
        return {
            "user_code": self.user_code,
            "verify_url": self.verify_url,
            "interval": self.interval,
            "expires_in": int(payload.get("expires_in") or 900),
        }

    def wait(self) -> dict:
        meta = PROVIDERS[self.provider]
        expires = self.expires_at or (time.time() + 900)
        deadline = expires if not self.timeout else min(time.time() + self.timeout, expires)
        while time.time() < deadline and not self._stopped:
            time.sleep(self.interval)
            if self._stopped:
                break
            payload = self._poll(meta)
            if payload.get("access_token") or payload.get("refresh_token"):
                info = refresh_token_of(payload)
                info["access_token"] = payload.get("access_token") or ""
                info["expires_at"] = int(time.time()) + int(payload.get("expires_in") or 3600)
                return info
            err = payload.get("error") or ""
            if err in ("", "authorization_pending", "network"):
                continue
            if err == "slow_down":
                self.interval += 5
                continue
            if err in ("authorization_declined", "access_denied"):
                raise OAuthError("授权页那边点了拒绝，或这个账号不被允许登录")
            if err == "expired_token":
                raise OAuthError("设备码过期了，重新点一次「用 Microsoft 登录」")
            raise OAuthError(payload.get("error_description") or err)
        if self._stopped:
            raise OAuthError("已取消")
        raise OAuthError("设备码 15 分钟有效期过了还没完成授权，点一次「用 Microsoft 登录」重新生成即可")

    def stop(self):
        self._stopped = True

    def _poll(self, meta: dict) -> dict:
        body = urllib.parse.urlencode({
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "client_id": self.client_id,
            "device_code": self.device_code,
        }).encode()
        req = urllib.request.Request(meta["token_url"], data=body, method="POST", headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
            "User-Agent": "KikiMail/oauth",
        })
        try:
            with urllib.request.urlopen(req, timeout=45) as resp:
                return json.loads(resp.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as exc:
            # 设备码流程的「还没授权」是 400 + error=authorization_pending，属于正常
            try:
                return json.loads(exc.read().decode("utf-8") or "{}")
            except Exception:
                return {"error": "network", "error_description": f"授权服务器返回 {exc.code}"}
        except (urllib.error.URLError, TimeoutError, OSError):
            return {"error": "network"}


# ------------------------------------------------------------------ 令牌使用
_TOKEN_CACHE: dict[tuple[str, str], tuple[str, int]] = {}
_CACHE_LOCK = threading.Lock()


def store_token(provider: str, info: dict) -> str:
    """把授权结果加密成可落库的字符串。"""
    blob = {
        "refresh_token": info.get("refresh_token") or "",
        "email": info.get("email") or "",
        "obtained": info.get("obtained") or int(time.time()),
    }
    return secret.encrypt(json.dumps(blob, ensure_ascii=False))


def load_token(oauth_secret: str) -> dict:
    raw = secret.decrypt(oauth_secret or "")
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def forget_cache(email: str = ""):
    with _CACHE_LOCK:
        for key in list(_TOKEN_CACHE):
            if not email or key[1] == email:
                _TOKEN_CACHE.pop(key, None)


def access_token(account: dict, force: bool = False) -> str:
    """拿可用的 access_token（过期前自动刷新）。没有走 OAuth 的账户返回空串。"""
    provider = (account.get("oauth") or "").strip()
    if not provider:
        return ""
    if provider not in PROVIDERS:
        raise OAuthError(f"未知的授权服务商：{provider}")
    email = (account.get("email") or "").strip().lower()
    key = (provider, email)
    now = int(time.time())
    if not force:
        with _CACHE_LOCK:
            hit = _TOKEN_CACHE.get(key)
        if hit and hit[1] - 120 > now:
            return hit[0]

    info = load_token(account.get("oauth_secret") or "")
    refresh = (info.get("refresh_token") or "").strip()
    if not refresh:
        raise OAuthError("这个账户还没有完成授权，请重新点「授权登录」")
    client_id, client_secret = client_of(provider)
    if not client_id:
        raise OAuthError("还没有配置 OAuth 客户端 ID，请到授权应用设置里填写")

    payload = _post_form(PROVIDERS[provider]["token_url"],
                         refresh_payload(provider, client_id, client_secret, refresh))
    token = payload.get("access_token") or ""
    if not token:
        detail = payload.get("error_description") or "刷新令牌失败"
        if "invalid_grant" in (payload.get("error") or "") or "invalid_grant" in detail:
            raise OAuthError("授权已过期或被撤销，请到账户设置里重新点「授权登录」")
        raise OAuthError(detail)
    expires = now + int(payload.get("expires_in") or 3600)
    with _CACHE_LOCK:
        _TOKEN_CACHE[key] = (token, expires)
    return token


def xoauth2_string(user: str, token: str) -> str:
    return f"user={user}\x01auth=Bearer {token}\x01\x01"
