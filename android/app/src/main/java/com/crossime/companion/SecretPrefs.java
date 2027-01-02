package com.crossime.companion;

import android.content.Context;
import android.content.SharedPreferences;
import android.net.Uri;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import java.io.IOException;
import java.security.*;
import java.util.*;
import javax.crypto.*;
import javax.crypto.spec.GCMParameterSpec;
import static java.nio.charset.StandardCharsets.UTF_8;

final class SecretPrefs {
    private static final String ALIAS = "crossime.sync.credentials.v1";
    private static final String PASSWORD = "webdav_password";
    private static final String TOKEN = "hub_auth_token";
    private static final String QWEN_KEY = "qwen_api_key";
    private static final String DEEPSEEK_KEY = "deepseek_api_key";
    final SharedPreferences prefs;

    SecretPrefs(Context context) { prefs = context.getSharedPreferences("sync", Context.MODE_PRIVATE); }
    String device() { return prefs.getString("device_id", "android_phone"); }
    String dav() { return prefs.getString("webdav_url", ""); }
    String user() { return prefs.getString("webdav_user", "voice"); }
    String hub() { return prefs.getString("hub_url", ""); }
    boolean hasPassword() { return prefs.contains(PASSWORD); }
    boolean hasToken() { return prefs.contains(TOKEN); }
    boolean automatic() { return prefs.getBoolean("auto_sync_enabled", false); }
    boolean showAdvanced() { return prefs.getBoolean("ui_show_advanced", false); }
    void saveShowAdvanced(boolean show) { prefs.edit().putBoolean("ui_show_advanced", show).apply(); }
    Uri tree() {
        String value = prefs.getString("sync_tree_uri", null);
        return value == null ? null : Uri.parse(value);
    }

