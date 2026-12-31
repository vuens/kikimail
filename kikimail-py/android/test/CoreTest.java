package com.kikimail.app;

import java.io.BufferedInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Base64;
import java.util.Collections;
import java.util.List;
import java.util.Locale;

/**
 * 安卓端核心逻辑的桌面自测：起假的 IMAP / SMTP 服务器，跑真实协议代码。
 * 只依赖 JDK，不需要模拟器：
 *   javac -d build/test app/src/com/kikimail/app/{Mime,Imap,Smtp}.java test/CoreTest.java
 *   java -cp build/test com.kikimail.app.CoreTest
 */
public class CoreTest {

    private static int pass = 0;
    private static int fail = 0;

    private static void ok(String name, boolean cond) {
        if (cond) {
            pass++;
        } else {
            fail++;
            System.out.println("FAIL  " + name);
        }
    }

    private static void eq(String name, Object got, Object want) {
        boolean same = got == null ? want == null : got.equals(want);
        if (!same) System.out.println("      得到 " + got + " / 期望 " + want);
        ok(name, same);
    }

    private static void contains(String name, String haystack, String needle) {
        boolean has = haystack != null && haystack.contains(needle);
        if (!has) System.out.println("      「" + haystack + "」不含「" + needle + "」");
        ok(name, has);
    }

    public static void main(String[] args) throws Exception {
        System.out.println("== KikiMail 安卓核心自测 ==");
        mimeTests();
        imapTests();
        smtpTests();
        queryTests();
        oauthTests();
        rulePackTests();
        System.out.println();
        System.out.println("通过 " + pass + " 项，失败 " + fail + " 项");
        if (fail > 0) System.exit(1);
    }

    // ------------------------------------------------------------ 规则包
    private static void rulePackTests() {
        System.out.println("▶ 规则包");
        try {
            java.nio.file.Path root = java.nio.file.Paths.get("..", "rules");
            String indexText = new String(java.nio.file.Files.readAllBytes(root.resolve("packs.json")),
                    StandardCharsets.UTF_8);
            org.json.JSONObject index = RulePackCore.parseIndex(indexText);
            List<org.json.JSONObject> packs = RulePackCore.packs(index);
            ok("索引能解析", packs.size() >= 4);
            java.util.Set<String> ids = new java.util.HashSet<>();
            for (org.json.JSONObject item : packs) {
                String pid = item.optString("id");
                ids.add(pid);
                String text = new String(java.nio.file.Files.readAllBytes(root.resolve(item.optString("file"))),
                        StandardCharsets.UTF_8);
                org.json.JSONObject pack = RulePackCore.parsePack(text, pid);
                ok("包 " + pid + " 有规则", pack.getJSONArray("rules").length() > 0);
                ok("包 " + pid + " id 一致", pid.equals(pack.optString("id")));
                ok("包 " + pid + " 有版本", !pack.optString("version").isEmpty());
            }
            ok("四个包齐全", ids.contains("spam-cn") && ids.contains("promo")
                    && ids.contains("bills") && ids.contains("digest"));

            // 坏规则必须被拦下
            String spam = new String(java.nio.file.Files.readAllBytes(root.resolve("spam-cn.json")),
                    StandardCharsets.UTF_8);
            String badField = spam.replace("\"field\":\"snippet\"", "\"field\":\"nonsense\"");
            if (badField.equals(spam)) badField = spam.replace("\"field\": \"snippet\"", "\"field\": \"nonsense\"");
            String e1 = "";
            try {
                RulePackCore.parsePack(badField, "spam-cn");
            } catch (Exception e) {
                e1 = String.valueOf(e.getMessage());
            }
            ok("坏字段被拦下", e1.contains("不支持"));

            String e2 = "";
            try {
                RulePackCore.parsePack("{\"id\":\"x\",\"rules\":[{\"name\":\"空\","
                        + "\"conditions\":[],\"actions\":[{\"type\":\"star\"}]}]}", "x");
            } catch (Exception e) {
                e2 = String.valueOf(e.getMessage());
            }
            ok("无条件被拦下", e2.contains("没有条件"));

            ok("规则包链接拼接", RulePackCore.packUrl(
                    "https://raw.githubusercontent.com/vuens/kikimail/main/rules/packs.json",
                    "spam-cn.json").endsWith("/main/rules/spam-cn.json"));
            ok("版本号比较", RulePackCore.compareVersion("2026.12.27", "2026.12.26") > 0
                    && RulePackCore.compareVersion("2026.12.27", "2026.12.27") == 0);
            ok("source 生成", "pack:spam-cn".equals(RulePackCore.sourceOf("spam-cn")));

            // 条件判定：垃圾邮件要命中，正常邮件不能误杀
            ok("代开发票判为垃圾", RulePackCore.textMatch("contains", "可代开发票 点数优惠", "代开发票"));
            ok("正则匹配促销词", RulePackCore.textMatch("regex", "国庆促销 限时特惠", "促销|特价|折扣"));
            ok("正则大小写不敏感", RulePackCore.textMatch("regex", "MEGA SALE", "sale"));
            ok("正常邮件不命中", !RulePackCore.textMatch("contains", "周一例会纪要", "代开发票"));
            ok("坏正则不抛异常", !RulePackCore.textMatch("regex", "abc", "[unclosed"));
            ok("结尾匹配", RulePackCore.textMatch("endswith", "noreply@shop.cn", "@shop.cn"));
            ok("等于匹配带空白", RulePackCore.textMatch("equals", " a@b.com ", "a@b.com"));
        } catch (Exception e) {
            ok("规则包用例跑完：" + e, false);
        }
    }

