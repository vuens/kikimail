package com.kikimail.app;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Base64;
import java.util.Date;
import java.util.List;
import java.util.Locale;
import java.util.UUID;

import javax.net.ssl.SSLParameters;
import javax.net.ssl.SSLSocket;
import javax.net.ssl.SSLSocketFactory;

/** 极简 SMTP 客户端：AUTH LOGIN + DATA，支持 465 SSL 与 587 STARTTLS。 */
public class Smtp {

    public static class Message {
        public String from = "";
        public String fromName = "";
        public List<String> to = new ArrayList<>();
        public List<String> cc = new ArrayList<>();
        public String subject = "";
        public String text = "";
        public String html = "";
    }

    private Socket socket;
    private InputStream in;
    private OutputStream out;

    public void connect(String host, int port, boolean starttls, int timeoutMs) throws IOException {
        Socket plain = new Socket();
        plain.connect(new InetSocketAddress(host, port), timeoutMs);
        plain.setSoTimeout(timeoutMs);
        if (starttls) {
            socket = plain;
            in = socket.getInputStream();
            out = socket.getOutputStream();
            expect(220);
            command("EHLO kikimail");
            expect(250);
            command("STARTTLS");
            expect(220);
            SSLSocketFactory f = (SSLSocketFactory) SSLSocketFactory.getDefault();
            SSLSocket ssl = (SSLSocket) f.createSocket(socket, host, port, true);
            SSLParameters params = ssl.getSSLParameters();
            params.setEndpointIdentificationAlgorithm("HTTPS");
            ssl.setSSLParameters(params);
            ssl.startHandshake();
            socket = ssl;
            in = socket.getInputStream();
            out = socket.getOutputStream();
            command("EHLO kikimail");
            expect(250);
        } else {
            SSLSocketFactory f = (SSLSocketFactory) SSLSocketFactory.getDefault();
            SSLSocket ssl = (SSLSocket) f.createSocket(plain, host, port, true);
            SSLParameters params = ssl.getSSLParameters();
            params.setEndpointIdentificationAlgorithm("HTTPS");
            ssl.setSSLParameters(params);
            ssl.startHandshake();
            socket = ssl;
            in = socket.getInputStream();
            out = socket.getOutputStream();
            expect(220);
            command("EHLO kikimail");
            expect(250);
        }
    }

    /** 仅供本地协议自测：明文连接，不做 TLS/STARTTLS。 */
    void connectPlainForTest(String host, int port, int timeoutMs) throws IOException {
        Socket plain = new Socket();
        plain.connect(new InetSocketAddress(host, port), timeoutMs);
        plain.setSoTimeout(timeoutMs);
        socket = plain;
        in = socket.getInputStream();
        out = socket.getOutputStream();
        expect(220);
        command("EHLO kikimail");
        expect(250);
    }

    public void login(String user, String password) throws IOException {
        command("AUTH LOGIN");
        expect(334);
        command(Base64.getEncoder().encodeToString(user.getBytes(StandardCharsets.UTF_8)));
        expect(334);
        command(Base64.getEncoder().encodeToString(password.getBytes(StandardCharsets.UTF_8)));
        expect(235);
    }

    /** 授权登录：AUTH XOAUTH2 <base64>。 */
    public void authXoauth2(String user, String token) throws IOException {
        command("AUTH XOAUTH2 " + OAuthCore.xoauth2Base64(user, token));
        expect(235);
    }

    public void sendRaw(String from, List<String> recipients, byte[] raw) throws IOException {
        command("MAIL FROM:<" + from + ">");
        expect(250);
        for (String rcpt : recipients) {
            command("RCPT TO:<" + rcpt + ">");
            expect(250);
        }
        command("DATA");
        expect(354);
        byte[] stuffed = dotStuff(raw);
        out.write(stuffed);
        if (raw.length < 2 || raw[raw.length - 2] != '\r' || raw[raw.length - 1] != '\n') {
            out.write("\r\n".getBytes(StandardCharsets.UTF_8));
        }
        out.write(".\r\n".getBytes(StandardCharsets.UTF_8));
        out.flush();
        expect(250);
    }

    /** 行首的点要写成两个点，否则服务器会当成结束标记。 */
    private static byte[] dotStuff(byte[] raw) {
        ByteArrayOutputStream buf = new ByteArrayOutputStream(raw.length + 16);
        boolean lineStart = true;
        for (byte b : raw) {
            if (lineStart && b == '.') buf.write('.');
            buf.write(b);
            lineStart = b == '\n';
        }
        return buf.toByteArray();
    }

