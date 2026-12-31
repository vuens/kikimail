package com.kikimail.app;

import java.io.ByteArrayOutputStream;
import java.nio.charset.Charset;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Base64;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * 邮件解析：头部解码、multipart 拆分、正文与附件解码。纯 Java，可在桌面上单测。
 */
public class Mime {

    public static class Part {
        public String filename = "";
        public String mime = "application/octet-stream";
        public byte[] data = new byte[0];
    }

    public static class Parsed {
        public String subject = "";
        public String fromName = "";
        public String fromAddr = "";
        public String to = "";
        public String cc = "";
        public String messageId = "";
        public String dateRaw = "";
        public long dateTs = 0;
        public String text = "";
        public String html = "";
        public String snippet = "";
        public List<Part> attachments = new ArrayList<>();

        public boolean hasAttachment() {
            return !attachments.isEmpty();
        }
    }

    private static final Pattern ENCODED = Pattern.compile("=\\?([^?]+)\\?([BbQq])\\?([^?]*)\\?=");
    private static final Pattern ADDR = Pattern.compile("^\\s*\"?([^\"]*?)\"?\\s*<([^>]+)>\\s*$");

    // ------------------------------------------------------------ 入口
    public static Parsed parse(byte[] raw) {
        Parsed out = new Parsed();
        int idx = indexOf(raw, new byte[]{'\r', '\n', '\r', '\n'});
        int headLen = 4;
        if (idx < 0) {
            idx = indexOf(raw, new byte[]{'\n', '\n'});
            headLen = 2;
        }
        byte[] head = idx < 0 ? raw : Arrays.copyOfRange(raw, 0, idx);
        byte[] body = idx < 0 ? new byte[0] : Arrays.copyOfRange(raw, idx + headLen, raw.length);
        Map<String, String> headers = parseHeaders(head);
        out.subject = decodeHeader(headers.get("subject"));
        if (out.subject == null || out.subject.isEmpty()) out.subject = "（无主题）";
        String[] from = parseAddress(headers.get("from"));
        out.fromName = from[0];
        out.fromAddr = from[1];
        out.to = decodeHeader(headers.get("to"));
        out.cc = decodeHeader(headers.get("cc"));
        out.messageId = trim(headers.get("message-id"));
        out.dateRaw = trim(headers.get("date"));
        out.dateTs = parseDate(out.dateRaw);
        walk(headers, body, out);
        if (out.text.trim().isEmpty() && !out.html.isEmpty()) out.text = htmlToText(out.html);
        out.snippet = snippet(out.text);
        return out;
    }

    public static Map<String, String> parseHeaders(byte[] head) {
        Map<String, String> map = new HashMap<>();
        String text = new String(head, StandardCharsets.ISO_8859_1);
        String[] lines = text.split("\r?\n");
        String current = null;
        StringBuilder buf = new StringBuilder();
        for (String line : lines) {
            if (line.startsWith(" ") || line.startsWith("\t")) {
                if (current != null) buf.append(' ').append(line.trim());
                continue;
            }
            if (current != null) {
                map.put(current, buf.toString().trim());
                current = null;
                buf.setLength(0);
            }
            int colon = line.indexOf(':');
            if (colon <= 0) continue;
            current = line.substring(0, colon).trim().toLowerCase(Locale.US);
            buf.append(line.substring(colon + 1).trim());
        }
        if (current != null) map.put(current, buf.toString().trim());
        return map;
    }

    // ------------------------------------------------------------ 递归解析
    private static void walk(Map<String, String> headers, byte[] body, Parsed out) {
        String ctype = headers.getOrDefault("content-type", "text/plain");
        String low = ctype.toLowerCase(Locale.US);
        String boundary = param(ctype, "boundary");
        String disposition = headers.getOrDefault("content-disposition", "");
        String filename = param(headers.getOrDefault("content-disposition", ""), "filename");
        if (filename == null) filename = param(ctype, "name");
        String charset = param(ctype, "charset");
        String cte = headers.getOrDefault("content-transfer-encoding", "").toLowerCase(Locale.US).trim();

        if (low.startsWith("multipart/") && boundary != null && body.length > 0) {
            for (byte[][] piece : splitParts(body, boundary)) {
                Map<String, String> sub = parseHeaders(piece[0]);
                walk(sub, piece[1], out);
            }
            return;
        }

        boolean isAttachment = (disposition != null && disposition.toLowerCase(Locale.US).contains("attachment"))
                || filename != null || low.startsWith("application/") || low.startsWith("image/")
                || low.startsWith("audio/") || low.startsWith("video/");
        if (isAttachment && (filename != null || disposition != null)) {
            Part p = new Part();
            p.filename = filename == null ? "附件" : decodeHeader(filename);
            p.mime = low.split(";")[0].trim();
            p.data = decodeBody(body, cte);
            out.attachments.add(p);
            return;
        }
        if (low.startsWith("text/plain")) {
            out.text = out.text + decodeText(body, cte, charset) + "\n";
        } else if (low.startsWith("text/html")) {
            out.html = out.html + decodeText(body, cte, charset) + "\n";
        }
    }