    // ------------------------------------------------------------ 搜索语法
    private static void queryTests() {
        System.out.println("▶ 搜索语法");

        Query.Parsed empty = Query.parse("   ");
        ok("空查询不出条件", empty.isEmpty() && empty.args.isEmpty());

        Query.Parsed plain = Query.parse("环网");
        contains("裸词查四个字段", plain.where, "m.subject LIKE ?");
        contains("裸词也查摘要", plain.where, "m.snippet LIKE ?");
        eq("裸词 4 个参数", plain.args.size(), 4);
        eq("裸词参数原样", plain.args.get(0), "%环网%");

        Query.Parsed from = Query.parse("from:张工 subject:\"环网割接\"");
        contains("from 查地址别名", from.where, "m.from_addr LIKE ?");
        contains("subject 条件", from.where, "m.subject LIKE ?");
        contains("两个条件 AND", from.where, " AND ");
        ok("带引号的值去掉引号", from.args.contains("%环网割接%"));

        Query.Parsed flags = Query.parse("has:attachment is:unread is:starred");
        contains("has:attachment", flags.where, "m.has_attachment=1");
        contains("is:unread", flags.where, "m.seen=0");
        contains("is:starred", flags.where, "m.flagged=1");
        eq("纯标记查询无参数", flags.args.size(), 0);

        Query.Parsed mixed = Query.parse("label:项目 报销 is:read");
        contains("label 条件", mixed.where, "m.labels LIKE ?");
        contains("is:read", mixed.where, "m.seen=1");
        eq("混合查询参数数", mixed.args.size(), 5);

        Query.Parsed cn = Query.parse("is:未读");
        contains("中文标记等价", cn.where, "m.seen=0");
    }

    // ------------------------------------------------------------ MIME
    private static String b64(String text) {
        return Base64.getEncoder().encodeToString(text.getBytes(StandardCharsets.UTF_8));
    }

    private static String sampleMessage() {
        return "From: =?UTF-8?B?" + b64("张三") + "?= <zhangsan@example.com>\r\n"
                + "To: me@example.com\r\n"
                + "Cc: cc@example.com\r\n"
                + "Subject: =?UTF-8?B?" + b64("你好，测试邮件") + "?=\r\n"
                + "Date: Fri, 26 Dec 2026 10:00:00 +0800\r\n"
                + "Message-Id: <abc123@example.com>\r\n"
                + "MIME-Version: 1.0\r\n"
                + "Content-Type: multipart/alternative; boundary=\"b1\"\r\n"
                + "\r\n"
                + "--b1\r\n"
                + "Content-Type: text/plain; charset=UTF-8\r\n"
                + "Content-Transfer-Encoding: base64\r\n"
                + "\r\n"
                + b64("你好，这是正文。") + "\r\n"
                + "--b1\r\n"
                + "Content-Type: text/html; charset=UTF-8\r\n"
                + "Content-Transfer-Encoding: quoted-printable\r\n"
                + "\r\n"
                + "<p>=E4=BD=A0=E5=A5=BD</p>\r\n"
                + "--b1--\r\n";
    }

    private static String sampleWithAttachment() {
        return "From: Li <li@example.com>\r\n"
                + "To: me@example.com\r\n"
                + "Subject: 带附件\r\n"
                + "Date: Fri, 26 Dec 2026 09:00:00 +0800\r\n"
                + "Content-Type: multipart/mixed; boundary=\"mix\"\r\n"
                + "\r\n"
                + "--mix\r\n"
                + "Content-Type: text/plain; charset=GB18030\r\n"
                + "Content-Transfer-Encoding: base64\r\n"
                + "\r\n"
                + Base64.getEncoder().encodeToString("正文".getBytes(java.nio.charset.Charset.forName("GB18030"))) + "\r\n"
                + "--mix\r\n"
                + "Content-Type: application/pdf; name=\"=?UTF-8?B?" + b64("报告") + "?=.pdf\"\r\n"
                + "Content-Disposition: attachment; filename=\"=?UTF-8?B?" + b64("报告") + "?=.pdf\"\r\n"
                + "Content-Transfer-Encoding: base64\r\n"
                + "\r\n"
                + Base64.getEncoder().encodeToString(new byte[]{1, 2, 3, 4, 5}) + "\r\n"
                + "--mix--\r\n";
    }

