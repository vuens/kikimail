package com.kikimail.app;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Base64;
import java.util.List;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import javax.net.ssl.SSLParameters;
import javax.net.ssl.SSLSocket;
import javax.net.ssl.SSLSocketFactory;

/**
 * 极简 IMAP4rev1 客户端（只实现收信需要的命令），不依赖 JavaMail。
 */
public class Imap implements AutoCloseable {

    public static class Line {
        public String text = "";
        public byte[] literal;
    }

    public static class Reply {
        public boolean ok;
        public List<Line> lines = new ArrayList<>();
        public String text = "";

        public String joined() {
            StringBuilder sb = new StringBuilder();
            for (Line l : lines) sb.append(l.text).append('\n');
            return sb.toString();
        }
    }

    public static class Header {
        public int uid;
        public boolean seen;
        public boolean flagged;
        public int size;
        public long dateTs;
        public boolean hasAttachment;
        public byte[] rawHeaders = new byte[0];
    }

    private static final Pattern UID_P = Pattern.compile("\\bUID (\\d+)");
    private static final Pattern FLAGS_P = Pattern.compile("\\bFLAGS \\(([^)]*)\\)");
    private static final Pattern SIZE_P = Pattern.compile("\\bRFC822\\.SIZE (\\d+)");

    private Socket socket;
    private InputStream in;
    private OutputStream out;
    private int tagSeq = 1;

    // ------------------------------------------------------------ 连接
    public void connect(String host, int port, int timeoutMs) throws IOException {
        Socket plain = new Socket();
        plain.connect(new InetSocketAddress(host, port), timeoutMs);
        plain.setSoTimeout(timeoutMs);
        SSLSocketFactory f = (SSLSocketFactory) SSLSocketFactory.getDefault();
        SSLSocket ssl = (SSLSocket) f.createSocket(plain, host, port, true);
        SSLParameters params = ssl.getSSLParameters();
        params.setEndpointIdentificationAlgorithm("HTTPS");
        ssl.setSSLParameters(params);
        ssl.startHandshake();
        socket = ssl;
        in = socket.getInputStream();
        out = socket.getOutputStream();
        readLine(); // 服务器欢迎语
    }

    /** 仅供本地协议自测：明文连接，不做 TLS。 */
    void connectPlainForTest(String host, int port, int timeoutMs) throws IOException {
        Socket plain = new Socket();
        plain.connect(new InetSocketAddress(host, port), timeoutMs);
        plain.setSoTimeout(timeoutMs);
        socket = plain;
        in = socket.getInputStream();
        out = socket.getOutputStream();
        readLine();
    }

    @Override
    public void close() {
        try {
            if (socket != null) socket.close();
        } catch (IOException ignored) {
        }
        socket = null;
    }

    private String readLine() throws IOException {
        ByteArrayOutputStream buf = new ByteArrayOutputStream();
        int c;
        while ((c = in.read()) != -1) {
            if (c == '\n') break;
            if (c == '\r') {
                int n = in.read();
                if (n != '\n' && n != -1) buf.write(n);
                break;
            }
            buf.write(c);
        }
        if (c == -1 && buf.size() == 0) return null;
        return new String(buf.toByteArray(), StandardCharsets.UTF_8);
    }

    private byte[] readN(int n) throws IOException {
        byte[] data = new byte[n];
        int off = 0;
        while (off < n) {
            int r = in.read(data, off, n - off);
            if (r < 0) break;
            off += r;
        }
        return data;
    }

    private Reply readReply(String tag) throws IOException {
        Reply reply = new Reply();
        StringBuilder text = new StringBuilder();
        while (true) {
            String line = readLine();
            if (line == null) break;
            Line ln = new Line();
            ln.text = line;
            if (line.endsWith("}")) {
                int i = line.lastIndexOf('{');
                try {
                    int n = Integer.parseInt(line.substring(i + 1, line.length() - 1).trim());
                    ln.literal = readN(n);
                    String tail = readLine();
                    if (tail != null && !tail.isEmpty() && !tail.startsWith("*")) {
                        text.append(tail).append(' ');
                    }
                } catch (NumberFormatException ignored) {
                }
            }
            reply.lines.add(ln);
            if (line.startsWith(tag + " ")) {
                reply.ok = line.substring(tag.length()).trim().toUpperCase(Locale.US).startsWith("OK");
                reply.text = text.toString().trim();
                break;
            }
            if (line.startsWith("* ")) text.append(line).append(' ');
        }
        return reply;
    }

    public Reply cmd(String command) throws IOException {
        String tag = "A" + (tagSeq++);
        out.write((tag + " " + command + "\r\n").getBytes(StandardCharsets.UTF_8));
        out.flush();
        return readReply(tag);
    }

    // ------------------------------------------------------------ 命令
    public Reply login(String user, String password) throws IOException {
        Reply r = cmd("LOGIN " + quote(user) + " " + quote(password));
        if (r.ok) sendId();
        return r;
    }

