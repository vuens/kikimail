"""把本机数据打包成一个可上传的备份，以及从备份恢复。

打包的是 JSON + gzip，包成两段：
- accounts：账户配置；密码默认不带（本机 DPAPI 加密的密文换机器解不开），勾了
  「连同密码一起备份」才把**明文**密码放进 secret_plain，恢复时再用本机密钥加密回来
- mail：文件夹 + 邮件（含已下载的正文、标签、已读/星标等状态）
- settings：设置、标签、过滤规则、规则包元信息
"""

from __future__ import annotations

import gzip
import json
import time

from . import secret

BACKUP_VERSION = 2

# 勾选项 → 打包哪些表
PART_TABLES = {
    "accounts": ("accounts", "folders"),
    "mail": ("folders", "messages"),
    "settings": ("settings", "rules"),
}

PART_LABELS = {
    "accounts": "邮箱账号数据（邮箱地址、服务器、显示名、颜色）",
    "mail": "邮件数据（文件夹、邮件、已读/星标/标签）",
    "settings": "设置与规则（收信间隔、主题、过滤规则、黑白名单）",
}


def _dump(conn, table: str) -> list[dict]:
    try:
        rows = conn.execute(f"SELECT * FROM {table}").fetchall()
    except Exception:
        return []
    return [dict(r) for r in rows]


def build_payload(store, parts: list[str], with_secret: bool = False) -> bytes:
    """按勾选项打包，返回 gzip 后的字节。

    with_secret：把账户密码一起带走。本机存的是 DPAPI 密文，换台机器解不开，
    所以这里解出来放透明文，恢复时再用那台机器的密钥重新加密。
    """
    parts = [p for p in parts if p in PART_TABLES] or ["settings"]
    tables: set[str] = set()
    for part in parts:
        tables.update(PART_TABLES[part])
    payload = {
        "version": BACKUP_VERSION,
        "exported_at": int(time.time()),
        "parts": parts,
        "with_secret": bool(with_secret and "accounts" in parts),
        "tables": {},
    }
    conn = store.conn()
    for table in sorted(tables):
        rows = _dump(conn, table)
        if table == "accounts":
            for row in rows:
                token = row.pop("secret", "") or ""
                if payload["with_secret"] and token:
                    plain = secret.decrypt(token)
                    if plain:
                        row["secret_plain"] = plain
        payload["tables"][table] = rows
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return gzip.compress(raw, compresslevel=6)


def parse_payload(data: bytes) -> dict:
    if not data:
        raise ValueError("备份内容是空的")
    try:
        raw = gzip.decompress(data)
    except OSError:
        raw = data          # 兼容没压缩过的老备份
    payload = json.loads(raw.decode("utf-8"))
    if not isinstance(payload, dict) or "tables" not in payload:
        raise ValueError("这不是 KikiMail 的备份文件")
    return payload