    private static void mimeTests() {
        Mime.Parsed p = Mime.parse(sampleMessage().getBytes(StandardCharsets.UTF_8));
        eq("MIME 主题解码", p.subject, "你好，测试邮件");
        eq("MIME 发件人姓名", p.fromName, "张三");
        eq("MIME 发件人地址", p.fromAddr, "zhangsan@example.com");
        eq("MIME 抄送", p.cc, "cc@example.com");
        eq("MIME Message-ID", p.messageId, "<abc123@example.com>");
        ok("MIME 日期解析", p.dateTs > 0);
        contains("MIME 纯文本正文", p.text, "你好，这是正文。");
        contains("MIME HTML 正文", p.html, "你好");
        contains("MIME 摘要", p.snippet, "你好");
        ok("MIME 无附件", !p.hasAttachment());

        Mime.Parsed a = Mime.parse(sampleWithAttachment().getBytes(StandardCharsets.UTF_8));
        eq("附件数量", String.valueOf(a.attachments.size()), "1");
        eq("附件文件名（编码字）", a.attachments.isEmpty() ? "" : a.attachments.get(0).filename, "报告.pdf");
        eq("附件字节数", a.attachments.isEmpty() ? -1 : a.attachments.get(0).data.length, 5);
        eq("GB18030 正文", a.text.trim(), "正文");

        eq("编码字 Q 编码", Mime.decodeHeader("=?utf-8?Q?=E4=BD=A0=E5=A5=BD?="), "你好");
        eq("线程键 去 Re 前缀", Mime.threadKey("Re: 项目进度", null), "项目进度");
        eq("线程键 转发链", Mime.threadKey("Fwd: Re: 项目进度", null), "项目进度");
        eq("HTML 转文本", Mime.htmlToText("<div>a<br>b</div>").replaceAll("\\s+", ""), "ab");
        eq("无主题兜底", Mime.parse("From: x@y.com\r\n\r\nbody".getBytes(StandardCharsets.UTF_8)).subject, "（无主题）");
        eq("MUTF-7 解码", Imap.decodeMutf7("&XfJT0ZAB-"), "已发送");
        eq("角色识别 收件箱", Imap.detectRole("INBOX"), "inbox");
        eq("角色识别 垃圾箱", Imap.detectRole("垃圾邮件"), "junk");
    }

    // ------------------------------------------------------------ 假 IMAP 服务器
    private static String readLine(InputStream in) throws IOException {
        ByteArrayOutputStream buf = new ByteArrayOutputStream();
        int c;
        while ((c = in.read()) != -1) {
            if (c == '\n') break;
            if (c == '\r') continue;
            buf.write(c);
        }
        if (c == -1 && buf.size() == 0) return null;
        return new String(buf.toByteArray(), StandardCharsets.UTF_8);
    }

    private static byte[] readN(InputStream in, int n) throws IOException {
        byte[] data = new byte[n];
        int off = 0;
        while (off < n) {
            int r = in.read(data, off, n - off);
            if (r < 0) break;
            off += r;
        }
        return data;
    }

    private static class FakeImap implements Runnable {
        final ServerSocket server;
        final List<String> commands = Collections.synchronizedList(new ArrayList<String>());
        final List<String> moved = Collections.synchronizedList(new ArrayList<String>());
        volatile byte[] appended;
        volatile String error;

        FakeImap() throws IOException {
            server = new ServerSocket(0);
        }

        int port() {
            return server.getLocalPort();
        }

