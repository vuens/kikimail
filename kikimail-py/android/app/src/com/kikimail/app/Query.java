package com.kikimail.app;

import java.util.ArrayList;
import java.util.List;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * 搜索语法解析：from: to: subject: snippet: label: has:attachment is:unread …
 * 纯 Java、不碰 Android API，可以直接在桌面上跑自测（android/test/CoreTest.java）。
 */
public final class Query {

    private static final Pattern TOKEN = Pattern.compile(
            "(from|to|subject|snippet|label|has|is):(\"[^\"]*\"|\\S+)",
            Pattern.CASE_INSENSITIVE);

    public static final class Parsed {
        public final String where;
        public final List<String> args;

        Parsed(String where, List<String> args) {
            this.where = where;
            this.args = args;
        }

        public boolean isEmpty() {
            return where.isEmpty();
        }
    }

    private Query() {
    }

    public static Parsed parse(String text) {
        List<String> where = new ArrayList<>();
        List<String> args = new ArrayList<>();
        if (text == null || text.trim().isEmpty()) return new Parsed("", args);

        List<String> free = new ArrayList<>();
        int pos = 0;
        Matcher m = TOKEN.matcher(text);
        while (m.find()) {
            String chunk = text.substring(pos, m.start()).trim();
            if (!chunk.isEmpty()) {
                for (String part : chunk.split("\\s+")) if (!part.isEmpty()) free.add(part);
            }
            pos = m.end();
            String name = m.group(1).toLowerCase();
            String value = m.group(2).replace("\"", "").trim();
            if (value.isEmpty()) continue;
            if ("from".equals(name)) {
                where.add("(m.from_addr LIKE ? OR m.from_name LIKE ?)");
                args.add("%" + value + "%");
                args.add("%" + value + "%");
            } else if ("to".equals(name)) {
                where.add("(m.to_addrs LIKE ? OR m.cc_addrs LIKE ?)");
                args.add("%" + value + "%");
                args.add("%" + value + "%");
            } else if ("subject".equals(name)) {
                where.add("m.subject LIKE ?");
                args.add("%" + value + "%");
            } else if ("snippet".equals(name)) {
                where.add("m.snippet LIKE ?");
                args.add("%" + value + "%");
            } else if ("label".equals(name)) {
                where.add("m.labels LIKE ?");
                args.add("%" + value + "%");
            } else if ("has".equals(name)) {
                String flag = value.toLowerCase();
                if ("attachment".equals(flag) || "attach".equals(flag) || "file".equals(flag)
                        || "附件".equals(value)) {
                    where.add("m.has_attachment=1");
                }
            } else if ("is".equals(name)) {
                String flag = value.toLowerCase();
                if ("unread".equals(flag) || "未读".equals(value)) {
                    where.add("m.seen=0");
                } else if ("read".equals(flag) || "已读".equals(value)) {
                    where.add("m.seen=1");
                } else if ("starred".equals(flag) || "flagged".equals(flag) || "星标".equals(value)) {
                    where.add("m.flagged=1");
                } else if ("attach".equals(flag) || "attachment".equals(flag)) {
                    where.add("m.has_attachment=1");
                }
            }
        }
        String tail = text.substring(pos).trim();
        if (!tail.isEmpty()) {
            for (String part : tail.split("\\s+")) if (!part.isEmpty()) free.add(part);
        }
        for (String word : free) {
            where.add("(m.subject LIKE ? OR m.from_name LIKE ? OR m.from_addr LIKE ? OR m.snippet LIKE ?)");
            String like = "%" + word + "%";
            for (int i = 0; i < 4; i++) args.add(like);
        }
        StringBuilder sql = new StringBuilder();
        for (int i = 0; i < where.size(); i++) {
            if (i > 0) sql.append(" AND ");
            sql.append("(").append(where.get(i)).append(")");
        }
        return new Parsed(sql.toString(), args);
    }
}
