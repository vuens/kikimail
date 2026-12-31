package com.kikimail.app;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;
import java.util.regex.Pattern;

/**
 * 规则包的协议层（纯 Java，不碰 Android，方便桌面 CoreTest）。
 * 规则内容放在仓库 rules/*.json，客户端拉下来装进 rules 表。
 */
public class RulePackCore {

    public static final String CDN = "https://cdn.jsdelivr.net/gh/vuens/kikimail@main/rules/";
    public static final String GH_RAW = "https://raw.githubusercontent.com/vuens/kikimail/main/rules/";
    public static final String GITEE_API = "https://gitee.com/api/v5/repos/vuens/kikimail/contents/rules/";

    /** {名字, 类型(raw/gitee), 索引地址}；按顺序试，jsdelivr 在国内最快。 */
    public static final String[][] SOURCES = {
            {"jsdelivr", "raw", CDN + "packs.json"},
            {"github", "raw", GH_RAW + "packs.json"},
            {"gitee", "gitee", GITEE_API + "packs.json"},
    };

    /** gitee contents 接口：索引和包文件都在同一个目录下。 */
    public static String giteeFileUrl(String index, String file) {
        int i = index.lastIndexOf('/');
        return (i < 0 ? index : index.substring(0, i + 1)) + file + "?ref=main";
    }
    public static final String AUTO_KEY = "rulepacks_auto";
    public static final String LAST_KEY = "rulepacks_last";
    public static final String META_KEY = "rulepacks_meta";
    public static final String INDEX_KEY = "rulepacks_index";
    public static final int AUTO_INTERVAL_DAYS = 3;
    public static final String SOURCE_PREFIX = "pack:";

    /** 与 Rules 同一套键；放这里是为了 CoreTest 能离线跑。 */
    public static final String[] FIELD_KEYS = {"from", "to", "subject", "snippet", "has_attachment"};
    public static final String[] OP_KEYS = {"contains", "not_contains", "equals", "startswith", "endswith", "regex"};
    public static final String[] ACTION_KEYS = {"mark_read", "star", "label", "move", "junk", "delete"};

    /** 文本条件判定（两端同一语义），供 Rules 复用。 */
    public static boolean textMatch(String op, String text, String value) {
        String t = text == null ? "" : text.toLowerCase(java.util.Locale.US);
        String v = value == null ? "" : value.toLowerCase(java.util.Locale.US);
        switch (op == null ? "" : op) {
            case "contains":
                return t.contains(v);
            case "not_contains":
                return !t.contains(v);
            case "equals":
                return t.trim().equals(v.trim());
            case "startswith":
                return t.trim().startsWith(v);
            case "endswith":
                return t.trim().endsWith(v);
            case "regex":
                try {
                    return Pattern.compile(value == null ? "" : value,
                            Pattern.CASE_INSENSITIVE).matcher(text == null ? "" : text).find();
                } catch (Exception e) {
                    return false;
                }
            default:
                return false;
        }
    }

    public static String sourceOf(String packId) {
        return SOURCE_PREFIX + packId;
    }

    /** 索引里的 file 是相对名字，拼到索引所在目录。 */
    public static String packUrl(String indexUrl, String file) {
        int i = indexUrl.lastIndexOf('/');
        return i < 0 ? file : indexUrl.substring(0, i + 1) + file;
    }

    public static JSONObject parseIndex(String text) throws JSONException {
        JSONObject root = new JSONObject(text);
        JSONArray arr = root.optJSONArray("packs");
        if (arr == null || arr.length() == 0) throw new JSONException("索引里没有规则包");
        JSONArray out = new JSONArray();
        for (int i = 0; i < arr.length(); i++) {
            JSONObject item = arr.optJSONObject(i);
            if (item == null) continue;
            String id = item.optString("id", "").trim();
            String file = item.optString("file", "").trim();
            if (id.isEmpty() || file.isEmpty()) continue;
            JSONObject one = new JSONObject();
            try {
                one.put("id", id);
                one.put("name", item.optString("name", id));
                one.put("version", item.optString("version", ""));
                one.put("file", file);
                one.put("desc", item.optString("desc", ""));
            } catch (JSONException e) {
                continue;
            }
            out.put(one);
        }
        if (out.length() == 0) throw new JSONException("索引里没有规则包");
        JSONObject result = new JSONObject();
        result.put("updated", root.optString("updated", ""));
        result.put("packs", out);
        return result;
    }

    public static List<JSONObject> packs(JSONObject index) {
        List<JSONObject> list = new ArrayList<>();
        JSONArray arr = index.optJSONArray("packs");
        if (arr == null) return list;
        for (int i = 0; i < arr.length(); i++) {
            JSONObject one = arr.optJSONObject(i);
            if (one != null) list.add(one);
        }
        return list;
    }