        @Override
        public void run() {
            try (Socket s = server.accept()) {
                InputStream in = new BufferedInputStream(s.getInputStream());
                OutputStream out = s.getOutputStream();
                write(out, "* OK [CAPABILITY IMAP4rev1] KikiMail fake ready\r\n");
                String headers = sampleHeaders();
                String full = sampleMessage();
                while (true) {
                    String line = readLine(in);
                    if (line == null) break;
                    commands.add(line);
                    int sp = line.indexOf(' ');
                    String tag = sp < 0 ? line : line.substring(0, sp);
                    String cmd = sp < 0 ? "" : line.substring(sp + 1);
                    String upper = cmd.toUpperCase(Locale.US);
                    if (upper.startsWith("LOGIN")) {
                        write(out, tag + " OK LOGIN completed\r\n");
                    } else if (upper.startsWith("ID")) {
                        write(out, "* ID (\"name\" \"fake\")\r\n" + tag + " OK ID completed\r\n");
                    } else if (upper.startsWith("LIST")) {
                        write(out, "* LIST (\\HasNoChildren) \"/\" \"INBOX\"\r\n"
                                + "* LIST (\\Sent) \"/\" \"&XfJT0ZAB-\"\r\n"
                                + "* LIST (\\Drafts) \"/\" \"Drafts\"\r\n"
                                + "* LIST (\\Trash) \"/\" \"Trash\"\r\n"
                                + "* LIST (\\Junk) \"/\" \"Junk\"\r\n"
                                + tag + " OK LIST completed\r\n");
                    } else if (upper.startsWith("SELECT")) {
                        write(out, "* 2 EXISTS\r\n* OK [UIDVALIDITY 1] ok\r\n" + tag + " OK SELECT completed\r\n");
                    } else if (upper.startsWith("UID SEARCH")) {
                        write(out, "* SEARCH 101 102\r\n" + tag + " OK SEARCH completed\r\n");
                    } else if (upper.startsWith("UID FETCH") && upper.contains("HEADER.FIELDS")) {
                        byte[] h = headers.getBytes(StandardCharsets.UTF_8);
                        for (int uid : new int[]{101, 102}) {
                            write(out, "* " + (uid - 100) + " FETCH (UID " + uid
                                    + " FLAGS (\\Seen) RFC822.SIZE 2048 INTERNALDATE \"26-Dec-2026 10:00:00 +0800\""
                                    + " BODYSTRUCTURE (\"TEXT\" \"PLAIN\" (\"CHARSET\" \"UTF-8\") NIL NIL \"7BIT\" 20 1"
                                    + " NIL NIL NIL NIL) BODY[HEADER.FIELDS (FROM TO CC SUBJECT DATE MESSAGE-ID)] {"
                                    + h.length + "}\r\n");
                            out.write(h);
                            write(out, ")\r\n");
                        }
                        write(out, tag + " OK FETCH completed\r\n");
                    } else if (upper.startsWith("UID FETCH")) {
                        byte[] f = full.getBytes(StandardCharsets.UTF_8);
                        write(out, "* 1 FETCH (UID 101 BODY[] {" + f.length + "}\r\n");
                        out.write(f);
                        write(out, ")\r\n" + tag + " OK FETCH completed\r\n");
                    } else if (upper.startsWith("UID STORE")) {
                        write(out, "* 1 FETCH (UID 101 FLAGS (\\Seen \\Flagged))\r\n" + tag + " OK STORE completed\r\n");
                    } else if (upper.startsWith("UID MOVE")) {
                        // 这台假服务器认 UID MOVE（跟 Seznam / Gmail 一样），把搬走的命令记下来给用例断言
                        moved.add(cmd);
                        write(out, tag + " OK MOVE completed\r\n");
                    } else if (upper.startsWith("UID COPY")) {
                        write(out, tag + " OK COPY completed\r\n");
                    } else if (upper.startsWith("APPEND")) {
                        int open = cmd.indexOf('{');
                        int close = cmd.lastIndexOf('}');
                        int n = open > 0 && close > open
                                ? Integer.parseInt(cmd.substring(open + 1, close).trim()) : 0;
                        write(out, "+ Ready for literal data\r\n");
                        appended = readN(in, n);
                        readLine(in);
                        write(out, tag + " OK APPEND completed\r\n");
                    } else if (upper.startsWith("EXPUNGE")) {
                        write(out, "* 2 EXPUNGE\r\n" + tag + " OK EXPUNGE completed\r\n");
                    } else if (upper.startsWith("LOGOUT")) {
                        write(out, "* BYE bye\r\n" + tag + " OK LOGOUT completed\r\n");
                        break;
                    } else {
                        write(out, tag + " BAD unknown command\r\n");
                    }
                }
            } catch (Exception e) {
                error = e.toString();
            }
        }

        private static void write(OutputStream out, String text) throws IOException {
            out.write(text.getBytes(StandardCharsets.UTF_8));
            out.flush();
        }
    }

    private static String sampleHeaders() {
        return "From: =?UTF-8?B?" + b64("张三") + "?= <zhangsan@example.com>\r\n"
                + "To: me@example.com\r\n"
                + "Cc: cc@example.com\r\n"
                + "Subject: =?UTF-8?B?" + b64("你好，测试邮件") + "?=\r\n"
                + "Date: Fri, 26 Dec 2026 10:00:00 +0800\r\n"
                + "Message-Id: <abc123@example.com>\r\n\r\n";
    }