    /** 授权登录：AUTHENTICATE XOAUTH2，SASL 初始响应随命令一起发。 */
    public Reply authXoauth2(String user, String token) throws IOException {
        String tag = "A" + (tagSeq++);
        out.write((tag + " AUTHENTICATE XOAUTH2 " + OAuthCore.xoauth2Base64(user, token) + "\r\n")
                .getBytes(StandardCharsets.UTF_8));
        out.flush();
        Reply reply = new Reply();
        while (true) {
            String line = readLine();
            if (line == null) break;
            Line ln = new Line();
            ln.text = line;
            reply.lines.add(ln);
            if (line.startsWith("+")) {
                // 服务器要我们再说一遍：给个空行收尾（认证已失败，别卡住连接）
                out.write("\r\n".getBytes(StandardCharsets.UTF_8));
                out.flush();
                Reply tail = readReply(tag);
                reply.lines.addAll(tail.lines);
                reply.ok = tail.ok;
                reply.text = tail.text;
                break;
            }
            if (line.startsWith(tag + " ")) {
                reply.ok = line.substring(tag.length()).trim().toUpperCase(Locale.US).startsWith("OK");
                reply.text = line;
                break;
            }
        }
        if (reply.ok) sendId();
        return reply;
    }

    /** QQ / 网易邮箱需要客户端先报 ID，否则回 Unsafe Login。 */
    private void sendId() {
        try {
            cmd("ID (\"name\" \"KikiMail\" \"version\" \"1.0.0\" \"vendor\" \"kikimail\")");
        } catch (IOException ignored) {
        }
    }

    public List<String> listFolders() throws IOException {
        Reply r = cmd("LIST \"\" \"*\"");
        List<String> names = new ArrayList<>();
        for (Line l : r.lines) {
            String t = l.text;
            if (!t.startsWith("* LIST") && !t.startsWith("* LSUB")) continue;
            int close = t.lastIndexOf(')');
            if (close < 0) continue;
            // 形如：* LIST (\Sent) "/" "&XfJT0ZAB-"
            String rest = t.substring(close + 1).trim();
            if (rest.isEmpty()) continue;
            String name;
            int lastQuote = rest.lastIndexOf('"');
            if (lastQuote > 0) {
                int prevQuote = rest.lastIndexOf('"', lastQuote - 1);
                name = prevQuote >= 0 ? rest.substring(prevQuote + 1, lastQuote) : rest.replace("\"", "");
            } else {
                int sp = rest.lastIndexOf(' ');
                name = sp >= 0 ? rest.substring(sp + 1) : rest;
            }
            if (!name.isEmpty()) names.add(decodeMutf7(name));
        }
        return names;
    }

    public boolean select(String folder) throws IOException {
        Reply r = cmd("SELECT " + quote(folder));
        return r.ok;
    }

    public List<Integer> uidSearch(String criteria) throws IOException {
        Reply r = cmd("UID SEARCH " + criteria);
        List<Integer> uids = new ArrayList<>();
        for (Line l : r.lines) {
            if (!l.text.startsWith("* SEARCH")) continue;
            for (String token : l.text.substring(8).trim().split("\\s+")) {
                try {
                    uids.add(Integer.parseInt(token));
                } catch (NumberFormatException ignored) {
                }
            }
        }
        return uids;
    }

    public List<Header> fetchHeaders(List<Integer> uids) throws IOException {
        List<Header> out2 = new ArrayList<>();
        if (uids.isEmpty()) return out2;
        StringBuilder set = new StringBuilder();
        for (int i = 0; i < uids.size(); i++) {
            if (i > 0) set.append(',');
            set.append(uids.get(i));
        }
        Reply r = cmd("UID FETCH " + set + " (UID FLAGS RFC822.SIZE INTERNALDATE BODYSTRUCTURE "
                + "BODY.PEEK[HEADER.FIELDS (FROM TO CC SUBJECT DATE MESSAGE-ID)])");
        for (Line l : r.lines) {
            if (l.literal == null || l.literal.length == 0) continue;
            Header h = new Header();
            Matcher m = UID_P.matcher(l.text);
            if (!m.find()) continue;
            h.uid = Integer.parseInt(m.group(1));
            Matcher fm = FLAGS_P.matcher(l.text);
            if (fm.find()) {
                String flags = fm.group(1).toLowerCase(Locale.US);
                h.seen = flags.contains("\\seen");
                h.flagged = flags.contains("\\flagged");
            }
            Matcher sm = SIZE_P.matcher(l.text);
            if (sm.find()) h.size = Integer.parseInt(sm.group(1));
            String low = l.text.toLowerCase(Locale.US);
            h.hasAttachment = low.contains("attachment") || low.contains("\"name\"")
                    || low.contains("filename");
            h.rawHeaders = l.literal;
            out2.add(h);
        }
        return out2;
    }