    public void quit() {
        try {
            command("QUIT");
        } catch (IOException ignored) {
        }
        try {
            if (socket != null) socket.close();
        } catch (IOException ignored) {
        }
    }

    // ------------------------------------------------------------ 协议底层
    private void command(String line) throws IOException {
        out.write((line + "\r\n").getBytes(StandardCharsets.UTF_8));
        out.flush();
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
        return new String(buf.toByteArray(), StandardCharsets.UTF_8);
    }

    private void expect(int code) throws IOException {
        String line = readLine();
        if (line == null) throw new IOException("SMTP 连接被关闭");
        List<String> all = new ArrayList<>();
        all.add(line);
        while (line.length() > 3 && line.charAt(3) == '-') {
            line = readLine();
            if (line == null) break;
            all.add(line);
        }
        String first = all.get(0);
        int got;
        try {
            got = Integer.parseInt(first.substring(0, 3));
        } catch (Exception e) {
            throw new IOException("SMTP 响应异常：" + first);
        }
        if (got != code) {
            String joined = String.join(" ", all);
            if (got == 535 || got == 534 || got == 530) {
                throw new IOException("SMTP 认证失败：Outlook 请用「授权登录」，Gmail 用应用专用密码。" + joined);
            }
            throw new IOException("SMTP 错误 " + got + "：" + joined);
        }
    }

    // ------------------------------------------------------------ 组装信件
    public static byte[] buildRaw(Message m) {
        String boundary = "kiki-" + UUID.randomUUID().toString().replace("-", "");
        StringBuilder sb = new StringBuilder();
        sb.append("From: ").append(encodeAddress(m.fromName, m.from)).append("\r\n");
        sb.append("To: ").append(String.join(", ", m.to)).append("\r\n");
        if (!m.cc.isEmpty()) sb.append("Cc: ").append(String.join(", ", m.cc)).append("\r\n");
        sb.append("Subject: ").append(encodeHeader(m.subject)).append("\r\n");
        sb.append("Date: ").append(new SimpleDateFormat("EEE, d MMM yyyy HH:mm:ss Z", Locale.US)
                .format(new Date())).append("\r\n");
        sb.append("Message-ID: <").append(UUID.randomUUID().toString())
                .append("@").append(m.from.contains("@") ? m.from.split("@")[1] : "kikimail").append(">\r\n");
        sb.append("MIME-Version: 1.0\r\n");
        sb.append("Content-Type: multipart/alternative; boundary=\"").append(boundary).append("\"\r\n");
        sb.append("\r\n");
        sb.append("--").append(boundary).append("\r\n");
        sb.append("Content-Type: text/plain; charset=UTF-8\r\n");
        sb.append("Content-Transfer-Encoding: base64\r\n\r\n");
        sb.append(wrap(Base64.getEncoder().encodeToString(
                (m.text == null ? "" : m.text).getBytes(StandardCharsets.UTF_8)))).append("\r\n");
        sb.append("--").append(boundary).append("\r\n");
        sb.append("Content-Type: text/html; charset=UTF-8\r\n");
        sb.append("Content-Transfer-Encoding: base64\r\n\r\n");
        String html = m.html == null || m.html.isEmpty()
                ? "<div>" + escape(m.text == null ? "" : m.text).replace("\n", "<br>") + "</div>"
                : m.html;
        sb.append(wrap(Base64.getEncoder().encodeToString(html.getBytes(StandardCharsets.UTF_8)))).append("\r\n");
        sb.append("--").append(boundary).append("--\r\n");
        return sb.toString().getBytes(StandardCharsets.UTF_8);
    }

    public static String encodeHeader(String value) {
        if (value == null) return "";
        boolean ascii = true;
        for (int i = 0; i < value.length(); i++) {
            if (value.charAt(i) > 127) {
                ascii = false;
                break;
            }
        }
        if (ascii) return value;
        return "=?UTF-8?B?" + Base64.getEncoder().encodeToString(value.getBytes(StandardCharsets.UTF_8)) + "?=";
    }

    private static String encodeAddress(String name, String addr) {
        if (name == null || name.isEmpty()) return addr;
        return encodeHeader(name) + " <" + addr + ">";
    }

    private static String wrap(String base64) {
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < base64.length(); i += 76) {
            sb.append(base64, i, Math.min(base64.length(), i + 76)).append("\r\n");
        }
        return sb.toString().trim();
    }

    private static String escape(String text) {
        return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;");
    }
}