    private static List<byte[][]> splitParts(byte[] body, String boundary) {
        List<byte[][]> parts = new ArrayList<>();
        String text = new String(body, StandardCharsets.ISO_8859_1);
        String dash = "--" + boundary;
        int pos = 0;
        while (true) {
            int start = text.indexOf(dash, pos);
            if (start < 0) break;
            int afterDash = start + dash.length();
            if (text.startsWith("--", afterDash)) break;
            int headerStart = text.indexOf("\n", afterDash);
            if (headerStart < 0) break;
            int next = text.indexOf(dash, headerStart);
            if (next < 0) next = text.length();
            String piece = text.substring(headerStart + 1, next);
            int split = piece.indexOf("\r\n\r\n");
            int hl = 4;
            if (split < 0) {
                split = piece.indexOf("\n\n");
                hl = 2;
            }
            String headPart = split < 0 ? piece : piece.substring(0, split);
            String bodyPart = split < 0 ? "" : piece.substring(split + hl);
            if (bodyPart.endsWith("\r\n")) bodyPart = bodyPart.substring(0, bodyPart.length() - 2);
            parts.add(new byte[][]{
                    headPart.getBytes(StandardCharsets.ISO_8859_1),
                    bodyPart.getBytes(StandardCharsets.ISO_8859_1)});
            pos = next;
        }
        return parts;
    }

    // ------------------------------------------------------------ 解码
    public static byte[] decodeBody(byte[] body, String cte) {
        if (cte == null) cte = "";
        cte = cte.toLowerCase(Locale.US);
        if (cte.contains("base64")) {
            String s = new String(body, StandardCharsets.ISO_8859_1).replaceAll("[^A-Za-z0-9+/=]", "");
            try {
                return Base64.getMimeDecoder().decode(s);
            } catch (IllegalArgumentException e) {
                return new byte[0];
            }
        }
        if (cte.contains("quoted-printable")) {
            return decodeQuotedPrintable(body);
        }
        return body;
    }

    private static byte[] decodeQuotedPrintable(byte[] body) {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        for (int i = 0; i < body.length; i++) {
            byte b = body[i];
            if (b == '=') {
                if (i + 1 < body.length && (body[i + 1] == '\r' || body[i + 1] == '\n')) {
                    i++;
                    if (body[i] == '\r' && i + 1 < body.length && body[i + 1] == '\n') i++;
                    continue;
                }
                if (i + 2 < body.length) {
                    try {
                        int v = Integer.parseInt(new String(body, i + 1, 2, StandardCharsets.ISO_8859_1), 16);
                        out.write(v);
                        i += 2;
                        continue;
                    } catch (NumberFormatException ignored) {
                    }
                }
            }
            out.write(b);
        }
        return out.toByteArray();
    }

    public static String decodeText(byte[] body, String cte, String charset) {
        byte[] data = decodeBody(body, cte);
        String cs = charset == null || charset.isEmpty() ? "UTF-8" : charset.replace("\"", "").trim();
        for (String candidate : new String[]{cs, "UTF-8", "GB18030", "ISO-8859-1"}) {
            try {
                return new String(data, Charset.forName(candidate));
            } catch (Exception ignored) {
            }
        }
        return new String(data, StandardCharsets.UTF_8);
    }

