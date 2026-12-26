package com.kikimail.app;

import java.net.URLDecoder;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.Base64;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;

/**
 * OAuth2 的纯 Java 部分（不依赖 Android）：服务商表、PKCE、授权 URL、回调解析、XOAUTH2 串。
 * 界面/网络那层在 OAuth.java，这样协议细节能脱离模拟器自测。
 */
public class OAuthCore {

    public static final String GOOGLE = "google";
    public static final String MICROSOFT = "microsoft";

    public static class Provider {
        public String id = "";
        public String label = "";
        public String authUrl = "";
        public String tokenUrl = "";
        public String scope = "";
        public String console = "";
        public String help = "";
        public boolean needSecret;
        public String[] domains = new String[0];
    }

    private static final Map<String, Provider> PROVIDERS = new LinkedHashMap<>();

    static {
        Provider google = new Provider();
        google.id = GOOGLE;
        google.label = "Google";
        google.authUrl = "https://accounts.google.com/o/oauth2/v2/auth";
        google.tokenUrl = "https://oauth2.googleapis.com/token";
        google.scope = "https://mail.google.com/ openid email";
        google.console = "https://console.cloud.google.com/apis/credentials";
        google.needSecret = true;
        google.domains = new String[]{"gmail.com", "googlemail.com"};
        google.help = "Google Cloud → 凭据 → 创建 OAuth 客户端 ID → 应用类型「桌面应用」；"
                + "同意屏幕填好并把邮箱加进测试用户。";
        PROVIDERS.put(GOOGLE, google);

        Provider ms = new Provider();
        ms.id = MICROSOFT;
        ms.label = "Microsoft";
        ms.authUrl = "https://login.microsoftonline.com/common/oauth2/v2.0/authorize";
        ms.tokenUrl = "https://login.microsoftonline.com/common/oauth2/v2.0/token";
        ms.scope = "offline_access openid email profile "
                + "https://outlook.office.com/IMAP.AccessAsUser.All "
                + "https://outlook.office.com/SMTP.Send";
        ms.console = "https://portal.azure.com/#blade/Microsoft_AAD_IAM/ActiveDirectoryMenuBlade/RegisteredApps";
        ms.needSecret = false;
        ms.domains = new String[]{"outlook.com", "live.com", "hotmail.com", "msn.com",
                "outlook.cn", "passport.com"};
        ms.help = "Azure → 应用注册 → 新注册 → 账户类型选「任何组织目录 + 个人账户」→ "
                + "重定向 URI 选「公共客户端/本机」填 http://127.0.0.1 → 打开「允许公共客户端流」。";
        PROVIDERS.put(MICROSOFT, ms);
    }

    public static Map<String, Provider> providers() {
        return PROVIDERS;
    }

    public static Provider provider(String id) {
        return PROVIDERS.get(id);
    }

    public static boolean supports(String id) {
        return PROVIDERS.containsKey(id);
    }

    public static String providerForEmail(String email) {
        if (email == null) return "";
        int at = email.lastIndexOf('@');
        if (at < 0) return "";
        String domain = email.substring(at + 1).trim().toLowerCase(Locale.US);
        for (Provider p : PROVIDERS.values()) {
            for (String d : p.domains) if (d.equals(domain)) return p.id;
        }
        return "";
    }

    public static boolean isOAuthEmail(String email) {
        return !providerForEmail(email).isEmpty();
    }

    public static String labelOf(String provider) {
        Provider p = PROVIDERS.get(provider);
        return p == null ? (provider == null ? "" : provider) : p.label;
    }

    // ------------------------------------------------------------ PKCE / URL
    public static String verifier() {
        byte[] raw = new byte[64];
        new SecureRandom().nextBytes(raw);
        return Base64.getUrlEncoder().withoutPadding().encodeToString(raw);
    }

    public static String state() {
        byte[] raw = new byte[16];
        new SecureRandom().nextBytes(raw);
        return Base64.getUrlEncoder().withoutPadding().encodeToString(raw);
    }

