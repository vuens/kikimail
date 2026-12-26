"""后台任务：同步、取正文、发信、服务器端打标记。

界面线程只连信号，不直接碰网络。
"""

from __future__ import annotations

import time
import traceback

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtSignal

from . import otp, secret
from .mailparse import html_to_text, parse_header_block, parse_mail, snippet_of
from .netmail import ImapSession, MailError, SmtpSession, build_message, test_account
from .rules import run_rules

ROLE_SYNC = {"inbox", "sent", "drafts", "junk", "trash", "archive"}


class TaskSignals(QObject):
    progress = pyqtSignal(str)
    done = pyqtSignal(dict)
    failed = pyqtSignal(str)


class Task(QRunnable):
    def __init__(self, fn, *args, **kwargs):
        super().__init__()
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        self.signals = TaskSignals()
        self.setAutoDelete(True)

    def run(self):
        try:
            result = self.fn(*self.args, progress=self.signals.progress.emit, **self.kwargs)
        except MailError as exc:
            self.signals.failed.emit(str(exc))
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            self.signals.failed.emit(f"{type(exc).__name__}: {exc}")
        else:
            self.signals.done.emit(result or {})


def submit(fn, *args, **kwargs) -> Task:
    task = Task(fn, *args, **kwargs)
    QThreadPool.globalInstance().start(task)
    return task


# ------------------------------------------------------------------ 同步
def sync_account(store, account_id: int, days: int | None = None, progress=None) -> dict:
    def say(text):
        if progress:
            progress(text)

    acc = dict(store.account(account_id))
    if not acc:
        raise MailError("账户不存在")
    acc["password"] = secret.decrypt(acc.get("secret") or "")
    span = int(days or acc.get("sync_days") or 30)

    say(f"正在连接 {acc['email']} …")
    sess = ImapSession(acc).open()
    result = {"account_id": account_id, "new": 0, "moved": 0, "folders": 0, "email": acc["email"],
              "codes": []}
    otp_budget = 3  # 一次同步最多为几封新邮件去抓正文找验证码
    try:
        folders = sess.list_folders()
        known: dict[str, dict] = {}
        for f in folders:
            fid = store.ensure_folder(account_id, f["name"], f["display"], f["role"])
            known[f["name"]] = {"id": fid, "name": f["name"], "display": f["display"], "role": f["role"]}

        rules = store.rules()
        moved_ids: list[tuple[int, int]] = []
        for name, info in known.items():
            if info["role"] not in ROLE_SYNC:
                continue
            result["folders"] += 1
            say(f"正在收取「{info['display']}」…")
            try:
                sess.select(name, readonly=True)
                uids = sess.search_since(span)
            except MailError:
                continue
            have = store.existing_uids(info["id"])
            fresh = [u for u in uids if u not in have]
            if not fresh:
                continue
            headers = sess.fetch_headers(fresh, progress=lambda a, b: say(f"「{info['display']}」{a}/{b}"))
            for h in headers:
                meta = parse_header_block(h["raw_header"])
                seen = 1 if "\\Seen" in h["flags"] else 0
                flagged = 1 if "\\Flagged" in h["flags"] else 0
                rec = {
                    "account_id": account_id,
                    "folder_id": info["id"],
                    "uid": h["uid"],
                    "message_id": meta["message_id"],
                    "subject": meta["subject"] or "（无主题）",
                    "from_name": meta["from_name"],
                    "from_addr": meta["from_addr"],
                    "to_addrs": meta["to_addrs"],
                    "cc_addrs": meta["cc_addrs"],
                    "date_ts": meta["date_ts"] or h["internal_date"] or int(time.time()),
                    "size": h["size"],
                    "seen": seen,
                    "flagged": flagged,
                    "has_attachment": h["has_attachment"],
                    "snippet": "",
                }
                mid, is_new = store.upsert_message(rec)
                if is_new:
                    result["new"] += 1
                    if info["role"] == "inbox":
                        code = otp.extract_code(meta["subject"])
                        if not code and otp_budget > 0 and int(h["size"] or 0) < 3 << 20:
                            otp_budget -= 1
                            try:
                                parsed = parse_mail(sess.fetch_raw(int(h["uid"])))
                                code = otp.extract_code(
                                    parsed["body_text"] or html_to_text(parsed["body_html"] or "")
                                )
                            except Exception:  # 抓正文失败不影响收信
                                code = ""
                        if code:
                            result["codes"].append({
                                "id": mid,
                                "code": code,
                                "subject": rec["subject"],
                                "from_addr": rec["from_addr"],
                                "from_name": rec["from_name"],
                                "account_email": acc["email"],
                            })
                if not (is_new and info["role"] == "inbox" and rules):
                    continue
                msg = dict(rec)
                msg["id"] = mid
                msg["account_email"] = acc["email"]

                def apply_move(value, _known=known):
                    for item in _known.values():
                        if value in (item["display"], item["name"]):
                            return item["id"]
                    return None

                applied = run_rules(store, rules, msg, apply_move=apply_move)
                target = msg.get("_target_folder")
                if target:
                    if target == "__junk__":
                        hit = next((v["id"] for v in known.values() if v["role"] == "junk"), None)
                    elif target == "__trash__":
                        hit = next((v["id"] for v in known.values() if v["role"] == "trash"), None)
                    else:
                        hit = target
                    if hit:
                        store.move_message(mid, hit)
                        moved_ids.append((mid, hit))
                        result["moved"] += 1

        store.refresh_counts()
        store.set_setting("last_sync", time.strftime("%Y-%m-%d %H:%M:%S"))
        say(f"{acc['email']} 收取完成，新增 {result['new']} 封")
        return result
    finally:
        sess.close()