def restore(store, payload: dict, parts: list[str]) -> dict:
    """把备份写回本机。返回 {表名: 写入条数}。

    冲突处理：账户按邮箱地址认（已存在就更新配置、不动密码）；文件夹按账户+名字认；
    邮件按账户+Message-ID 认（已存在就跳过，不重复收）。
    """
    tables: dict = payload.get("tables") or {}
    want = set(parts or payload.get("parts") or ["settings"])
    stat: dict[str, int] = {}
    conn = store.conn()

    # --- 账户
    if "accounts" in want:
        stat["accounts"] = 0
        for row in tables.get("accounts") or []:
            email = (row.get("email") or "").strip()
            if not email:
                continue
            data = {
                "email": email,
                "display_name": row.get("display_name") or "",
                "provider": row.get("provider") or "custom",
                "imap_host": row.get("imap_host") or "",
                "imap_port": int(row.get("imap_port") or 993),
                "smtp_host": row.get("smtp_host") or "",
                "smtp_port": int(row.get("smtp_port") or 465),
                "smtp_ssl": int(row.get("smtp_ssl") or 1),
                "starttls": int(row.get("starttls") or 0),
                "username": row.get("username") or email,
                "sync_days": int(row.get("sync_days") or 0),
                "color": row.get("color") or "",
            }
            existing = None
            for acc in store.accounts():
                if (acc["email"] or "").lower() == email.lower():
                    existing = dict(acc)
                    break
            plain = str(row.get("secret_plain") or "")
            if existing is not None:
                # 已存在：只补空字段，绝不覆盖本机密码和服务器设置；
                # 本机没存密码、备份里带密码，才把备份那份加密后用上
                if existing.get("secret"):
                    data["secret"] = existing.get("secret")
                elif plain:
                    data["secret"] = secret.encrypt(plain)
                else:
                    data["secret"] = ""
                data["id"] = existing["id"]
            elif plain:
                data["secret"] = secret.encrypt(plain)
            store.save_account(data)
            stat["accounts"] += 1

    # --- 文件夹（依赖账户）
    if want & {"accounts", "mail"}:
        stat["folders"] = 0
        email_to_id = {str(a["email"]).lower(): int(a["id"]) for a in store.accounts()}
        src_accounts = {int(a["id"]): str(a.get("email") or "").lower()
                        for a in (tables.get("accounts") or []) if a.get("id")}
        for row in tables.get("folders") or []:
            src_acc = int(row.get("account_id") or 0)
            email = src_accounts.get(src_acc, "")
            acc_id = email_to_id.get(email) if email else None
            if not acc_id:
                continue
            name = (row.get("name") or "").strip()
            if not name:
                continue
            store.ensure_folder(acc_id, name, row.get("display") or name, row.get("role") or "custom")
            stat["folders"] += 1

    # --- 邮件（依赖文件夹）
    if "mail" in want:
        stat["messages"] = 0
        folder_map: dict[tuple[int, str], int] = {}
        src_folders = {int(f["id"]): f for f in (tables.get("folders") or []) if f.get("id")}
        src_accounts = {int(a["id"]): str(a.get("email") or "").lower()
                        for a in (tables.get("accounts") or []) if a.get("id")}
        email_to_id = {str(a["email"]).lower(): int(a["id"]) for a in store.accounts()}
        for row in tables.get("messages") or []:
            src_folder = src_folders.get(int(row.get("folder_id") or 0))
            if not src_folder:
                continue
            email = src_accounts.get(int(src_folder.get("account_id") or 0), "")
            acc_id = email_to_id.get(email) if email else None
            if not acc_id:
                continue
            key = (acc_id, src_folder.get("name") or "")
            fid = folder_map.get(key)
            if fid is None:
                found = store.conn().execute(
                    "SELECT id FROM folders WHERE account_id=? AND name=?", (acc_id, key[1])
                ).fetchone()
                if not found:
                    continue
                fid = int(found["id"])
                folder_map[key] = fid
            message_id = row.get("message_id") or ""
            dup = None
            if message_id:
                dup = conn.execute(
                    "SELECT id FROM messages WHERE account_id=? AND message_id=?", (acc_id, message_id)
                ).fetchone()
            if dup:
                continue
            rec = {
                "account_id": acc_id,
                "folder_id": fid,
                # 恢复回来的邮件没有服务器 UID，避免和本地 UID 撞车造成「删不掉」
                "uid": 0,
                "message_id": message_id,
                "subject": row.get("subject") or "（无主题）",
                "from_name": row.get("from_name") or "",
                "from_addr": row.get("from_addr") or "",
                "to_addrs": row.get("to_addrs") or "",
                "cc_addrs": row.get("cc_addrs") or "",
                "date_ts": int(row.get("date_ts") or 0),
                "size": int(row.get("size") or 0),
                "seen": int(row.get("seen") or 0),
                "flagged": int(row.get("flagged") or 0),
                "answered": int(row.get("answered") or 0),
                "labels": row.get("labels") or "",
                "has_attachment": int(row.get("has_attachment") or 0),
                "snippet": row.get("snippet") or "",
            }
            try:
                store.upsert_message(rec)
            except Exception:
                continue
            # 正文单独补，避免 upsert 接口不带这两个字段
            if row.get("body_text") or row.get("body_html"):
                got = conn.execute(
                    "SELECT id FROM messages WHERE account_id=? AND message_id=?", (acc_id, message_id)
                ).fetchone()
                if got:
                    store.save_body(int(got["id"]), row.get("body_text") or "",
                                    row.get("body_html") or "")
            stat["messages"] += 1

    # --- 设置 / 规则
    if "settings" in want:
        stat["settings"] = 0
        for row in tables.get("settings") or []:
            key = row.get("key")
            if not key:
                continue
            # 这些是本机特有的运行状态，恢复过来反而添乱
            if key in ("last_sync", "last_uid", "sync_paused"):
                continue
            store.set_setting(str(key), str(row.get("value") or ""))
            stat["settings"] += 1
        conn.execute("DELETE FROM rules")
        conn.commit()
        stat["rules"] = 0
        for row in tables.get("rules") or []:
            try:
                store.save_rule({k: v for k, v in row.items() if k != "id"})
                stat["rules"] += 1
            except Exception:
                continue
    return stat
