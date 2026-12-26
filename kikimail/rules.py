"""邮件过滤规则引擎。

规则 = 一组条件 + 一组动作。同步到新邮件时按优先级顺序执行，
命中后执行动作；勾了「停止后续规则」就不再往下匹配。
"""

from __future__ import annotations

import re

FIELDS = {
    "from": "发件人",
    "to": "收件人",
    "subject": "主题",
    "snippet": "正文摘要",
    "account": "收件账号",
    "has_attachment": "带附件",
    "size": "大小(KB)",
}

OPS = {
    "contains": "包含",
    "not_contains": "不包含",
    "equals": "等于",
    "startswith": "开头是",
    "endswith": "结尾是",
    "regex": "正则匹配",
    "gt": "大于",
    "lt": "小于",
}

ACTIONS = {
    "mark_read": "标为已读",
    "mark_unread": "标为未读",
    "star": "加星标",
    "unstar": "取消星标",
    "label": "加标签",
    "move": "移动到文件夹",
    "junk": "标记为垃圾邮件",
    "delete": "删除",
    "notify": "弹出提醒",
}

ACTION_NEEDS_VALUE = {"label", "move"}


def _field_value(msg: dict, field: str):
    if field == "from":
        return f"{msg.get('from_name','')} <{msg.get('from_addr','')}>"
    if field == "to":
        return msg.get("to_addrs", "") or ""
    if field == "subject":
        return msg.get("subject", "") or ""
    if field == "snippet":
        return (msg.get("snippet", "") or "") + "\n" + (msg.get("body_text", "") or "")
    if field == "account":
        return msg.get("account_email", "") or ""
    if field == "has_attachment":
        return bool(msg.get("has_attachment"))
    if field == "size":
        return float(msg.get("size") or 0) / 1024.0
    return ""


def match_condition(msg: dict, cond: dict) -> bool:
    field = cond.get("field") or "subject"
    op = cond.get("op") or "contains"
    raw = cond.get("value")
    actual = _field_value(msg, field)

    if field == "has_attachment":
        want = str(raw).strip().lower() in ("1", "true", "yes", "是", "有")
        return bool(actual) == want

    if field == "size":
        try:
            target = float(raw)
        except (TypeError, ValueError):
            return False
        return actual > target if op == "gt" else actual < target

    text = str(actual).lower()
    needle = str(raw).lower()
    if op == "contains":
        return needle in text
    if op == "not_contains":
        return needle not in text
    if op == "equals":
        return text.strip() == needle.strip()
    if op == "startswith":
        return text.lstrip().startswith(needle)
    if op == "endswith":
        return text.rstrip().endswith(needle)
    if op == "regex":
        try:
            return re.search(str(raw), str(actual), re.IGNORECASE) is not None
        except re.error:
            return False
    return False


def match_rule(rule: dict, msg: dict) -> bool:
    if not rule.get("enabled", 1):
        return False
    acc = rule.get("account_id")
    if acc and int(acc) != int(msg.get("account_id") or 0):
        return False
    conds = rule.get("conditions") or []
    if not conds:
        return False
    results = [match_condition(msg, c) for c in conds]
    return all(results) if rule.get("match_all", 1) else any(results)


def describe_rule(rule: dict) -> str:
    conds = rule.get("conditions") or []
    joiner = " 且 " if rule.get("match_all", 1) else " 或 "
    parts = []
    for c in conds:
        field = FIELDS.get(c.get("field"), c.get("field"))
        op = OPS.get(c.get("op"), c.get("op"))
        if c.get("field") == "has_attachment":
            parts.append(f"{field}{'有' if str(c.get('value')).lower() in ('1','true','yes','是','有') else '无'}")
        else:
            parts.append(f"{field} {op} “{c.get('value')}”")
    cond_text = joiner.join(parts) if parts else "（未设置条件）"
    acts = []
    for a in rule.get("actions") or []:
        name = ACTIONS.get(a.get("type"), a.get("type"))
        if a.get("value"):
            name += f"（{a['value']}）"
        acts.append(name)
    return f"当 {cond_text} → {'、'.join(acts) if acts else '（未设置动作）'}"


def run_rules(store, rules: list[dict], msg: dict, apply_move=None) -> list[str]:
    """对一封邮件执行规则。返回命中说明列表，调用方负责刷新界面。

    apply_move(folder_id) 用于让调用方决定是否真的搬到服务器文件夹。
    """
    applied: list[str] = []
    if not rules:
        return applied
    target_folder = None
    for rule in rules:
        if not match_rule(rule, msg):
            continue
        applied.append(rule.get("name") or "未命名规则")
        stop = False
        for action in rule.get("actions") or []:
            kind = action.get("type")
            value = action.get("value")
            if kind == "mark_read":
                store.set_flags(msg["id"], seen=1)
                msg["seen"] = 1
            elif kind == "mark_unread":
                store.set_flags(msg["id"], seen=0)
                msg["seen"] = 0
            elif kind == "star":
                store.set_flags(msg["id"], flagged=1)
                msg["flagged"] = 1
            elif kind == "unstar":
                store.set_flags(msg["id"], flagged=0)
                msg["flagged"] = 0
            elif kind == "label" and value:
                labels = [x for x in (msg.get("labels") or "").split(",") if x]
                if value not in labels:
                    labels.append(value)
                store.set_flags(msg["id"], labels=",".join(labels))
                msg["labels"] = ",".join(labels)
            elif kind == "move" and apply_move:
                fid = apply_move(value)
                if fid:
                    target_folder = fid
                    applied.append(f"移动到 {value}")
            elif kind == "junk":
                target_folder = "__junk__"
            elif kind == "delete":
                target_folder = "__trash__"
            elif kind == "notify":
                applied.append("提醒")
            if kind == "skip":
                stop = True
        if target_folder:
            break
        if stop:
            break
    if target_folder:
        msg["_target_folder"] = target_folder
    return applied