    private static synchronized SecretKey key() throws GeneralSecurityException, IOException {
        KeyStore store = KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        SecretKey key = (SecretKey) store.getKey(ALIAS, null);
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

    void saveWebDav(String device, String dav, String user, String password, boolean auto)
            throws GeneralSecurityException, IOException {
        save(device, dav, user, password, hub(), "", auto);
    }

    DirectVoiceClient.ProbeOutcome probeWebDav(String dav, String user, String passwordInput) {
        if (dav == null || dav.trim().isEmpty()) {
            return new DirectVoiceClient.ProbeOutcome(false, "请先填写 WebDAV 地址", -1);
        }
        try {
            String pwd = (passwordInput != null && !passwordInput.isEmpty()) ? passwordInput
                    : (hasPassword() ? secret(PASSWORD) : "");
            if (user == null || user.trim().isEmpty() || pwd.isEmpty()) {
                return new DirectVoiceClient.ProbeOutcome(false, "请先填写用户名和密码", -1);
            }
            long ms = WebDavClient.basic(dav.trim(), user.trim(), pwd).probe();
            return new DirectVoiceClient.ProbeOutcome(true, "连接成功 · " + ms + " ms", ms);
        } catch (IllegalArgumentException invalid) {
            return new DirectVoiceClient.ProbeOutcome(false, "地址或账号格式无效", -1);
        } catch (WebDavClient.HttpFailure e) {
            if (e.status == 401 || e.status == 403) {
                return new DirectVoiceClient.ProbeOutcome(false, "认证失败 · HTTP " + e.status, -1);
            }
            return new DirectVoiceClient.ProbeOutcome(false, "服务异常 · HTTP " + e.status, -1);
        } catch (IOException | GeneralSecurityException error) {
            return new DirectVoiceClient.ProbeOutcome(false, "无法连接 WebDAV", -1);
        }
    }

    ContextEnrichMode contextEnrichMode() {
        return ContextEnrichMode.fromKey(prefs.getString("context_enrich_mode", "vocab"));
    }

    void saveContextEnrichMode(ContextEnrichMode mode) {
        prefs.edit().putString("context_enrich_mode", mode.key).apply();
    }

    VoiceRouteMode voiceRouteMode() { return VoiceRouteMode.fromKey(prefs.getString("voice_route", "direct")); }
    boolean asrEnabled() { return prefs.getBoolean("asr_enabled", voiceRouteMode() != VoiceRouteMode.LOCAL); }
    boolean llmEnabled() { return prefs.getBoolean("llm_enabled", voiceRouteMode() != VoiceRouteMode.LOCAL); }
    String qwenUrl() { return prefs.getString("qwen_url", "https://dashscope.aliyuncs.com"); }
    String qwenModel() { return prefs.getString("qwen_model", "qwen3-asr-flash"); }
    String deepseekUrl() { return prefs.getString("deepseek_url", "https://api.deepseek.com"); }
    String deepseekModel() {
        return prefs.getString("deepseek_model", "deepseek-flash");
    }
    boolean hasQwenKey() { return prefs.contains(QWEN_KEY); }
    boolean hasDeepseekKey() { return prefs.contains(DEEPSEEK_KEY); }
    boolean voiceAutoStart() { return prefs.getBoolean("voice_auto_start", true); }
    boolean voiceAutoReturn() { return prefs.getBoolean("voice_auto_return", false); }

    String dictationPrompt() {
        return prefs.getString("dictation_system_prompt", DirectVoiceClient.DEFAULT_DICTATION_SYSTEM);
    }

    String rewritePrompt() {
        return prefs.getString("rewrite_system_prompt", DirectVoiceClient.DEFAULT_REWRITE_SYSTEM);
    }

    int directMaxUnits() { return prefs.getInt("direct_max_units", 3); }
    int mediumMinUnits() { return prefs.getInt("medium_min_units", 13); }
    int restructureMinUnits() { return prefs.getInt("restructure_min_units", 41); }

    Map<String, String> corrections() {
        String raw = prefs.getString("fixed_corrections_json", "{}");
        Map<String, String> result = new LinkedHashMap<>();
        try {
            Map<String, Object> parsed = JsonCodec.asObject(JsonCodec.parse(raw));
            for (Map.Entry<String, Object> entry : parsed.entrySet()) {
                if (entry.getKey() != null && !entry.getKey().trim().isEmpty() && entry.getValue() instanceof String) {
                    result.put(entry.getKey(), (String) entry.getValue());
                }
            }
        } catch (IOException ignored) {}
        return result;
    }

    DirectVoiceClient.RefineOptions refineOptions() {
        return new DirectVoiceClient.RefineOptions(
                dictationPrompt(), rewritePrompt(),
                directMaxUnits(), mediumMinUnits(), restructureMinUnits(),
                corrections());
    }

    synchronized void saveRules(String dictationSystem, String rewriteSystem, int directMax, int mediumMin,
                                int restructureMin, Map<String, String> corrections) throws IOException {
        if (dictationSystem == null || dictationSystem.trim().isEmpty()) {
            throw new IllegalArgumentException("听写提示词不能为空");
        }
        if (rewriteSystem == null || rewriteSystem.trim().isEmpty()) {
            throw new IllegalArgumentException("改写提示词不能为空");
        }
        if (directMax < 0 || mediumMin < 1 || restructureMin <= mediumMin) {
            throw new IllegalArgumentException("请确保常规校对起点小于长句整理起点");
        }
        Map<String, Object> jsonMap = new LinkedHashMap<>();
        if (corrections != null) {
            for (Map.Entry<String, String> entry : corrections.entrySet()) {
                String k = entry.getKey() == null ? "" : entry.getKey().trim();
                if (!k.isEmpty()) jsonMap.put(k, entry.getValue() == null ? "" : entry.getValue());
            }
        }
        SharedPreferences.Editor editor = prefs.edit()
                .putString("dictation_system_prompt", dictationSystem)
                .putString("rewrite_system_prompt", rewriteSystem)
                .putInt("direct_max_units", directMax)
                .putInt("medium_min_units", mediumMin)
                .putInt("restructure_min_units", restructureMin)
                .putString("fixed_corrections_json", JsonCodec.stringify(jsonMap));
        if (!editor.commit()) throw new IOException("Storage unavailable");
    }

    private static void validateProvider(String url, String model, String key, String previous, boolean saved) {
        if (url.isEmpty() && key.isEmpty() && !saved) return;
        try { WebDavClient.validateServiceBase(url); }
        catch (IllegalArgumentException invalid) { throw new IllegalArgumentException("请填写 HTTPS 或局域网服务地址（可含 /v1）"); }
        if (saved && key.isEmpty() && !url.equals(previous)) throw new IllegalArgumentException("更换服务地址后请重新输入对应密钥");
        if (!key.isEmpty() && !key.matches("[!-~]+")) throw new IllegalArgumentException("请检查密钥中是否有空格或换行");
        if (model.isEmpty()) throw new IllegalArgumentException("请填写模型名称");
    }

    synchronized void saveVoice(VoiceRouteMode mode, String qwenUrl, String qwenModel, String qwenKey,
                                String deepseekUrl, String deepseekModel, String deepseekKey, boolean start, boolean back)
            throws IOException, GeneralSecurityException {
        saveVoice(mode != VoiceRouteMode.LOCAL, mode != VoiceRouteMode.LOCAL,
                qwenUrl, qwenModel, qwenKey, deepseekUrl, deepseekModel, deepseekKey, start, back);
    }

    synchronized void saveVoice(boolean asrOn, boolean llmOn, String qwenUrl, String qwenModel, String qwenKey,
                                String deepseekUrl, String deepseekModel, String deepseekKey, boolean start, boolean back)
            throws IOException, GeneralSecurityException {
        validateProvider(qwenUrl, qwenModel, qwenKey, qwenUrl(), hasQwenKey());
        validateProvider(deepseekUrl, deepseekModel, deepseekKey, deepseekUrl(), hasDeepseekKey());
        VoiceRouteMode mode = (asrOn || llmOn) ? VoiceRouteMode.DIRECT : VoiceRouteMode.LOCAL;
        SharedPreferences.Editor editor = prefs.edit()
                .putString("voice_route", mode.key)
                .putBoolean("asr_enabled", asrOn)
                .putBoolean("llm_enabled", llmOn)
                .putString("qwen_url", qwenUrl).putString("qwen_model", qwenModel)
                .putString("deepseek_url", deepseekUrl).putString("deepseek_model", deepseekModel)
                .putBoolean("voice_auto_start", start).putBoolean("voice_auto_return", back);
        if (!qwenKey.isEmpty()) editor.putString(QWEN_KEY, seal(QWEN_KEY, qwenKey));
        if (!deepseekKey.isEmpty()) editor.putString(DEEPSEEK_KEY, seal(DEEPSEEK_KEY, deepseekKey));
        if (!editor.commit()) throw new IOException("Storage unavailable");
    }

    synchronized void saveInputBehavior(boolean start, boolean back) {
        prefs.edit().putBoolean("voice_auto_start", start).putBoolean("voice_auto_return", back).apply();
    }

    void clearDirectKeys() throws IOException {
        if (!prefs.edit().remove(QWEN_KEY).remove(DEEPSEEK_KEY).commit()) throw new IOException("Storage unavailable");
    }

    DirectVoiceClient.ProbeOutcome probeAsr(String url, String model, String keyInput) {
        try {
            String key = (keyInput != null && !keyInput.isEmpty()) ? keyInput : (hasQwenKey() ? secret(QWEN_KEY) : "");
            if (url == null || url.trim().isEmpty() || model == null || model.trim().isEmpty() || key.isEmpty()) {
                return new DirectVoiceClient.ProbeOutcome(false, "请先填写地址、模型和密钥", -1);
            }
            return DirectVoiceClient.probeEndpoint(WebDavClient.bearerService(url.trim(), key), "/compatible-mode/v1/models", "千问");
        } catch (IllegalArgumentException invalid) {
            return new DirectVoiceClient.ProbeOutcome(false, "请填写 HTTPS 或局域网服务地址", -1);
        } catch (IOException | GeneralSecurityException error) {
            return new DirectVoiceClient.ProbeOutcome(false, "读取密钥失败", -1);
        }
    }

    DirectVoiceClient.ProbeOutcome probeLlm(String url, String model, String keyInput) {
        try {
            String key = (keyInput != null && !keyInput.isEmpty()) ? keyInput : (hasDeepseekKey() ? secret(DEEPSEEK_KEY) : "");
            if (url == null || url.trim().isEmpty() || model == null || model.trim().isEmpty()) {
                return new DirectVoiceClient.ProbeOutcome(false, "请先填写地址与模型名称", -1);
            }
            return DirectVoiceClient.probeEndpoint(WebDavClient.bearerService(url.trim(), key), "/v1/models", "精校服务");
        } catch (IllegalArgumentException invalid) {
            return new DirectVoiceClient.ProbeOutcome(false, "请填写 HTTPS 或局域网服务地址", -1);
        } catch (IOException | GeneralSecurityException error) {
            return new DirectVoiceClient.ProbeOutcome(false, "读取密钥失败", -1);
        }
    }

    DirectVoiceClient directVoiceClientForRefine(String url, String model, String keyInput)
            throws IOException, GeneralSecurityException {
        String key = (keyInput != null && !keyInput.isEmpty()) ? keyInput : (hasDeepseekKey() ? secret(DEEPSEEK_KEY) : "");
        if (url == null || url.trim().isEmpty() || model == null || model.trim().isEmpty()) {
            return null;
        }
        return new DirectVoiceClient(null, "", WebDavClient.bearerService(url.trim(), key), model.trim(), refineOptions());
    }

    HubVoiceClient hubVoiceClient() throws IOException, GeneralSecurityException {
        if (hub().isEmpty() || !hasToken()) return null;
        return new HubVoiceClient(WebDavClient.bearer(hub(), secret(TOKEN)));
    }

    DirectVoiceClient directVoiceClient() throws IOException, GeneralSecurityException {
        boolean useAsr = asrEnabled() && hasQwenKey();
        boolean useLlm = llmEnabled() && (hasDeepseekKey() || deepseekUrl().startsWith("http://"));
        if (!useAsr && !useLlm) return null;
        return new DirectVoiceClient(
                useAsr ? WebDavClient.bearerService(qwenUrl(), secret(QWEN_KEY)) : null, qwenModel(),
                useLlm ? WebDavClient.bearerService(deepseekUrl(), hasDeepseekKey() ? secret(DEEPSEEK_KEY) : "") : null, deepseekModel(),
                refineOptions());
    }

    VoiceFinalizer voiceFinalizer() {
        VoiceRouteMode mode = voiceRouteMode();
        if (mode == VoiceRouteMode.LOCAL || (!asrEnabled() && !llmEnabled())) {
            return new VoiceFinalizer(VoiceRouteMode.LOCAL, null, null);
        }
        HubVoiceClient hubClient = null;
        DirectVoiceClient direct = null;
        if (mode == VoiceRouteMode.AUTO) {
            try { hubClient = hubVoiceClient(); } catch (IOException | GeneralSecurityException | IllegalArgumentException ignored) {}
        }
        try { direct = directVoiceClient(); } catch (IOException | GeneralSecurityException | IllegalArgumentException ignored) {}
        return new VoiceFinalizer(mode, hubClient, direct);
    }

    RimeSyncEngine.SyncSummary sync(Context context) throws IOException, GeneralSecurityException {
        if (tree() == null || !hasPassword()) throw new IllegalStateException();
        WebDavClient webdav = WebDavClient.basic(dav(), user(), secret(PASSWORD));
        WebDavClient api = hasToken() && !hub().isEmpty() ? WebDavClient.bearer(hub(), secret(TOKEN)) : null;
        return new RimeSyncEngine(webdav, api, new SafSyncStorage(context.getContentResolver(), tree())).sync(device());
    }
}