    public static String challenge(String verifier) {
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            byte[] digest = md.digest(verifier.getBytes(StandardCharsets.US_ASCII));
            return Base64.getUrlEncoder().withoutPadding().encodeToString(digest);
        } catch (Exception e) {
            return "";
        }
    }

    public static String authUrl(String provider, String clientId, String redirectUri,
                                 String state, String codeChallenge) {
        Provider p = PROVIDERS.get(provider);
        if (p == null) return "";
        StringBuilder sb = new StringBuilder(p.authUrl);
        sb.append('?').append("client_id=").append(enc(clientId));
        sb.append("&redirect_uri=").append(enc(redirectUri));
        sb.append("&response_type=code");
        sb.append("&scope=").append(enc(p.scope));
        sb.append("&state=").append(enc(state));
        sb.append("&code_challenge=").append(enc(codeChallenge));
        sb.append("&code_challenge_method=S256");
        if (GOOGLE.equals(provider)) sb.append("&access_type=offline&prompt=consent");
        if (MICROSOFT.equals(provider)) sb.append("&prompt=select_account");
        return sb.toString();
    }

    /** 解析回调 query 串（自动去掉开头的 ?，值已 URL 解码）。 */
    public static Map<String, String> parseQuery(String query) {
        Map<String, String> out = new HashMap<>();
        String q = query == null ? "" : query;
        if (q.startsWith("?")) q = q.substring(1);
        if (q.isEmpty()) return out;
        for (String pair : q.split("&")) {
            if (pair.isEmpty()) continue;
            int eq = pair.indexOf('=');
            String key = eq < 0 ? pair : pair.substring(0, eq);
            String value = eq < 0 ? "" : pair.substring(eq + 1);
            out.put(dec(key), dec(value));
        }
        return out;
    }

    /** 从 "GET /callback?code=x HTTP/1.1" 里取路径；返回 {path, query}。 */
    public static String[] requestTarget(String requestLine) {
        String path = "/";
        if (requestLine != null) {
            int sp = requestLine.indexOf(' ');
            if (sp > 0) {
                int sp2 = requestLine.indexOf(' ', sp + 1);
                path = sp2 > 0 ? requestLine.substring(sp + 1, sp2) : requestLine.substring(sp + 1).trim();
            }
        }
        String query = "";
        int q = path.indexOf('?');
        if (q >= 0) {
            query = path.substring(q + 1);
            path = path.substring(0, q);
        }
        while (path.length() > 1 && path.endsWith("/")) path = path.substring(0, path.length() - 1);
        return new String[]{path, query};
    }

    public static String xoauth2(String user, String token) {
        return "user=" + user + "\u0001auth=Bearer " + token + "\u0001\u0001";
    }

    public static String xoauth2Base64(String user, String token) {
        return Base64.getEncoder().encodeToString(
                xoauth2(user, token).getBytes(StandardCharsets.UTF_8));
    }

    // ------------------------------------------------------------ 表单
    public static Map<String, String> tokenPayload(String clientId, String clientSecret, String code,
                                                   String redirectUri, String codeVerifier) {
        Map<String, String> data = new LinkedHashMap<>();
        data.put("grant_type", "authorization_code");
        data.put("client_id", clientId);
        data.put("code", code);
        data.put("redirect_uri", redirectUri);
        data.put("code_verifier", codeVerifier);
        if (clientSecret != null && !clientSecret.isEmpty()) data.put("client_secret", clientSecret);
        return data;
    }

    public static Map<String, String> refreshPayload(String provider, String clientId,
                                                     String clientSecret, String refreshToken) {
        Map<String, String> data = new LinkedHashMap<>();
        data.put("grant_type", "refresh_token");
        data.put("client_id", clientId);
        data.put("refresh_token", refreshToken);
        if (clientSecret != null && !clientSecret.isEmpty()) data.put("client_secret", clientSecret);
        if (MICROSOFT.equals(provider)) data.put("scope", PROVIDERS.get(MICROSOFT).scope);
        return data;
    }

    public static String formEncode(Map<String, String> data) {
        StringBuilder body = new StringBuilder();
        for (Map.Entry<String, String> e : data.entrySet()) {
            if (body.length() > 0) body.append('&');
            body.append(enc(e.getKey())).append('=').append(enc(e.getValue() == null ? "" : e.getValue()));
        }
        return body.toString();
    }

    // ------------------------------------------------------------ 工具
    public static String enc(String value) {
        try {
            return URLEncoder.encode(value == null ? "" : value, "UTF-8");
        } catch (Exception e) {
            return "";
        }
    }

    public static String dec(String value) {
        try {
            return URLDecoder.decode(value == null ? "" : value, "UTF-8");
        } catch (Exception e) {
            return value == null ? "" : value;
        }
    }
}
