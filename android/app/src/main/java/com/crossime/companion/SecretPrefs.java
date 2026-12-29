package com.crossime.companion;

import android.content.Context;
import android.content.SharedPreferences;
import android.net.Uri;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import java.io.IOException;
import java.security.*;
import java.util.Base64;
import javax.crypto.*;
import javax.crypto.spec.GCMParameterSpec;
import static java.nio.charset.StandardCharsets.UTF_8;

final class SecretPrefs {
    private static final String ALIAS = "crossime.sync.credentials.v1";
    private static final String PASSWORD = "webdav_password";
    private static final String TOKEN = "hub_auth_token";
    final SharedPreferences prefs;

    SecretPrefs(Context context) { prefs = context.getSharedPreferences("sync", Context.MODE_PRIVATE); }
    String device() { return prefs.getString("device_id", "android_phone"); }
    String dav() { return prefs.getString("webdav_url", "http://voice.hub.internal:8767"); }
    String user() { return prefs.getString("webdav_user", "voice"); }
    String hub() { return prefs.getString("hub_url", "http://voice.hub.internal:8765"); }
    boolean hasPassword() { return prefs.contains(PASSWORD); }
    boolean hasToken() { return prefs.contains(TOKEN); }
    boolean automatic() { return prefs.getBoolean("auto_sync_enabled", false); }
    Uri tree() {
        String value = prefs.getString("sync_tree_uri", null);
        return value == null ? null : Uri.parse(value);
    }

    private static synchronized SecretKey key() throws GeneralSecurityException, IOException {
        KeyStore store = KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        SecretKey key = (SecretKey)store.getKey(ALIAS, null);
        if (key != null) return key;
        KeyGenerator generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
        generator.init(new KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                .setKeySize(256).setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build());
        return generator.generateKey();
    }

