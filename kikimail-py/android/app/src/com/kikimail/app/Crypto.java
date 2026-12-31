package com.kikimail.app;

import android.content.Context;
import android.provider.Settings;
import android.util.Base64;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;

import javax.crypto.Cipher;
import javax.crypto.spec.IvParameterSpec;
import javax.crypto.spec.SecretKeySpec;

/** 账户密码本地加密（AES/CBC，密钥由设备标识派生，仅存本机）。 */
public class Crypto {

    private static SecretKeySpec key(Context context) throws Exception {
        String id = Settings.Secure.getString(context.getContentResolver(), Settings.Secure.ANDROID_ID);
        MessageDigest md = MessageDigest.getInstance("SHA-256");
        byte[] digest = md.digest((id + "|com.kikimail.app").getBytes(StandardCharsets.UTF_8));
        return new SecretKeySpec(digest, "AES");
    }

    public static String encrypt(Context context, String plain) {
        if (plain == null || plain.isEmpty()) return "";
        try {
            byte[] iv = new byte[16];
            new SecureRandom().nextBytes(iv);
            Cipher cipher = Cipher.getInstance("AES/CBC/PKCS5Padding");
            cipher.init(Cipher.ENCRYPT_MODE, key(context), new IvParameterSpec(iv));
            byte[] data = cipher.doFinal(plain.getBytes(StandardCharsets.UTF_8));
            byte[] out = new byte[iv.length + data.length];
            System.arraycopy(iv, 0, out, 0, iv.length);
            System.arraycopy(data, 0, out, iv.length, data.length);
            return Base64.encodeToString(out, Base64.NO_WRAP);
        } catch (Exception e) {
            return "";
        }
    }

    public static String decrypt(Context context, String token) {
        if (token == null || token.isEmpty()) return "";
        try {
            byte[] all = Base64.decode(token, Base64.NO_WRAP);
            if (all.length <= 16) return "";
            byte[] iv = new byte[16];
            System.arraycopy(all, 0, iv, 0, 16);
            Cipher cipher = Cipher.getInstance("AES/CBC/PKCS5Padding");
            cipher.init(Cipher.DECRYPT_MODE, key(context), new IvParameterSpec(iv));
            byte[] data = cipher.doFinal(all, 16, all.length - 16);
            return new String(data, StandardCharsets.UTF_8);
        } catch (Exception e) {
            return "";
        }
    }
}