    private static void imapTests() throws Exception {
        FakeImap server = new FakeImap();
        Thread t = new Thread(server);
        t.setDaemon(true);
        t.start();

        Imap imap = new Imap();
        imap.connectPlainForTest("127.0.0.1", server.port(), 5000);
        ok("IMAP 登录", imap.login("me@example.com", "pass").ok);
        List<String> folders = imap.listFolders();
        eq("IMAP 文件夹数量", folders.size(), 5);
        ok("IMAP 中文文件夹（MUTF-7）", folders.contains("已发送"));
        ok("IMAP SELECT", imap.select("INBOX"));
        List<Integer> uids = imap.uidSearch("ALL");
        eq("IMAP UID SEARCH", uids.toString(), "[101, 102]");

        List<Imap.Header> headers = imap.fetchHeaders(uids);
        eq("IMAP 抓头部条数", headers.size(), 2);
        if (!headers.isEmpty()) {
            eq("IMAP UID 解析", headers.get(0).uid, 101);
            ok("IMAP \\Seen 标记", headers.get(0).seen);
            eq("IMAP RFC822.SIZE", headers.get(0).size, 2048);
            Mime.Parsed hp = Mime.parse(headers.get(0).rawHeaders);
            eq("IMAP 头部主题", hp.subject, "你好，测试邮件");
        }

        byte[] raw = imap.fetchRaw(101);
        ok("IMAP 抓整封", raw.length > 100);
        Mime.Parsed mp = Mime.parse(raw);
        eq("IMAP 整封主题", mp.subject, "你好，测试邮件");
        contains("IMAP 整封正文", mp.text, "你好，这是正文。");

        imap.storeFlag(101, "\\Flagged", true);
        ok("IMAP 打星标", true);
        ok("IMAP 复制到文件夹", imap.copyTo(101, "Trash"));
        ok("IMAP APPEND", imap.append("&XfJT0ZAB-", sampleMessage().getBytes(StandardCharsets.UTF_8), true));
        ok("IMAP APPEND 内容", server.appended != null
                && server.appended.length == sampleMessage().getBytes(StandardCharsets.UTF_8).length);
        imap.deleteUid(101);
        ok("UID MOVE 批量搬进回收站", imap.moveUids(Arrays.asList(201, 202, 203), "Trash"));
        ok("MOVE 命令带上了三个 uid 和目标文件夹",
                !server.moved.isEmpty() && server.moved.get(0).contains("201,202,203")
                        && server.moved.get(0).contains("Trash"));
        ok("批量删除（STORE \\Deleted + EXPUNGE）", imap.deleteUids(Arrays.asList(301, 302)));
        imap.logout();
        ok("IMAP 假服务器无异常", server.error == null);
    }

    // ------------------------------------------------------------ 假 SMTP 服务器
    private static class FakeSmtp implements Runnable {
        final ServerSocket server;
        volatile byte[] data;
        volatile String error;
        final List<String> commands = Collections.synchronizedList(new ArrayList<String>());

        FakeSmtp() throws IOException {
            server = new ServerSocket(0);
        }

        int port() {
            return server.getLocalPort();
        }

        @Override
        public void run() {
            try (Socket s = server.accept()) {
                InputStream in = new BufferedInputStream(s.getInputStream());
                OutputStream out = s.getOutputStream();
                write(out, "220 fake ESMTP KikiMail\r\n");
                while (true) {
                    String line = readLine(in);
                    if (line == null) break;
                    commands.add(line);
                    String upper = line.toUpperCase(Locale.US);
                    if (upper.startsWith("EHLO") || upper.startsWith("HELO")) {
                        write(out, "250-fake greets you\r\n250-AUTH LOGIN PLAIN\r\n250 8BITMIME\r\n");
                    } else if (upper.startsWith("AUTH LOGIN")) {
                        write(out, "334 VXNlcm5hbWU6\r\n");
                        commands.add("__user=" + readLine(in));
                        write(out, "334 UGFzc3dvcmQ6\r\n");
                        commands.add("__pass=" + readLine(in));
                        write(out, "235 Authentication succeeded\r\n");
                    } else if (upper.startsWith("MAIL FROM")) {
                        write(out, "250 OK\r\n");
                    } else if (upper.startsWith("RCPT TO")) {
                        write(out, "250 OK\r\n");
                    } else if (upper.equals("DATA")) {
                        write(out, "354 End data with <CR><LF>.<CR><LF>\r\n");
                        ByteArrayOutputStream buf = new ByteArrayOutputStream();
                        int b;
                        while ((b = in.read()) != -1) {
                            buf.write(b);
                            byte[] arr = buf.toByteArray();
                            int n = arr.length;
                            if (n >= 5 && arr[n - 5] == '\r' && arr[n - 4] == '\n' && arr[n - 3] == '.'
                                    && arr[n - 2] == '\r' && arr[n - 1] == '\n') {
                                data = java.util.Arrays.copyOf(arr, n - 5);
                                break;
                            }
                        }
                        write(out, "250 OK queued\r\n");
                    } else if (upper.startsWith("QUIT")) {
                        write(out, "221 Bye\r\n");
                        break;
                    } else {
                        write(out, "500 unknown\r\n");
                    }
                }
            } catch (Exception e) {
                error = e.toString();
            }
        }