    public byte[] fetchRaw(int uid) throws IOException {
        Reply r = cmd("UID FETCH " + uid + " (BODY.PEEK[])");
        for (Line l : r.lines) {
            if (l.literal != null && l.literal.length > 0) return l.literal;
        }
        return new byte[0];
    }

    public void storeFlag(int uid, String flag, boolean add) throws IOException {
        cmd("UID STORE " + uid + " " + (add ? "+FLAGS " : "-FLAGS ") + "(" + flag + ")");
    }

    public boolean copyTo(int uid, String folder) throws IOException {
        return cmd("UID COPY " + uid + " " + quote(folder)).ok;
    }

    public void deleteUid(int uid) throws IOException {
        cmd("UID STORE " + uid + " +FLAGS (\\Deleted)");
        cmd("EXPUNGE");
    }

    /** UID MOVE 批量搬（一步顶 COPY+DELETE）；服务器不认 MOVE 就返回 false，让调用方回退。 */
    public boolean moveUids(List<Integer> uids, String folder) throws IOException {
        if (uids == null || uids.isEmpty()) return true;
        for (int i = 0; i < uids.size(); i += 200) {
            List<Integer> part = uids.subList(i, Math.min(uids.size(), i + 200));
            StringBuilder sb = new StringBuilder();
            for (Integer uid : part) {
                if (sb.length() > 0) sb.append(',');
                sb.append(uid);
            }
            Reply r = cmd("UID MOVE " + sb + " " + quote(folder));
            if (!r.ok) return false;
        }
        return true;
    }

    /** 打上 \Deleted 再 EXPUNGE，确认服务器真的执行了。 */
    public boolean deleteUids(List<Integer> uids) throws IOException {
        if (uids == null || uids.isEmpty()) return true;
        for (int i = 0; i < uids.size(); i += 200) {
            List<Integer> part = uids.subList(i, Math.min(uids.size(), i + 200));
            StringBuilder sb = new StringBuilder();
            for (Integer uid : part) {
                if (sb.length() > 0) sb.append(',');
                sb.append(uid);
            }
            Reply store = cmd("UID STORE " + sb + " +FLAGS (\\Deleted)");
            if (!store.ok) return false;
        }
        Reply exp = cmd("EXPUNGE");
        return exp.ok;
    }

    public boolean append(String folder, byte[] raw, boolean seen) throws IOException {
        String tag = "A" + (tagSeq++);
        String flags = seen ? "(\\Seen)" : "()";
        out.write((tag + " APPEND " + quote(folder) + " " + flags + " {" + raw.length + "}\r\n")
                .getBytes(StandardCharsets.UTF_8));
        out.flush();
        String cont = readLine();
        if (cont == null || !cont.startsWith("+")) {
            return false;
        }
        out.write(raw);
        out.write("\r\n".getBytes(StandardCharsets.UTF_8));
        out.flush();
        Reply r = readReply(tag);
        return r.ok;
    }

    public void logout() {
        try {
            cmd("LOGOUT");
        } catch (IOException ignored) {
        }
        close();
    }

    // ------------------------------------------------------------ 工具
    public static String quote(String s) {
        return "\"" + s.replace("\\", "\\\\").replace("\"", "\\\"") + "\"";
    }

    /** IMAP 修改版 UTF-7：&XfJT0ZAB- */
    public static String decodeMutf7(String value) {
        if (value == null || value.indexOf('&') < 0) return value;
        StringBuilder out = new StringBuilder();
        int i = 0;
        while (i < value.length()) {
            char c = value.charAt(i);
            if (c != '&') {
                out.append(c);
                i++;
                continue;
            }
            int j = value.indexOf('-', i);
            if (j < 0) {
                out.append(value.substring(i));
                break;
            }
            String chunk = value.substring(i + 1, j);
            if (chunk.isEmpty()) {
                out.append('&');
            } else {
                String b64 = chunk.replace(',', '/');
                while (b64.length() % 4 != 0) b64 += "=";
                try {
                    out.append(new String(Base64.getDecoder().decode(b64), "UTF-16BE"));
                } catch (Exception e) {
                    out.append(value, i, j + 1);
                }
            }
            i = j + 1;
        }
        return out.toString();
    }

    public static String detectRole(String name) {
        String low = name.toLowerCase(Locale.US);
        if (low.equals("inbox") || low.equals("收件箱")) return "inbox";
        if ((low.contains("sent") || low.contains("已发送") || low.contains("已发")) && !low.contains("草稿"))
            return "sent";
        if (low.contains("draft") || low.contains("草稿")) return "drafts";
        if (low.contains("trash") || low.contains("deleted") || low.contains("已删除")
                || low.contains("回收站") || low.contains("废纸篓")) return "trash";
        if (low.contains("junk") || low.contains("spam") || low.contains("垃圾")) return "junk";
        if (low.contains("archive") || low.contains("归档")) return "archive";
        return "custom";
    }
}
