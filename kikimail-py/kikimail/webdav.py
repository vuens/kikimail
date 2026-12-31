"""极简 WebDAV 客户端：够同步一个备份文件用（PROPFIND / MKCOL / PUT / GET / DELETE）。

只用标准库，不引第三方依赖。坚果云、Nextcloud、群晖、宝塔这些 WebDAV 都能用。
"""

from __future__ import annotations

import base64
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET


class WebDavError(Exception):
    """WebDAV 操作失败，消息直接给用户看。"""


_PROPFIND_BODY = (
    b'<?xml version="1.0" encoding="utf-8"?>'
    b'<d:propfind xmlns:d="DAV:"><d:prop><d:resourcetype/><d:getcontentlength/>'
    b'<d:getlastmodified/></d:prop></d:propfind>'
)

_QUOTA_BODY = (
    b'<?xml version="1.0" encoding="utf-8"?>'
    b'<d:propfind xmlns:d="DAV:"><d:prop><d:quota-available-bytes/>'
    b'<d:quota-used-bytes/></d:prop></d:propfind>'
)


class WebDavClient:
    def __init__(self, base_url: str, username: str = "", password: str = "", timeout: int = 30):
        base = (base_url or "").strip()
        if not base:
            raise WebDavError("没填服务器地址")
        if not base.lower().startswith(("http://", "https://")):
            base = "https://" + base
        self.base = base.rstrip("/")
        self.username = (username or "").strip()
        self.password = password or ""
        self.timeout = timeout

    # --- 内部
    def _auth(self) -> str:
        if not self.username:
            return ""
        raw = f"{self.username}:{self.password}".encode("utf-8")
        return "Basic " + base64.b64encode(raw).decode("ascii")

    def url(self, path: str = "", trailing: bool = False) -> str:
        path = (path or "").strip().strip("/")
        if not path:
            return self.base + "/"
        quoted = "/".join(urllib.parse.quote(seg) for seg in path.split("/"))
        return f"{self.base}/{quoted}" + ("/" if trailing else "")

    def _request(self, method: str, path: str = "", data: bytes | None = None,
                 headers: dict | None = None, trailing: bool = False):
        url = self.url(path, trailing)
        req = urllib.request.Request(url, data=data, method=method)
        auth = self._auth()
        if auth:
            req.add_header("Authorization", auth)
        req.add_header("User-Agent", "KikiMail-WebDAV/1.0")
        for key, value in (headers or {}).items():
            req.add_header(key, value)
        try:
            return urllib.request.urlopen(req, timeout=self.timeout)
        except urllib.error.HTTPError as exc:
            if exc.code == 401:
                raise WebDavError("账号或密码不对（401），坚果云要用「应用密码」不是登录密码") from exc
            if exc.code == 404:
                raise WebDavError("路径不存在（404）：服务器在，但这个目录/路径没有。\n"
                                  "先确认地址末尾的路径（比如 /dav/、/remote.php/dav/files/用户名/）对不对") from exc
            if exc.code == 403:
                raise WebDavError("没有权限（403）") from exc
            if exc.code == 405:
                raise WebDavError(
                    "这个地址不接受 WebDAV（405 Not Allowed）：服务器只肯让人用浏览器看网页。\n"
                    "常见原因：① 填的是网站/图床首页，WebDAV 其实在 /dav、/webdav、"
                    "/remote.php/dav 这类子路径；② 面板（宝塔 / 1Panel / nginx）没开 WebDAV 模块；"
                    "③ WebDAV 挂在别的端口，地址里要带 :端口") from exc
            raise WebDavError(f"服务器返回 {exc.code}：{exc.reason}") from exc
        except urllib.error.URLError as exc:
            raise WebDavError(f"连不上服务器：{exc.reason}") from exc
        except OSError as exc:
            raise WebDavError(f"网络错误：{exc}") from exc

    # --- 对外
    def test(self) -> str:
        """连得上就返回一句人话，连不上抛 WebDavError。"""
        with self._request("PROPFIND", "", data=_PROPFIND_BODY,
                           headers={"Depth": "0", "Content-Type": "application/xml"}) as resp:
            if resp.status not in (200, 207):
                raise WebDavError(f"服务器返回 {resp.status}")
        return "连接正常"

    def mkcol(self, path: str):
        """新建目录；已存在也当成功（多级会逐级建）。"""
        path = (path or "").strip().strip("/")
        if not path:
            return
        parts = path.split("/")
        for i in range(len(parts)):
            sub = "/".join(parts[:i + 1])
            try:
                with self._request("MKCOL", sub, trailing=True) as resp:
                    if resp.status not in (200, 201, 204, 405):
                        raise WebDavError(f"新建目录失败：{resp.status}")
            except WebDavError as exc:
                # 405 = 已经存在，正常
                if "405" in str(exc):
                    continue
                raise

    def put_bytes(self, path: str, data: bytes, content_type: str = "application/octet-stream"):
        """上传任意文件（附件用它）。"""
        with self._request("PUT", path, data=data,
                           headers={"Content-Type": content_type}) as resp:
            if resp.status not in (200, 201, 204):
                raise WebDavError(f"上传失败：{resp.status}")

    def put(self, path: str, data: bytes):
        self.put_bytes(path, data, "application/gzip")

    def share_url(self, path: str, public_base: str = "") -> str:
        """给外部用的链接。

        填了「公开访问前缀」就用它拼（比如你在 PVE 上做了反代的公开目录），
        否则退回 WebDAV 地址本身——那种链接别人打开也要账号密码，只适合自己用。
        """
        base = (public_base or "").strip().rstrip("/")
        if not base:
            return self.url(path)
        quoted = "/".join(urllib.parse.quote(seg) for seg in (path or "").strip("/").split("/"))
        return f"{base}/{quoted}" if quoted else base

    def quota(self, path: str = "") -> dict:
        """查远端空间配额（大师空间那种"已用 / 剩余"）。

        返回 {used, available, total}；服务器不报配额就抛错，界面上如实说"这台不给"。
        """
        with self._request("PROPFIND", path, data=_QUOTA_BODY,
                           headers={"Depth": "0", "Content-Type": "application/xml"},
                           trailing=True) as resp:
            raw = resp.read()
        try:
            root = ET.fromstring(raw)
        except ET.ParseError as exc:
            raise WebDavError("服务器返回的不是 XML，查不了空间") from exc
        used = avail = None
        for node in root.iter():
            tag = node.tag.split("}")[-1].lower()
            text = (node.text or "").strip()
            if not text:
                continue
            if tag == "quota-used-bytes":
                used = int(text) if text.isdigit() else None
            elif tag == "quota-available-bytes":
                avail = int(text) if text.isdigit() else None
        if used is None and avail is None:
            raise WebDavError("这台 WebDAV 没返回空间配额（多数坚果云/群晖支持，部分自建不支持）")
        used = int(used or 0)
        avail = int(avail or 0)
        return {"used": used, "available": avail, "total": used + avail}

    def get(self, path: str) -> bytes:
        with self._request("GET", path) as resp:
            if resp.status != 200:
                raise WebDavError(f"下载失败：{resp.status}")
            return resp.read()

    def exists(self, path: str) -> bool:
        for trailing in (False, True):
            try:
                with self._request("PROPFIND", path, data=_PROPFIND_BODY,
                                   headers={"Depth": "0", "Content-Type": "application/xml"},
                                   trailing=trailing) as resp:
                    if resp.status in (200, 207):
                        return True
            except WebDavError:
                continue
        return False

    def delete(self, path: str):
        try:
            with self._request("DELETE", path) as resp:
                if resp.status not in (200, 204, 404):
                    raise WebDavError(f"删除失败：{resp.status}")
                return
        except WebDavError as exc:
            # 目录要带尾斜杠（nginx WebDAV 对不带 / 的集合回 409）
            if not any(code in str(exc) for code in ("404", "409", "301")):
                raise
        with self._request("DELETE", path, trailing=True) as resp:
            if resp.status not in (200, 204, 404):
                raise WebDavError(f"删除失败：{resp.status}")

    def list_dir(self, path: str = "") -> list[str]:
        """返回目录下（Depth:1）的文件名列表，目录本身不算。"""
        out: list[str] = []
        with self._request("PROPFIND", path, data=_PROPFIND_BODY,
                           headers={"Depth": "1", "Content-Type": "application/xml"},
                           trailing=True) as resp:
            raw = resp.read()
        try:
            root = ET.fromstring(raw)
        except ET.ParseError:
            return out
        base_path = urllib.parse.urlparse(self.url(path)).path.rstrip("/")
        for node in root.iter("{DAV:}response"):
            href = node.findtext("{DAV:}href") or ""
            target = urllib.parse.urlparse(href).path.rstrip("/")
            if not target or target == base_path:
                continue
            name = urllib.parse.unquote(target.split("/")[-1])
            if name:
                out.append(name)
        return sorted(set(out))