        private static void write(OutputStream out, String text) throws IOException {
            out.write(text.getBytes(StandardCharsets.UTF_8));
            out.flush();
        }
    }

    private static void smtpTests() throws Exception {
        FakeSmtp server = new FakeSmtp();
        Thread t = new Thread(server);
        t.setDaemon(true);
        t.start();

        Smtp smtp = new Smtp();
        smtp.connectPlainForTest("127.0.0.1", server.port(), 5000);
        smtp.login("me@example.com", "授权码");
        ok("SMTP AUTH LOGIN 成功", true);

        Smtp.Message m = new Smtp.Message();
        m.from = "me@example.com";
        m.fromName = "我";
        m.to = Collections.singletonList("zhangsan@example.com");
        m.cc = Collections.singletonList("cc@example.com");
        m.subject = "你好，测试发送";
        m.text = "第一行\n.开头的行\n第三行";
        m.html = "<div>第一行<br>.开头的行<br>第三行</div>";
        byte[] raw = Smtp.buildRaw(m);
        String text = new String(raw, StandardCharsets.UTF_8);
        contains("主题按 RFC2047 编码", text, "Subject: =?UTF-8?B?");
        contains("multipart/alternative", text, "multipart/alternative");
        contains("Message-ID", text, "Message-ID: <");

        smtp.sendRaw(m.from, m.to, raw);
        ok("SMTP 服务端无异常", server.error == null);
        ok("SMTP 收到 DATA", server.data != null && server.data.length > 100);
        if (server.data != null) {
            String got = new String(server.data, StandardCharsets.UTF_8);
            Mime.Parsed parsed = Mime.parse(server.data);
            eq("服务器收到的主题", parsed.subject, "你好，测试发送");
            contains("服务器收到的正文", parsed.text, "第一行");
            contains("服务器收到的 HTML", parsed.html, "<div>");
        }

        // 行首的点必须转义成两个点，否则服务器会提前结束 DATA
        smtp.sendRaw(m.from, m.to, "Subject: dot\r\n\r\n.dot 开头的行\r\n普通行\r\n"
                .getBytes(StandardCharsets.UTF_8));
        ok("DATA 行首点已转义", server.data != null
                && new String(server.data, StandardCharsets.UTF_8).contains("\r\n..dot 开头的行"));
        smtp.quit();
        boolean sawAuth = false;
        for (String c : server.commands) if (c.startsWith("__user=")) sawAuth = true;
        ok("AUTH 用户名已发送", sawAuth);
    }

    // ------------------------------------------------------------ OAuth / XOAUTH2
    private static class FakeImapOauth implements Runnable {
        final ServerSocket server;
        volatile String seenAuth;
        volatile String error;

        FakeImapOauth() throws IOException {
            server = new ServerSocket(0);
        }

        int port() {
            return server.getLocalPort();
        }

        @Override
        public void run() {
            try (Socket s = server.accept()) {
                InputStream in = new BufferedInputStream(s.getInputStream());
                OutputStream out = s.getOutputStream();
                out.write("* OK [CAPABILITY IMAP4rev1 AUTH=XOAUTH2] fake ready\r\n"
                        .getBytes(StandardCharsets.UTF_8));
                out.flush();
                while (true) {
                    String line = readLine(in);
                    if (line == null) break;
                    int sp = line.indexOf(' ');
                    String tag = sp < 0 ? line : line.substring(0, sp);
                    String cmd = sp < 0 ? "" : line.substring(sp + 1);
                    String upper = cmd.toUpperCase(Locale.US);
                    if (upper.startsWith("AUTHENTICATE")) {
                        seenAuth = cmd;
                        out.write((tag + " OK AUTHENTICATE completed\r\n").getBytes(StandardCharsets.UTF_8));
                        out.flush();
                    } else if (upper.startsWith("ID")) {
                        out.write(("* ID (\"name\" \"fake\")\r\n" + tag + " OK ID completed\r\n")
                                .getBytes(StandardCharsets.UTF_8));
                        out.flush();
                    } else if (upper.startsWith("LOGOUT")) {
                        out.write(("* BYE bye\r\n" + tag + " OK LOGOUT completed\r\n")
                                .getBytes(StandardCharsets.UTF_8));
                        out.flush();
                        break;
                    } else {
                        out.write((tag + " OK done\r\n").getBytes(StandardCharsets.UTF_8));
                        out.flush();
                    }
                }
            } catch (Exception e) {
                error = e.toString();
            }
        }
    }

    private static class FakeSmtpOauth implements Runnable {
        final ServerSocket server;
        volatile String seenAuth;
        volatile String error;

        FakeSmtpOauth() throws IOException {
            server = new ServerSocket(0);
        }

        int port() {
            return server.getLocalPort();
        }