# ------------------------------------------------------------------ 正文
def fetch_body(store, msg_id: int, force: bool = False, progress=None) -> dict:
    row = store.message(msg_id)
    if row is None:
        raise MailError("邮件已不存在")
    if not force and (row["body_html"] or row["body_text"]):
        return {"id": msg_id, "cached": True}
    if progress:
        progress("正在下载邮件内容…")
    acc = dict(store.account(row["account_id"]) or {})
    if not acc:
        raise MailError("账户已删除")
    acc["password"] = secret.decrypt(acc.get("secret") or "")
    folder = store.folder(row["folder_id"])
    with ImapSession(acc) as sess:
        sess.select(folder["name"], readonly=True)
        raw = sess.fetch_raw(int(row["uid"]))
    parsed = parse_mail(raw, keep_attachments=False)
    names = "|".join(a["filename"] for a in parsed.get("attachments") or [])
    store.save_body(msg_id, parsed["body_text"], parsed["body_html"], parsed["snippet"],
                    attach_names=names)
    return {
        "id": msg_id,
        "cached": False,
        "has_attachment": parsed["has_attachment"],
        "attachments": parsed["attachments"],
        "snippet": parsed["snippet"],
    }


def download_attachment(store, msg_id: int, index: int, target_path: str, progress=None) -> dict:
    row = store.message(msg_id)
    if row is None:
        raise MailError("邮件已不存在")
    acc = dict(store.account(row["account_id"]) or {})
    acc["password"] = secret.decrypt(acc.get("secret") or "")
    folder = store.folder(row["folder_id"])
    if progress:
        progress("正在下载附件…")
    with ImapSession(acc) as sess:
        sess.select(folder["name"], readonly=True)
        raw = sess.fetch_raw(int(row["uid"]))
    parsed = parse_mail(raw, keep_attachments=True)
    files = parsed.get("attachments") or []
    if index >= len(files):
        raise MailError("附件已不在邮件里")
    data = files[index].get("_payload") or b""
    with open(target_path, "wb") as fh:
        fh.write(data)
    return {"path": target_path, "size": len(data), "filename": files[index]["filename"]}


