package com.kikimail.app;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.List;
import java.util.Locale;

/** 过滤规则引擎（与 Windows 端同一套语义）。 */
public class Rules {

    public static final String[] FIELD_LABELS = {"发件人", "收件人", "主题", "正文摘要", "带附件"};
    public static final String[] FIELD_KEYS = {"from", "to", "subject", "snippet", "has_attachment"};
    public static final String[] OP_LABELS = {"包含", "不包含", "等于", "开头是", "结尾是"};
    public static final String[] OP_KEYS = {"contains", "not_contains", "equals", "startswith", "endswith"};
    public static final String[] ACTION_LABELS = {"标为已读", "加星标", "加标签", "移动到文件夹", "标记垃圾邮件", "删除"};
    public static final String[] ACTION_KEYS = {"mark_read", "star", "label", "move", "junk", "delete"};

    public static String fieldValue(Db.Mail m, String field) {
        switch (field) {
            case "from":
                return (m.fromName == null ? "" : m.fromName) + " <" + (m.fromAddr == null ? "" : m.fromAddr) + ">";
            case "to":
                return m.to == null ? "" : m.to;
            case "subject":
                return m.subject == null ? "" : m.subject;
            case "snippet":
                return (m.snippet == null ? "" : m.snippet) + "\n" + (m.bodyText == null ? "" : m.bodyText);
            default:
                return "";
        }
    }

    public static boolean matches(Db.Rule rule, Db.Mail mail) {
        if (rule.enabled == 0) return false;
        if (rule.accountId != null && rule.accountId != mail.accountId) return false;
        try {
            JSONArray conds = new JSONArray(rule.conditions);
            if (conds.length() == 0) return false;
            boolean all = rule.matchAll == 1;
            for (int i = 0; i < conds.length(); i++) {
                boolean hit = matchOne(conds.getJSONObject(i), mail);
                if (all && !hit) return false;
                if (!all && hit) return true;
            }
            return all;
        } catch (Exception e) {
            return false;
        }
    }

    private static boolean matchOne(JSONObject cond, Db.Mail mail) {
        String field = cond.optString("field", "subject");
        String op = cond.optString("op", "contains");
        String value = cond.optString("value", "");
        if ("has_attachment".equals(field)) {
            boolean want = "1".equals(value) || "true".equalsIgnoreCase(value);
            return (mail.hasAttachment == 1) == want;
        }
        String text = fieldValue(mail, field).toLowerCase(Locale.US);
        String needle = value.toLowerCase(Locale.US);
        switch (op) {
            case "contains":
                return text.contains(needle);
            case "not_contains":
                return !text.contains(needle);
            case "equals":
                return text.trim().equals(needle.trim());
            case "startswith":
                return text.trim().startsWith(needle);
            case "endswith":
                return text.trim().endsWith(needle);
            default:
                return false;
        }
    }

    public static String describe(Db.Rule rule) {
        StringBuilder sb = new StringBuilder("当 ");
        try {
            JSONArray conds = new JSONArray(rule.conditions);
            for (int i = 0; i < conds.length(); i++) {
                JSONObject c = conds.getJSONObject(i);
                if (i > 0) sb.append(rule.matchAll == 1 ? " 且 " : " 或 ");
                String field = c.optString("field");
                String label = field;
                for (int k = 0; k < FIELD_KEYS.length; k++) if (FIELD_KEYS[k].equals(field)) label = FIELD_LABELS[k];
                if ("has_attachment".equals(field)) {
                    sb.append(label).append("1".equals(c.optString("value")) ? "有" : "无");
                } else {
                    String op = c.optString("op");
                    String opLabel = op;
                    for (int k = 0; k < OP_KEYS.length; k++) if (OP_KEYS[k].equals(op)) opLabel = OP_LABELS[k];
                    sb.append(label).append(' ').append(opLabel).append(" “").append(c.optString("value")).append("”");
                }
            }
            sb.append(" → ");
            JSONArray acts = new JSONArray(rule.actions);
            for (int i = 0; i < acts.length(); i++) {
                JSONObject a = acts.getJSONObject(i);
                if (i > 0) sb.append("、");
                String type = a.optString("type");
                String label = type;
                for (int k = 0; k < ACTION_KEYS.length; k++) if (ACTION_KEYS[k].equals(type)) label = ACTION_LABELS[k];
                sb.append(label);
                String v = a.optString("value", "");
                if (!v.isEmpty()) sb.append("（").append(v).append("）");
            }
        } catch (Exception e) {
            sb.append("（规则内容损坏）");
        }
        return sb.toString();
    }

    /** 命中后执行动作；返回动作说明，供界面提示。 */
    public static String apply(Db db, List<Db.Rule> rules, Db.Mail mail) {
        for (Db.Rule rule : rules) {
            if (!matches(rule, mail)) continue;
            try {
                JSONArray acts = new JSONArray(rule.actions);
                for (int i = 0; i < acts.length(); i++) {
                    JSONObject a = acts.getJSONObject(i);
                    String type = a.optString("type");
                    String value = a.optString("value", "");
                    switch (type) {
                        case "mark_read":
                            db.setInt(mail.id, "seen", 1);
                            mail.seen = 1;
                            break;
                        case "star":
                            db.setInt(mail.id, "flagged", 1);
                            mail.flagged = 1;
                            break;
                        case "label":
                            if (!value.isEmpty() && !mail.labels.contains(value)) {
                                mail.labels = mail.labels.isEmpty() ? value : mail.labels + "," + value;
                                android.content.ContentValues cv = new android.content.ContentValues();
                                cv.put("labels", mail.labels);
                                db.getWritableDatabase().update("messages", cv, "id=?",
                                        new String[]{String.valueOf(mail.id)});
                            }
                            break;
                        case "move": {
                            Db.Folder target = findFolder(db, mail.accountId, value);
                            if (target != null) {
                                db.moveMessage(mail.id, target.id);
                                mail.folderId = target.id;
                            }
                            break;
                        }
                        case "junk": {
                            Db.Folder target = db.folderByRole(mail.accountId, "junk");
                            if (target != null) {
                                db.moveMessage(mail.id, target.id);
                                mail.folderId = target.id;
                            }
                            break;
                        }
                        case "delete": {
                            Db.Folder target = db.folderByRole(mail.accountId, "trash");
                            if (target != null) {
                                db.moveMessage(mail.id, target.id);
                                mail.folderId = target.id;
                            } else {
                                db.deleteMessage(mail.id);
                            }
                            break;
                        }
                        default:
                            break;
                    }
                }
            } catch (Exception ignored) {
            }
            return rule.name;
        }
        return "";
    }

    private static Db.Folder findFolder(Db db, long accountId, String name) {
        if (name == null || name.isEmpty()) return null;
        for (Db.Folder f : db.folders(accountId)) {
            if (name.equalsIgnoreCase(f.display) || name.equalsIgnoreCase(f.name)) return f;
        }
        return null;
    }
}