        @Override
        public void run() {
            try (Socket s = server.accept()) {
                InputStream in = new BufferedInputStream(s.getInputStream());
                OutputStream out = s.getOutputStream();
                out.write("220 fake ESMTP\r\n".getBytes(StandardCharsets.UTF_8));
                out.flush();
                while (true) {
                    String line = readLine(in);
                    if (line == null) break;
                    String upper = line.toUpperCase(Locale.US);
                    if (upper.startsWith("EHLO") || upper.startsWith("HELO")) {
                        out.write("250-fake greets you\r\n250-AUTH XOAUTH2\r\n250 8BITMIME\r\n"
                                .getBytes(StandardCharsets.UTF_8));
                    } else if (upper.startsWith("AUTH XOAUTH2")) {
                        seenAuth = line;
                        out.write("235 Authentication succeeded\r\n".getBytes(StandardCharsets.UTF_8));
                    } else if (upper.startsWith("AUTH LOGIN")) {
                        out.write("535 bad credentials\r\n".getBytes(StandardCharsets.UTF_8));
                    } else if (upper.startsWith("QUIT")) {
                        out.write("221 Bye\r\n".getBytes(StandardCharsets.UTF_8));
                        out.flush();
                        break;
                    } else {
                        out.write("250 OK\r\n".getBytes(StandardCharsets.UTF_8));
                    }
                    out.flush();
                }
            } catch (Exception e) {
                error = e.toString();
            }
        }
    }