    /** 返回错误说明，空串表示合法。 */
    public static String validateRule(JSONObject rule) {
        String name = rule.optString("name", "").trim();
        if (name.isEmpty()) return "规则缺名字";
        JSONArray conds = rule.optJSONArray("conditions");
        if (conds == null || conds.length() == 0) return "「" + name + "」没有条件";
        for (int i = 0; i < conds.length(); i++) {
            JSONObject c = conds.optJSONObject(i);
            if (c == null) return "「" + name + "」条件格式不对";
            String field = c.optString("field", "");
            String op = c.optString("op", "");
            if (!contains(FIELD_KEYS, field)) return "「" + name + "」字段 " + field + " 不支持";
            if (!contains(OP_KEYS, op)) return "「" + name + "」操作 " + op + " 不支持";
            if (!"has_attachment".equals(field) && c.optString("value", "").isEmpty())
                return "「" + name + "」条件缺值";
            if ("regex".equals(op)) {
                try {
                    Pattern.compile(c.optString("value", ""));
                } catch (Exception e) {
                    return "「" + name + "」正则写错了";
                }
            }
        }
        JSONArray acts = rule.optJSONArray("actions");
        if (acts == null || acts.length() == 0) return "「" + name + "」没有动作";
        for (int i = 0; i < acts.length(); i++) {
            JSONObject a = acts.optJSONObject(i);
            if (a == null) return "「" + name + "」动作格式不对";
            String type = a.optString("type", "");
            if (!contains(ACTION_KEYS, type)) return "「" + name + "」动作 " + type + " 不支持";
            if (("label".equals(type) || "move".equals(type)) && a.optString("value", "").trim().isEmpty())
                return "「" + name + "」动作缺值";
        }
        return "";
    }

    /** 整理成标准包；非法直接抛异常（调用方转成提示）。 */
    public static JSONObject parsePack(String text, String fallbackId) throws JSONException {
        JSONObject root = new JSONObject(text);
        String id = root.optString("id", "").trim();
        if (id.isEmpty()) id = fallbackId == null ? "" : fallbackId.trim();
        if (id.isEmpty()) throw new JSONException("规则包缺 id");
        JSONArray raw = root.optJSONArray("rules");
        if (raw == null) throw new JSONException("规则包里没有规则");
        JSONArray rules = new JSONArray();
        for (int i = 0; i < raw.length(); i++) {
            JSONObject r = raw.optJSONObject(i);
            if (r == null) continue;
            JSONObject rule = new JSONObject();
            rule.put("name", r.optString("name", "").trim());
            rule.put("match_all", r.optInt("match_all", 1) == 0 ? 0 : 1);
            JSONArray conds = new JSONArray();
            JSONArray rc = r.optJSONArray("conditions");
            if (rc != null) {
                for (int k = 0; k < rc.length(); k++) {
                    JSONObject c = rc.optJSONObject(k);
                    if (c == null) continue;
                    JSONObject one = new JSONObject();
                    one.put("field", c.optString("field", ""));
                    one.put("op", c.optString("op", ""));
                    one.put("value", c.optString("value", ""));
                    conds.put(one);
                }
            }
            rule.put("conditions", conds);
            JSONArray acts = new JSONArray();
            JSONArray ra = r.optJSONArray("actions");
            if (ra != null) {
                for (int k = 0; k < ra.length(); k++) {
                    JSONObject a = ra.optJSONObject(k);
                    if (a == null) continue;
                    JSONObject one = new JSONObject();
                    one.put("type", a.optString("type", ""));
                    one.put("value", a.optString("value", ""));
                    acts.put(one);
                }
            }
            rule.put("actions", acts);
            String err = validateRule(rule);
            if (!err.isEmpty()) throw new JSONException(err);
            rules.put(rule);
        }
        if (rules.length() == 0) throw new JSONException("规则包里没有规则");
        JSONObject pack = new JSONObject();
        pack.put("id", id);
        pack.put("name", root.optString("name", id));
        pack.put("version", root.optString("version", ""));
        pack.put("updated", root.optString("updated", ""));
        pack.put("note", root.optString("note", ""));
        pack.put("rules", rules);
        return pack;
    }

    /** 比较 2026.12.27 这类版本号：a>b 返回正数。 */
    public static int compareVersion(String a, String b) {
        String[] x = (a == null ? "" : a).split("[^0-9]");
        String[] y = (b == null ? "" : b).split("[^0-9]");
        int n = Math.max(x.length, y.length);
        for (int i = 0; i < n; i++) {
            int xi = i < x.length && !x[i].isEmpty() ? Integer.parseInt(x[i]) : 0;
            int yi = i < y.length && !y[i].isEmpty() ? Integer.parseInt(y[i]) : 0;
            if (xi != yi) return xi - yi;
        }
        return 0;
    }

    private static boolean contains(String[] arr, String v) {
        for (String s : arr) if (s.equals(v)) return true;
        return false;
    }
}