# ------------------------------------------------------------------ 发信
def send_mail(store, account_id: int, draft: dict, progress=None) -> dict:
    acc = dict(store.account(account_id) or {})
    if not acc:
        raise MailError("账户不存在")
    acc["password"] = secret.decrypt(acc.get("secret") or "")
    sender = acc.get("email") or ""
    name = acc.get("display_name") or ""
    to_list = [a for a in (draft.get("to") or []) if a]
    cc_list = [a for a in (draft.get("cc") or []) if a]
    if not to_list:
        raise MailError("收件人为空")
    msg = build_message(
        sender, name, to_list, cc_list,
        draft.get("subject") or "（无主题）",
        draft.get("body_text") or "",
        draft.get("body_html") or None,
        draft.get("attachments") or None,
        reply_to=draft.get("in_reply_to") or "",
        references=draft.get("references") or "",
    )
    if progress:
        progress("正在通过 SMTP 发送…")
    SmtpSession(acc).send(msg)
    raw = msg.as_bytes()

    # 存一份到已发送（本地 + 服务器）
    sent_folder = store.folder_by_role(account_id, "sent")
    if sent_folder is not None:
        try:
            with ImapSession(acc) as sess:
                if progress:
                    progress("正在保存到「已发送」…")
                sess.append(sent_folder["name"], raw)
        except MailError:
            pass
        rec = {
            "account_id": account_id,
            "folder_id": sent_folder["id"],
            "uid": 0,
            "message_id": msg.get("Message-ID", ""),
            "subject": draft.get("subject") or "（无主题）",
            "from_name": name,
            "from_addr": sender,
            "to_addrs": ", ".join(to_list),
            "cc_addrs": ", ".join(cc_list),
            "date_ts": int(time.time()),
            "size": len(raw),
            "seen": 1,
            "flagged": 0,
            "has_attachment": 1 if draft.get("attachments") else 0,
            "snippet": snippet_of(draft.get("body_text") or ""),
            "body_text": draft.get("body_text") or "",
            "body_html": draft.get("body_html") or "",
        }
        store.upsert_message(rec)
    store.refresh_counts()
    return {"to": ", ".join(to_list), "subject": draft.get("subject")}


# ------------------------------------------------------------------ 服务器端操作
def server_action(store, msg_id: int, action: str, value: str | None = None, progress=None) -> dict:
    row = store.message(msg_id)
    if row is None or int(row["uid"] or 0) <= 0:
        return {"skipped": True}
    acc = dict(store.account(row["account_id"]) or {})
    if not acc:
        return {"skipped": True}
    acc["password"] = secret.decrypt(acc.get("secret") or "")
    folder = store.folder(row["folder_id"])
    with ImapSession(acc) as sess:
        sess.select(folder["name"], readonly=False)
        uid = int(row["uid"])
        if action == "seen":
            sess.mark_seen(uid, True)
        elif action == "unseen":
            sess.mark_seen(uid, False)
        elif action == "flag":
            sess.mark_flagged(uid, True)
        elif action == "unflag":
            sess.mark_flagged(uid, False)
        elif action == "move" and value:
            sess.copy_to(uid, value)
            sess.delete(uid)
        elif action == "delete":
            sess.delete(uid)
    return {"action": action}


def verify_account(store, account_id: int, progress=None) -> dict:
    acc = dict(store.account(account_id) or {})
    if not acc:
        raise MailError("账户不存在")
    acc["password"] = secret.decrypt(acc.get("secret") or "")
    text = test_account(acc)
    return {"text": text}


def verify_account_dict(acc: dict, progress=None) -> dict:
    """新增账户时验证尚未入库的配置。"""
    work = dict(acc)
    work["password"] = work.get("password") or secret.decrypt(work.get("secret") or "")
    text = test_account(work)
    return {"text": text}


def oauth_wait(flow, progress=None) -> dict:
    """在后台线程里等浏览器回跳，拿到授权码后换 token。"""
    if progress:
        progress("等待浏览器授权…")
    return flow.wait()


def rulepack_sync(store, progress=None) -> dict:
    """后台拉规则包并装进本地规则表。"""
    from . import rulepack

    if progress:
        progress("正在更新规则包…")
    return rulepack.sync(store)
