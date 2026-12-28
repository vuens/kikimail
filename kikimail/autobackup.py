"""WebDAV 备份的上传/清理，以及「到点自动备份」的判定。

界面上的「上传备份」按钮和自动备份走的是同一段代码，行为不会两套。
"""

from __future__ import annotations

import re
import time

from . import backup
from .webdav import WebDavClient, WebDavError

LATEST_NAME = "kikimail-latest.json.gz"
STAMP_NAME = re.compile(r"^kikimail-(\d{8}-\d{6})\.json\.gz$")
DEFAULT_KEEP = 7


def parts_of(store) -> list[str]:
    got = [key for key in backup.PART_TABLES
           if store.get_setting(f"webdav_part_{key}", "1" if key != "mail" else "0") == "1"]
    return got or ["settings"]


def with_secret_of(store) -> bool:
    return store.get_setting("webdav_part_accounts_secret", "0") == "1"


def keep_of(store) -> int:
    try:
        n = int(store.get_setting("autobackup_keep", str(DEFAULT_KEEP)) or DEFAULT_KEEP)
    except ValueError:
        n = DEFAULT_KEEP
    return max(1, min(50, n))


def hours_of(store) -> int:
    try:
        n = int(store.get_setting("autobackup_hours", "24") or 24)
    except ValueError:
        n = 24
    return max(1, min(168, n))


def folder_of(store) -> str:
    return (store.get_setting("webdav_folder", "KikiMail") or "").strip().strip("/")


def client_of(store) -> WebDavClient:
    skip = store.get_setting("webdav_no_password", "0") == "1"
    return WebDavClient(
        store.get_setting("webdav_url", "").strip(),
        "" if skip else store.get_setting("webdav_user", "").strip(),
        "" if skip else store.get_setting("webdav_pass", ""),
    )


def prune(client: WebDavClient, folder: str, keep: int) -> int:
    """只留最近 keep 份带时间戳的备份，更早的删掉（kikimail-latest 不动）。"""
    try:
        names = client.list_dir(folder)
    except WebDavError:
        return 0
    stamps = []
    for name in names:
        hit = STAMP_NAME.match(name.rsplit("/", 1)[-1].strip())
        if hit:
            stamps.append((hit.group(1), name.rsplit("/", 1)[-1]))
    stamps.sort(reverse=True)
    removed = 0
    for _stamp, name in stamps[keep:]:
        try:
            client.delete(f"{folder}/{name}" if folder else name)
            removed += 1
        except WebDavError:
            continue
    return removed


def upload(store, parts: list[str] | None = None, with_secret: bool | None = None,
           keep: int | None = None) -> dict:
    """打包并上传一份备份 + 更新 latest，然后按保留份数清理旧备份。"""
    if not store.get_setting("webdav_url", "").strip():
        raise WebDavError("还没填 WebDAV 服务器地址")
    parts = parts_of(store) if parts is None else parts
    if not parts:
        raise WebDavError("至少勾一项要同步的数据")
    if with_secret is None:
        with_secret = with_secret_of(store)
    keep = keep_of(store) if keep is None else keep
    folder = folder_of(store)
    data = backup.build_payload(store, parts, with_secret=bool(with_secret and "accounts" in parts))
    client = client_of(store)
    client.test()
    if folder:
        client.mkcol(folder)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = f"{folder}/kikimail-{stamp}.json.gz" if folder else f"kikimail-{stamp}.json.gz"
    latest = f"{folder}/{LATEST_NAME}" if folder else LATEST_NAME
    client.put(target, data)
    client.put(latest, data)
    store.set_setting("webdav_last_upload", str(int(time.time())))
    removed = prune(client, folder, keep)
    return {"target": target, "latest": latest, "size": len(data), "pruned": removed}


def due(store, now: float | None = None) -> bool:
    if store.get_setting("autobackup_on", "0") != "1":
        return False
    if not store.get_setting("webdav_url", "").strip():
        return False
    now = time.time() if now is None else now
    try:
        last = int(store.get_setting("webdav_last_upload", "0") or 0)
    except ValueError:
        last = 0
    return now - last >= hours_of(store) * 3600


def run_if_due(store) -> dict:
    """自动备份的入口：没开、没配置或没到点就什么都不做。"""
    if not due(store):
        return {"skipped": True}
    out = upload(store)
    out["skipped"] = False
    store.set_setting("autobackup_last_try", str(int(time.time())))
    return out