    private static void oauthTests() throws Exception {
        System.out.println("▶ 授权登录（OAuth2）");

        eq("识别 gmail", OAuthCore.providerForEmail("a@gmail.com"), "google");
        eq("识别 googlemail", OAuthCore.providerForEmail("a@googlemail.com"), "google");
        eq("识别 live", OAuthCore.providerForEmail("a@live.com"), "microsoft");
        eq("识别 outlook", OAuthCore.providerForEmail("a@outlook.com"), "microsoft");
        eq("识别 hotmail", OAuthCore.providerForEmail("a@hotmail.com"), "microsoft");
        eq("识别 msn", OAuthCore.providerForEmail("a@msn.com"), "microsoft");
        eq("QQ 不走授权", OAuthCore.providerForEmail("a@qq.com"), "");
        eq("识别忽略大小写", OAuthCore.providerForEmail(" A@GMAIL.COM "), "google");
        ok("isOAuthEmail", OAuthCore.isOAuthEmail("a@live.com") && !OAuthCore.isOAuthEmail("a@163.com"));

        String verifier = OAuthCore.verifier();
        ok("verifier 足够长", verifier.length() >= 43);
        ok("verifier 只用 urlsafe 字符", verifier.matches("[A-Za-z0-9_-]+"));
        ok("两次 verifier 不同", !OAuthCore.verifier().equals(OAuthCore.verifier()));
        java.security.MessageDigest md = java.security.MessageDigest.getInstance("SHA-256");
        String want = Base64.getUrlEncoder().withoutPadding()
                .encodeToString(md.digest(verifier.getBytes(StandardCharsets.US_ASCII)));
        eq("challenge 是 S256", OAuthCore.challenge(verifier), want);

        String url = OAuthCore.authUrl("google", "cid.apps.googleusercontent.com",
                "http://127.0.0.1:8123/callback", "st4te", "ch4llenge");
        contains("Google 授权端点", url, "https://accounts.google.com/o/oauth2/v2/auth?");
        java.util.Map<String, String> q = OAuthCore.parseQuery(url.substring(url.indexOf('?') + 1));
        eq("带 response_type=code", q.get("response_type"), "code");
        eq("带 PKCE S256", q.get("code_challenge_method"), "S256");
        eq("带 challenge", q.get("code_challenge"), "ch4llenge");
        eq("带 state", q.get("state"), "st4te");
        eq("带回环 redirect_uri", q.get("redirect_uri"), "http://127.0.0.1:8123/callback");
        eq("Google 带 offline", q.get("access_type"), "offline");
        contains("Google scope 含 mail", q.get("scope"), "https://mail.google.com/");

        String msUrl = OAuthCore.authUrl("microsoft", "cid-ms",
                "http://127.0.0.1:9000/callback", "s", "c");
        contains("微软走 common 端点", msUrl, "login.microsoftonline.com/common");
        java.util.Map<String, String> mq = OAuthCore.parseQuery(msUrl.substring(msUrl.indexOf('?') + 1));
        contains("微软 scope 含 offline_access", mq.get("scope"), "offline_access");
        contains("微软 scope 含 IMAP", mq.get("scope"), "IMAP.AccessAsUser.All");
        contains("微软 scope 含 SMTP", mq.get("scope"), "SMTP.Send");

        java.util.Map<String, String> cb = OAuthCore.parseQuery("?code=abc&state=xyz");
        eq("解析回调 code", cb.get("code"), "abc");
        eq("解析回调 state", cb.get("state"), "xyz");
        eq("解析回调 error", OAuthCore.parseQuery("error=access_denied").get("error"), "access_denied");
        eq("回调值会解码", OAuthCore.parseQuery("code=a%20b").get("code"), "a b");

        String[] target = OAuthCore.requestTarget("GET /callback?code=abc&state=xyz HTTP/1.1");
        eq("请求行路径", target[0], "/callback");
        eq("请求行 query", target[1], "code=abc&state=xyz");
        eq("路径尾斜杠归一", OAuthCore.requestTarget("GET /callback/?code=1 HTTP/1.1")[0], "/callback");
        eq("非回调路径", OAuthCore.requestTarget("GET /favicon.ico HTTP/1.1")[0], "/favicon.ico");

        String blob = OAuthCore.xoauth2("a@live.com", "TOKEN");
        eq("XOAUTH2 串格式", blob, "user=a@live.com\u0001auth=Bearer TOKEN\u0001\u0001");
        eq("XOAUTH2 base64 可逆", new String(Base64.getDecoder().decode(
                OAuthCore.xoauth2Base64("a@live.com", "TOKEN")), StandardCharsets.UTF_8), blob);

        java.util.Map<String, String> tp = OAuthCore.tokenPayload("cid", "sec", "code1",
                "http://127.0.0.1:1/callback", "ver");
        eq("换票 grant_type", tp.get("grant_type"), "authorization_code");
        eq("换票带 verifier", tp.get("code_verifier"), "ver");
        eq("换票带 secret", tp.get("client_secret"), "sec");
        java.util.Map<String, String> tp2 = OAuthCore.tokenPayload("cid", "", "code1",
                "http://127.0.0.1:1/callback", "ver");
        ok("公共客户端不带 secret", !tp2.containsKey("client_secret"));

        java.util.Map<String, String> rp = OAuthCore.refreshPayload("microsoft", "cid", "", "rt");
        eq("刷新 grant_type", rp.get("grant_type"), "refresh_token");
        eq("刷新带 refresh_token", rp.get("refresh_token"), "rt");
        contains("微软刷新带 scope", rp.get("scope"), "offline_access");
        ok("Google 刷新不带 scope", !OAuthCore.refreshPayload("google", "cid", "s", "rt").containsKey("scope"));

        String form = OAuthCore.formEncode(tp);
        contains("表单编码 client_id", form, "client_id=cid");
        contains("表单编码 code", form, "code=code1");

        // IMAP：AUTHENTICATE XOAUTH2 走假服务器
        FakeImapOauth imapServer = new FakeImapOauth();
        Thread it = new Thread(imapServer);
        it.setDaemon(true);
        it.start();
        Imap imap = new Imap();
        imap.connectPlainForTest("127.0.0.1", imapServer.port(), 5000);
        Imap.Reply auth = imap.authXoauth2("a@live.com", "AT-9");
        ok("IMAP XOAUTH2 登录", auth.ok);
        contains("IMAP 发出 AUTHENTICATE", imapServer.seenAuth, "AUTHENTICATE XOAUTH2 ");
        String sent = imapServer.seenAuth == null ? ""
                : imapServer.seenAuth.substring(imapServer.seenAuth.indexOf("XOAUTH2 ") + "XOAUTH2 ".length()).trim();
        eq("IMAP 初始响应是 XOAUTH2 串", new String(Base64.getDecoder().decode(sent), StandardCharsets.UTF_8),
                OAuthCore.xoauth2("a@live.com", "AT-9"));
        imap.logout();
        ok("IMAP 授权连接无异常", imapServer.error == null);

        // SMTP：AUTH XOAUTH2 走假服务器
        FakeSmtpOauth smtpServer = new FakeSmtpOauth();
        Thread st = new Thread(smtpServer);
        st.setDaemon(true);
        st.start();
        Smtp smtp = new Smtp();
        smtp.connectPlainForTest("127.0.0.1", smtpServer.port(), 5000);
        smtp.authXoauth2("a@live.com", "AT-9");
        ok("SMTP AUTH XOAUTH2 成功", true);
        contains("SMTP 发出 AUTH XOAUTH2", smtpServer.seenAuth, "AUTH XOAUTH2 ");
        smtp.quit();
        ok("SMTP 授权连接无异常", smtpServer.error == null);

        // 服务器拒绝时别吞掉
        FakeSmtpOauth denyServer = new FakeSmtpOauth();
        Thread dt = new Thread(denyServer);
        dt.setDaemon(true);
        dt.start();
        Smtp deny = new Smtp();
        deny.connectPlainForTest("127.0.0.1", denyServer.port(), 5000);
        String message = "";
        try {
            deny.login("a@live.com", "wrong");
        } catch (IOException e) {
            message = String.valueOf(e.getMessage());
        }
        contains("AUTH 失败提示授权登录", message, "授权登录");
        deny.quit();
    }
}