    private static String seal(String name, String value) throws GeneralSecurityException, IOException {
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.ENCRYPT_MODE, key());
        cipher.updateAAD(name.getBytes(UTF_8));
        var encoder = Base64.getEncoder();
        return encoder.encodeToString(cipher.getIV()) + "." + encoder.encodeToString(cipher.doFinal(value.getBytes(UTF_8)));
    }

    private String secret(String name) throws GeneralSecurityException, IOException {
        String sealed = prefs.getString(name, "");
        if (sealed.isEmpty()) return "";
        String[] parts = sealed.split("\\.", 2);
        var decoder = Base64.getDecoder();
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.DECRYPT_MODE, key(), new GCMParameterSpec(128, decoder.decode(parts[0])));
        cipher.updateAAD(name.getBytes(UTF_8));
        return new String(cipher.doFinal(decoder.decode(parts[1])), UTF_8);
    }

    void save(String device, String dav, String user, String password, String hub, String token, boolean auto)
            throws GeneralSecurityException, IOException {
        if (!SyncNames.isDevice(device) || user.isEmpty() || user.contains(":"))
            throw new IllegalArgumentException("请检查设备标识和用户名");
        try {
            WebDavClient.validateOrigin(dav);
            if (!hub.isEmpty()) WebDavClient.validateOrigin(hub);
        } catch (IllegalArgumentException e) { throw new IllegalArgumentException("请填写内网服务地址或 HTTPS 地址，不含路径"); }
        if (password.isEmpty() && hasPassword() && (!dav.equals(dav()) || !user.equals(user())))
            throw new IllegalArgumentException("更换服务器或用户后请重新输入密码");
        if (token.isEmpty() && hasToken() && !hub.isEmpty() && !hub.equals(hub()))
            throw new IllegalArgumentException("更换中枢后请重新输入令牌");
        if (auto && (tree() == null || (!hasPassword() && password.isEmpty())))
            throw new IllegalArgumentException("先授权目录并填写密码，再开启自动同步");
        SharedPreferences.Editor editor = prefs.edit().putString("device_id", device).putString("webdav_url", dav)
                .putString("webdav_user", user).putString("hub_url", hub).putBoolean("auto_sync_enabled", auto);
        if (!password.isEmpty()) editor.putString(PASSWORD, seal(PASSWORD, password));
        if (!token.isEmpty()) editor.putString(TOKEN, seal(TOKEN, token));
        if (!editor.commit()) throw new IOException("Storage unavailable");
    }

    private static final String QWEN_KEY = "qwen_api_key", DEEPSEEK_KEY = "deepseek_api_key";
    ContextEnrichMode contextEnrichMode() {
        return ContextEnrichMode.fromKey(prefs.getString("context_enrich_mode", "vocab"));
    }
    void saveContextEnrichMode(ContextEnrichMode mode) {
        prefs.edit().putString("context_enrich_mode", mode.key).apply();
    }
    VoiceRouteMode voiceRouteMode() { return VoiceRouteMode.fromKey(prefs.getString("voice_route", "auto")); }
    String qwenUrl() { return prefs.getString("qwen_url", "https://dashscope.aliyuncs.com"); }
    String qwenModel() { return prefs.getString("qwen_model", "qwen3-asr-flash"); }
    String deepseekUrl() { return prefs.getString("deepseek_url", "https://api.deepseek.com"); }
    String deepseekModel() {
        String model = prefs.getString("deepseek_model", "deepseek-flash");
        if ("deepseek-chat".equals(model) && "https://api.deepseek.com".equals(deepseekUrl())) {
            return "deepseek-flash";
        }
        return model;
    }
    boolean hasQwenKey() { return prefs.contains(QWEN_KEY); }
    boolean hasDeepseekKey() { return prefs.contains(DEEPSEEK_KEY); }
    boolean voiceAutoStart() { return prefs.getBoolean("voice_auto_start", true); }
    boolean voiceAutoReturn() { return prefs.getBoolean("voice_auto_return", false); }

    private static void validateProvider(String url, String model, String key, String previous, boolean saved) {
        if (url.isEmpty() && key.isEmpty() && !saved) return;
        try { WebDavClient.validateHttpsOrigin(url); }
        catch (IllegalArgumentException invalid) { throw new IllegalArgumentException("请填写 HTTPS 服务地址，不含路径"); }
        if (saved && key.isEmpty() && !url.equals(previous)) throw new IllegalArgumentException("更换服务地址后请重新输入对应密钥");
        if (!key.isEmpty() && !key.matches("[!-~]+")) throw new IllegalArgumentException("请检查密钥中是否有空格或换行");
        if (model.isEmpty()) throw new IllegalArgumentException("请填写模型名称");
    }

    synchronized void saveVoice(VoiceRouteMode mode, String qwenUrl, String qwenModel, String qwenKey,
                                String deepseekUrl, String deepseekModel, String deepseekKey, boolean start, boolean back)
            throws IOException, GeneralSecurityException {
        validateProvider(qwenUrl, qwenModel, qwenKey, qwenUrl(), hasQwenKey());
        validateProvider(deepseekUrl, deepseekModel, deepseekKey, deepseekUrl(), hasDeepseekKey());
        SharedPreferences.Editor editor = prefs.edit().putString("voice_route", mode.key)
                .putString("qwen_url", qwenUrl).putString("qwen_model", qwenModel)
                .putString("deepseek_url", deepseekUrl).putString("deepseek_model", deepseekModel)
                .putBoolean("voice_auto_start", start).putBoolean("voice_auto_return", back);
        if (!qwenKey.isEmpty()) editor.putString(QWEN_KEY, seal(QWEN_KEY, qwenKey));
        if (!deepseekKey.isEmpty()) editor.putString(DEEPSEEK_KEY, seal(DEEPSEEK_KEY, deepseekKey));
        if (!editor.commit()) throw new IOException("Storage unavailable");
    }
    void clearDirectKeys() throws IOException {
        if (!prefs.edit().remove(QWEN_KEY).remove(DEEPSEEK_KEY).commit()) throw new IOException("Storage unavailable");
    }
    HubVoiceClient hubVoiceClient() throws IOException, GeneralSecurityException {
        if (hub().isEmpty() || !hasToken()) return null;
        return new HubVoiceClient(WebDavClient.bearer(hub(), secret(TOKEN)));
    }
    DirectVoiceClient directVoiceClient() throws IOException, GeneralSecurityException {
        if (!hasQwenKey() && !hasDeepseekKey()) return null;
        return new DirectVoiceClient(hasQwenKey() ? WebDavClient.bearerHttps(qwenUrl(), secret(QWEN_KEY)) : null,
                qwenModel(), hasDeepseekKey() ? WebDavClient.bearerHttps(deepseekUrl(), secret(DEEPSEEK_KEY)) : null, deepseekModel());
    }
    VoiceFinalizer voiceFinalizer() {
        VoiceRouteMode mode = voiceRouteMode();
        HubVoiceClient hubClient = null;
        DirectVoiceClient direct = null;
        if (mode == VoiceRouteMode.AUTO) {
            try { hubClient = hubVoiceClient(); } catch (IOException | GeneralSecurityException | IllegalArgumentException ignored) {}
        }
        if (mode != VoiceRouteMode.LOCAL) {
            try { direct = directVoiceClient(); } catch (IOException | GeneralSecurityException | IllegalArgumentException ignored) {}
        }
        return new VoiceFinalizer(mode, hubClient, direct);
    }

    RimeSyncEngine.SyncSummary sync(Context context) throws IOException, GeneralSecurityException {
        if (tree() == null || !hasPassword()) throw new IllegalStateException();
        WebDavClient webdav = WebDavClient.basic(dav(), user(), secret(PASSWORD));
        WebDavClient api = hasToken() && !hub().isEmpty() ? WebDavClient.bearer(hub(), secret(TOKEN)) : null;
        return new RimeSyncEngine(webdav, api, new SafSyncStorage(context.getContentResolver(), tree())).sync(device());
    }
}