    /** RFC 2047 编码字（=?utf-8?B?..?=）解码。 */
    public static String decodeHeader(String value) {
        if (value == null) return "";
        if (value.indexOf("=?") < 0) return value.trim();
        StringBuilder out = new StringBuilder();
        Matcher m = ENCODED.matcher(value);
        int last = 0;
        while (m.find()) {
            out.append(value, last, m.start());
            String charset = m.group(1).split("\\*")[0];
            String enc = m.group(2).toUpperCase(Locale.US);
            String payload = m.group(3);
            try {
                byte[] data;
                if (enc.equals("B")) {
                    String s = payload.replaceAll("[^A-Za-z0-9+/=]", "");
                    while (s.length() % 4 != 0) s += "=";
                    data = Base64.getMimeDecoder().decode(s);
                } else {
                    data = decodeQuotedPrintable(payload.replace('_', ' ').getBytes(StandardCharsets.ISO_8859_1));
                }
                String text;
                try {
                    text = new String(data, Charset.forName(charset));
                } catch (Exception e) {
                    text = new String(data, StandardCharsets.UTF_8);
                }
                out.append(text);
            } catch (Exception e) {
                out.append(m.group(0));
            }
            last = m.end();
        }
        out.append(value.substring(last));
        // 相邻编码字之间可能插入空格，收紧一下
        return out.toString().replaceAll("\\?=\\s+=\\?", "?==?").trim();
    }

    public static String[] parseAddress(String value) {
        String v = decodeHeader(value);
        if (v == null) v = "";
        Matcher m = ADDR.matcher(v);
        if (m.find()) {
            String name = m.group(1) == null ? "" : m.group(1).trim();
            String addr = m.group(2).trim();
            if (name.isEmpty()) name = addr.split("@")[0];
            return new String[]{name, addr};
        }
        String addr = v.trim();
        return new String[]{addr.isEmpty() ? "" : addr.split("@")[0], addr};
    }

    public static long parseDate(String value) {
        if (value == null || value.isEmpty()) return 0;
        String v = value.replaceAll("\\(.*?\\)", "").trim();
        String[] patterns = {
                "EEE, d MMM yyyy HH:mm:ss Z",
                "d MMM yyyy HH:mm:ss Z",
                "EEE, d MMM yyyy HH:mm:ss zzz",
                "yyyy-MM-dd'T'HH:mm:ssZ",
                "EEE, d MMM yyyy HH:mm Z",
        };
        for (String p : patterns) {
            try {
                SimpleDateFormat f = new SimpleDateFormat(p, Locale.US);
                java.util.Date d = f.parse(v);
                if (d != null) return d.getTime();
            } catch (Exception ignored) {
            }
        }
        return 0;
    }

    public static String htmlToText(String html) {
        if (html == null) return "";
        String t = html.replaceAll("(?is)<(script|style).*?</\\1>", " ");
        t = t.replaceAll("(?i)<br\\s*/?>|</p>|</div>|</tr>", "\n");
        t = t.replaceAll("<[^>]+>", " ");
        t = t.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<")
                .replace("&gt;", ">").replace("&quot;", "\"").replace("&#39;", "'");
        return t.replaceAll("[ \\t\\x0B\\f\\r]+", " ").trim();
    }

    public static String snippet(String text) {
        if (text == null) return "";
        String flat = text.replaceAll("\\s+", " ").trim();
        return flat.length() > 160 ? flat.substring(0, 160) : flat;
    }

    // ------------------------------------------------------------ 细节工具
    public static String param(String header, String key) {
        if (header == null) return null;
        Pattern p = Pattern.compile("(?i)(?:^|;)\\s*" + key + "\\s*=\\s*(\"([^\"]*)\"|([^;]*))");
        Matcher m = p.matcher(header);
        if (!m.find()) return null;
        String v = m.group(2) != null ? m.group(2) : m.group(3);
        return v == null ? null : v.trim();
    }

    private static int indexOf(byte[] data, byte[] needle) {
        outer:
        for (int i = 0; i + needle.length <= data.length; i++) {
            for (int j = 0; j < needle.length; j++) {
                if (data[i + j] != needle[j]) continue outer;
            }
            return i;
        }
        return -1;
    }

    private static String trim(String s) {
        return s == null ? "" : s.trim();
    }

    /** 会话键：去掉 Re:/Fwd:/回复: 前缀后的小写主题。 */
    public static String threadKey(String subject, String messageId) {
        String s = subject == null ? "" : subject.trim();
        s = s.replaceAll("(?i)^\\s*((re|fw|fwd|aw|sv|回复|答复|转发|转)\\s*[:：]\\s*)+", "");
        s = s.replaceAll("\\s+", " ").trim().toLowerCase(Locale.US);
        if (s.isEmpty()) return messageId == null ? "" : messageId;
        return s;
    }
}
