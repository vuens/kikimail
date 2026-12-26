package com.kikimail.app;

import android.content.Context;
import android.content.SharedPreferences;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/** 规则包：从仓库拉 rules/*.json，装进本地 rules 表（source=pack:<id>）。 */
public class RulePacks {

    private static final String PREFS = "rulepacks";

    private static SharedPreferences prefs(Context ctx) {
        return ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    // ------------------------------------------------------------ 网络
    public static String get(String url) throws Exception {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        c.setConnectTimeout(8000);
        c.setReadTimeout(15000);
        c.setRequestProperty("User-Agent", "KikiMail");
        try {
            int code = c.getResponseCode();
            if (code != 200) throw new RuntimeException("HTTP " + code);
            InputStream in = c.getInputStream();
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[8192];
            int n;
            while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
            in.close();
            return out.toString("UTF-8");
        } finally {
            c.disconnect();
        }
    }

    /** Gitee contents 接口返回 base64，取出来当文本。 */
    public static String giteeGet(String url) throws Exception {
        String json = get(url);
        JSONObject obj = new JSONObject(json);
        String content = obj.optString("content", "");
        if (content.isEmpty()) throw new RuntimeException("Gitee 返回里没有内容");
        byte[] raw = android.util.Base64.decode(content, android.util.Base64.DEFAULT);
        return new String(raw, "UTF-8");
    }

    private static String fetchSource(String[] src, String file) throws Exception {
        if ("gitee".equals(src[1])) {
            String name = file.isEmpty() ? "packs.json" : file;
            return giteeGet(RulePackCore.giteeFileUrl(src[2], name));
        }
        return get(file.isEmpty() ? src[2] : RulePackCore.packUrl(src[2], file));
    }

    /** 单个包文件：优先用索引所在的源，失败就换其余源再试。 */
    private static String fetchPack(String[] src, String file) throws Exception {
        Exception last = null;
        for (String[] one : RulePackCore.SOURCES) {
            if (one[0].equals(src[0])) continue;
            try {
                return fetchSource(one, file);
            } catch (Exception e) {
                last = e;
            }
        }
        try {
            return fetchSource(src, file);
        } catch (Exception e) {
            last = e;
        }
        throw last == null ? new RuntimeException("取不到规则包") : last;
    }

    // ------------------------------------------------------------ 安装
    public static int install(Db db, JSONObject pack) throws Exception {
        String pid = pack.getString("id");
        String src = RulePackCore.sourceOf(pid);
        Map<String, Db.Rule> old = new HashMap<>();
        for (Db.Rule r : db.rules(src)) old.put(r.name, r);
        JSONArray rules = pack.getJSONArray("rules");
        List<String> keep = new ArrayList<>();
        int base = 80;
        if ("spam-cn".equals(pid)) base = 10;
        else if ("promo".equals(pid)) base = 30;
        else if ("bills".equals(pid)) base = 40;
        else if ("digest".equals(pid)) base = 50;
        for (int i = 0; i < rules.length(); i++) {
            JSONObject r = rules.getJSONObject(i);
            String name = r.getString("name");
            keep.add(name);
            Db.Rule rule = new Db.Rule();
            Db.Rule prev = old.get(name);
            rule.id = prev == null ? 0 : prev.id;
            rule.name = name;
            rule.enabled = prev == null ? 1 : prev.enabled;
            rule.priority = base + i;
            rule.matchAll = r.optInt("match_all", 1);
            rule.accountId = null;
            rule.conditions = r.getJSONArray("conditions").toString();
            rule.actions = r.getJSONArray("actions").toString();
            rule.source = src;
            db.saveRule(rule);
        }
        for (Map.Entry<String, Db.Rule> e : old.entrySet()) {
            if (!keep.contains(e.getKey())) db.deleteRule(e.getValue().id);
        }
        return rules.length();
    }

    public static int count(Db db, String pid) {
        return db.rules(RulePackCore.sourceOf(pid)).size();
    }

    public static int enabledCount(Db db, String pid) {
        int n = 0;
        for (Db.Rule r : db.rules(RulePackCore.sourceOf(pid))) if (r.enabled == 1) n++;
        return n;
    }

    /** 停用 / 启用整包；返回新的启用状态。 */
    public static int toggle(Db db, String pid) {
        List<Db.Rule> rows = db.rules(RulePackCore.sourceOf(pid));
        boolean anyOn = false;
        for (Db.Rule r : rows) if (r.enabled == 1) anyOn = true;
        int next = anyOn ? 0 : 1;
        for (Db.Rule r : rows) {
            r.enabled = next;
            db.saveRule(r);
        }
        return next;
    }

    // ------------------------------------------------------------ 同步
    public static class Result {
        public boolean ok;
        public String error = "";
        public int packs;
        public int rules;
        public String detail = "";
    }

    public static Result sync(Context ctx, Db db) {
        Result res = new Result();
        String indexText = null;
        String[] indexSrc = null;
        String lastErr = "";
        for (String[] one : RulePackCore.SOURCES) {
            try {
                indexText = fetchSource(one, "");
                indexSrc = one;
                break;
            } catch (Exception e) {
                lastErr = one[0] + ": " + e.getClass().getSimpleName() + ": " + e.getMessage();
            }
        }
        if (indexText == null) {
            res.error = lastErr.isEmpty() ? "网络不可用" : lastErr;
            return res;
        }
        JSONObject index;
        try {
            index = RulePackCore.parseIndex(indexText);
        } catch (Exception e) {
            res.error = "索引格式不对：" + e.getMessage();
            return res;
        }
        JSONObject meta = new JSONObject();
        StringBuilder bad = new StringBuilder();
        try {
            for (JSONObject item : RulePackCore.packs(index)) {
                String pid = item.optString("id");
                try {
                    String text = fetchSource(indexSrc, item.optString("file"));
                    JSONObject pack = RulePackCore.parsePack(text, pid);
                    int n = install(db, pack);
                    res.packs++;
                    res.rules += n;
                    JSONObject one = new JSONObject();
                    one.put("version", pack.optString("version"));
                    one.put("updated", pack.optString("updated"));
                    one.put("count", n);
                    meta.put(pid, one);
                } catch (Exception e) {
                    if (bad.length() > 0) bad.append("、");
                    bad.append(pid);
                }
            }
        } catch (Exception e) {
            res.error = "读取索引失败：" + e.getMessage();
            return res;
        }
        prefs(ctx).edit()
                .putString(RulePackCore.META_KEY, meta.toString())
                .putString(RulePackCore.INDEX_KEY, index.toString())
                .putLong(RulePackCore.LAST_KEY, System.currentTimeMillis() / 1000)
                .apply();
        res.ok = res.packs > 0;
        if (!res.ok) res.error = "一个规则包都没拉到";
        res.detail = bad.length() > 0 ? "失败：" + bad : "";
        return res;
    }

    public static boolean autoEnabled(Context ctx) {
        return !"0".equals(prefs(ctx).getString(RulePackCore.AUTO_KEY, "1"));
    }

    public static void setAuto(Context ctx, boolean on) {
        prefs(ctx).edit().putString(RulePackCore.AUTO_KEY, on ? "1" : "0").apply();
    }

    public static long lastCheck(Context ctx) {
        return prefs(ctx).getLong(RulePackCore.LAST_KEY, 0);
    }

    public static boolean due(Context ctx) {
        if (!autoEnabled(ctx)) return false;
        long last = lastCheck(ctx);
        return System.currentTimeMillis() / 1000 - last >= RulePackCore.AUTO_INTERVAL_DAYS * 86400L;
    }

    public static JSONObject meta(Context ctx) {
        try {
            return new JSONObject(prefs(ctx).getString(RulePackCore.META_KEY, "{}"));
        } catch (Exception e) {
            return new JSONObject();
        }
    }

    public static List<JSONObject> cachedPacks(Context ctx) {
        List<JSONObject> list = new ArrayList<>();
        try {
            JSONObject index = new JSONObject(prefs(ctx).getString(RulePackCore.INDEX_KEY, "{}"));
            return RulePackCore.packs(index);
        } catch (Exception e) {
            return list;
        }
    }
}
