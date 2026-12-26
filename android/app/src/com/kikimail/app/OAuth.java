package com.kikimail.app;

import android.content.Context;
import android.content.SharedPreferences;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.Base64;
import java.util.HashMap;
import java.util.Locale;
import java.util.Map;

/**
 * OAuth2 授权登录的 Android 部分：客户端 ID 存取、换票/刷新、令牌加密落库、回环回调服务。
 * 与桌面端同一套思路：系统浏览器 + http://127.0.0.1:随机端口/callback，PKCE(S256) 全程使用。
 * 协议细节（URL、PKCE、回调解析、XOAUTH2 串）在 OAuthCore，便于自测。
 */
public class OAuth {

    private static final String PREFS = "oauth_clients";
    private static final int TIMEOUT_MS = 300000;

    public static final String GOOGLE = OAuthCore.GOOGLE;
    public static final String MICROSOFT = OAuthCore.MICROSOFT;

    public static String providerForEmail(String email) {
        return OAuthCore.providerForEmail(email);
    }

    public static String labelOf(String provider) {
        return OAuthCore.labelOf(provider);
    }

    // ------------------------------------------------------------ 客户端配置（本机）
    private static SharedPreferences prefs(Context context) {
        return context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    public static String clientId(Context context, String provider) {
        return prefs(context).getString(provider + "_id", "");
    }

    public static String clientSecret(Context context, String provider) {
        return prefs(context).getString(provider + "_secret", "");
    }

    public static void setClient(Context context, String provider, String id, String secret) {
        prefs(context).edit()
                .putString(provider + "_id", id == null ? "" : id.trim())
                .putString(provider + "_secret", secret == null ? "" : secret.trim())
                .apply();
    }

    public static boolean configured(Context context, String provider) {
        return !clientId(context, provider).isEmpty();
    }

    // ------------------------------------------------------------ 换票 / 刷新
    public static JSONObject postForm(String url, Map<String, String> data) throws IOException {
        byte[] body = OAuthCore.formEncode(data).getBytes(StandardCharsets.UTF_8);
        HttpURLConnection conn = (HttpURLConnection) new URL(url).openConnection();
        conn.setRequestMethod("POST");
        conn.setConnectTimeout(20000);
        conn.setReadTimeout(45000);
        conn.setDoOutput(true);
        conn.setRequestProperty("Content-Type", "application/x-www-form-urlencoded");
        conn.setRequestProperty("Accept", "application/json");
        try (OutputStream out = conn.getOutputStream()) {
            out.write(body);
        }
        int code = conn.getResponseCode();
        InputStream stream = code >= 400 ? conn.getErrorStream() : conn.getInputStream();
        String text = stream == null ? "" : readAll(stream);
        JSONObject json;
        try {
            json = new JSONObject(text.isEmpty() ? "{}" : text);
        } catch (org.json.JSONException e) {
            throw new IOException("授权服务器返回了无法解析的内容");
        }
        if (code >= 400) {
            String detail = json.optString("error_description", json.optString("error", "未知错误"));
            throw new IOException("授权服务器返回 " + code + "：" + detail);
        }
        return json;
    }

    /** 只读 id_token 的 payload 取邮箱，不验签（仅用于显示与比对）。 */
    public static String emailOf(JSONObject token) {
        String idToken = token.optString("id_token", "");
        if (idToken.isEmpty()) return token.optString("email", "");
        try {
            String[] parts = idToken.split("\\.");
            if (parts.length < 2) return "";
            String payload = new String(Base64.getUrlDecoder().decode(parts[1]), StandardCharsets.UTF_8);
            JSONObject json = new JSONObject(payload);
            String email = json.optString("email", "");
            if (email.isEmpty()) email = json.optString("preferred_username", "");
            return email;
        } catch (Exception e) {
            return "";
        }
    }

    // ------------------------------------------------------------ 令牌落库
    public static String storeToken(Context context, JSONObject token) {
        try {
            JSONObject blob = new JSONObject();
            blob.put("refresh_token", token.optString("refresh_token", ""));
            blob.put("email", emailOf(token));
            blob.put("obtained", System.currentTimeMillis() / 1000);
            return Crypto.encrypt(context, blob.toString());
        } catch (Exception e) {
            return "";
        }
    }

    public static JSONObject loadToken(Context context, String oauthSecret) {
        String raw = Crypto.decrypt(context, oauthSecret == null ? "" : oauthSecret);
        if (raw.isEmpty()) return null;
        try {
            return new JSONObject(raw);
        } catch (Exception e) {
            return null;
        }
    }

    private static final Map<String, String[]> CACHE = new HashMap<>();

    /** 取可用 access_token（提前 2 分钟刷新）。没授权过 / 客户端 ID 缺失都抛 IOException。 */
    public static String accessToken(Context context, Db.Account account) throws IOException {
        if (account == null) throw new IOException("账户不存在");
        String provider = account.oauth == null ? "" : account.oauth.trim();
        if (provider.isEmpty()) return "";
        if (!OAuthCore.supports(provider)) throw new IOException("未知的授权服务商：" + provider);
        String key = provider + "|" + (account.email == null ? "" : account.email.toLowerCase(Locale.US));
        long now = System.currentTimeMillis() / 1000;
        String[] hit = CACHE.get(key);
        if (hit != null && Long.parseLong(hit[1]) - 120 > now) return hit[0];

        JSONObject info = loadToken(context, account.oauthSecret);
        String refresh = info == null ? "" : info.optString("refresh_token", "");
        if (refresh.isEmpty()) throw new IOException("这个账户还没有完成授权，请到账户设置里点「授权登录」");
        String clientId = clientId(context, provider);
        if (clientId.isEmpty()) throw new IOException("还没有配置 OAuth 客户端 ID，请到「授权设置」里填写");
        JSONObject token;
        try {
            token = postForm(OAuthCore.provider(provider).tokenUrl,
                    OAuthCore.refreshPayload(provider, clientId, clientSecret(context, provider), refresh));
        } catch (IOException e) {
            String text = String.valueOf(e.getMessage());
            if (text.contains("invalid_grant")) {
                throw new IOException("授权已过期或被撤销，请到账户设置里重新点「授权登录」");
            }
            throw e;
        }
        String access = token.optString("access_token", "");
        if (access.isEmpty()) throw new IOException("刷新令牌失败");
        long expires = now + token.optLong("expires_in", 3600);
        CACHE.put(key, new String[]{access, String.valueOf(expires)});
        return access;
    }

    public static void forget(String email) {
        if (email == null || email.isEmpty()) {
            CACHE.clear();
            return;
        }
        CACHE.remove(GOOGLE + "|" + email.toLowerCase(Locale.US));
        CACHE.remove(MICROSOFT + "|" + email.toLowerCase(Locale.US));
    }

    // ------------------------------------------------------------ 授权流程
    /** 一次授权：start() 拿浏览器地址，await() 阻塞等回调并换票。 */
    public static class Flow {
        public final String provider;
        public final String clientId;
        public final String clientSecret;
        public String verifier = "";
        public String state = "";
        public String redirectUri = "";
        public String authUrl = "";
        private ServerSocket server;
        private volatile Map<String, String> callback;
        private Thread thread;

        public Flow(String provider, String clientId, String clientSecret) throws IOException {
            if (!OAuthCore.supports(provider)) throw new IOException("不支持的授权服务商：" + provider);
            if (clientId == null || clientId.isEmpty()) throw new IOException("还没有配置 OAuth 客户端 ID");
            this.provider = provider;
            this.clientId = clientId;
            this.clientSecret = clientSecret == null ? "" : clientSecret;
            this.verifier = OAuthCore.verifier();
            this.state = OAuthCore.state();
            this.server = new ServerSocket();
            this.server.setReuseAddress(true);
            this.server.bind(new InetSocketAddress(InetAddress.getByName("127.0.0.1"), 0));
            this.redirectUri = "http://127.0.0.1:" + server.getLocalPort() + "/callback";
            this.authUrl = OAuthCore.authUrl(provider, clientId, redirectUri, state,
                    OAuthCore.challenge(verifier));
        }

        public String start() {
            thread = new Thread(this::serve, "kikimail-oauth");
            thread.setDaemon(true);
            thread.start();
            return authUrl;
        }

        private void serve() {
            try {
                if (server != null) server.setSoTimeout(1000);
            } catch (IOException ignored) {
            }
            long deadline = System.currentTimeMillis() + TIMEOUT_MS;
            while (callback == null && System.currentTimeMillis() < deadline) {
                Socket socket = null;
                try {
                    ServerSocket srv = server;
                    if (srv == null) break;
                    socket = srv.accept();
                    handle(socket);
                } catch (java.net.SocketTimeoutException ignored) {
                    // 继续等
                } catch (IOException e) {
                    break;
                } finally {
                    if (socket != null) {
                        try {
                            socket.close();
                        } catch (IOException ignored) {
                        }
                    }
                }
            }
            close();
        }

        private void handle(Socket socket) {
            try {
                InputStream in = socket.getInputStream();
                String target = readRequestLine(in);
                String[] parts = OAuthCore.requestTarget(target);
                boolean okPath = "/callback".equals(parts[0]);
                Map<String, String> params = OAuthCore.parseQuery(parts[1]);
                String body = okPath
                        ? "<!doctype html><meta charset='utf-8'><title>KikiMail 授权完成</title>"
                        + "<div style='font:16px/1.7 system-ui;margin:14vh auto;max-width:520px;text-align:center'>"
                        + "<h2 style='color:#2f6fed'>授权成功</h2><p>可以关掉这个页面，回到 KikiMail 继续。</p></div>"
                        : "not found";
                byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
                OutputStream out = socket.getOutputStream();
                out.write(("HTTP/1.1 " + (okPath ? "200 OK" : "404 Not Found") + "\r\n"
                        + "Content-Type: text/html; charset=utf-8\r\n"
                        + "Content-Length: " + bytes.length + "\r\n"
                        + "Connection: close\r\n\r\n").getBytes(StandardCharsets.UTF_8));
                out.write(bytes);
                out.flush();
                if (okPath) callback = params;
            } catch (IOException ignored) {
            }
        }

        /** 等授权结果并换票；返回 JSON（带 refresh_token / id_token / access_token）。 */
        public JSONObject await() throws IOException {
            long deadline = System.currentTimeMillis() + TIMEOUT_MS;
            while (callback == null) {
                if (System.currentTimeMillis() > deadline) {
                    close();
                    throw new IOException("等待授权超时，请重新点「授权登录」");
                }
                if (thread == null) throw new IOException("授权流程还没有启动");
                try {
                    Thread.sleep(150);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    throw new IOException("授权被取消");
                }
            }
            close();
            Map<String, String> params = callback;
            String error = params.get("error");
            if (error != null && !error.isEmpty()) {
                String detail = params.get("error_description");
                throw new IOException(detail != null && !detail.isEmpty() ? detail : error);
            }
            String gotState = params.get("state");
            if (gotState != null && !gotState.isEmpty() && !gotState.equals(state)) {
                throw new IOException("回调状态不匹配，请重试");
            }
            String code = params.get("code");
            if (code == null || code.isEmpty()) throw new IOException("回调里没有授权码");
            return postForm(OAuthCore.provider(provider).tokenUrl,
                    OAuthCore.tokenPayload(clientId, clientSecret, code, redirectUri, verifier));
        }

        /** 仅供自测：直接塞一个回调串。 */
        public void feed(String query) {
            callback = OAuthCore.parseQuery(query);
        }

        public int port() {
            return server == null ? 0 : server.getLocalPort();
        }

        public void close() {
            ServerSocket srv = server;
            server = null;
            if (srv != null) {
                try {
                    srv.close();
                } catch (IOException ignored) {
                }
            }
        }
    }

    // ------------------------------------------------------------ 工具
    private static String readRequestLine(InputStream in) throws IOException {
        ByteArrayOutputStream buf = new ByteArrayOutputStream();
        int c;
        while ((c = in.read()) != -1) {
            if (c == '\n') break;
            if (c != '\r') buf.write(c);
            if (buf.size() > 8192) break;
        }
        if (buf.size() == 0) return null;
        return new String(buf.toByteArray(), StandardCharsets.UTF_8);
    }

    private static String readAll(InputStream in) throws IOException {
        ByteArrayOutputStream buf = new ByteArrayOutputStream();
        byte[] chunk = new byte[4096];
        int n;
        while ((n = in.read(chunk)) > 0) buf.write(chunk, 0, n);
        return new String(buf.toByteArray(), StandardCharsets.UTF_8);
    }
}
