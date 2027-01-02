package com.crossime.companion;

import java.io.*;
import java.net.URI;
import java.nio.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicInteger;
import static com.crossime.companion.ScreenContextSanitizer.*;
import static java.nio.charset.StandardCharsets.UTF_8;
import static com.crossime.companion.VoiceTextGuard.*;
import static com.crossime.companion.VoiceRouteMode.*;

public final class VoicePipelineTest {
    static final VoiceContext DICTATE = new VoiceContext("example", "上下文\"\n", "", "dictation");
    static final VoiceContext REWRITE = new VoiceContext("example", "", "原文", "rewrite");
    static final byte[] WAV = WavEncoder.encodePcm16Mono(new short[]{-32768, 0, 32767}, 3, 16000);
    static void check(boolean pass) { if (!pass) throw new AssertionError(); }
    static void json() throws Exception {
        var data = JsonCodec.object("量词", Arrays.asList(null, true, false, -4L, 1.25, "中\t\r\n\"\\\b\f😀"), "nested", Map.of("value", 1L));
        check(data.equals(JsonCodec.parse(JsonCodec.stringify(data))));
        check(JsonCodec.parse("[\"\\u4e2d\\/\\n\",-1.2e+2]").equals(List.of("中/\n", -120.0)));
        for (String invalid : List.of("[1,]", "01", "\"\\x\"", "{bad}", "null true", "[".repeat(80))) {
            try { JsonCodec.parse(invalid); throw new AssertionError(); } catch (IOException expected) {}
        }
        for (String origin : List.of("http://voice.hub.internal", "https://example.org/p", "https://a@b", "https://example.com?query")) {
            try { WebDavClient.validateHttpsOrigin(origin); throw new AssertionError(); } catch (IllegalArgumentException expected) {}
        }
        WebDavClient.bearerHttps("https://example.org", "sample.token-2_");
        WebDavClient.validateServiceBase("https://api.deepseek.com/v1");
        WebDavClient.validateServiceBase("https://openrouter.ai/api/v1/");
        WebDavClient.validateServiceBase("http://192.168.1.5:11434/v1");
        for (String badService : List.of("http://example.org/v1", "https://a@b/v1", "https://example.org/v1?x=1")) {
            try { WebDavClient.validateServiceBase(badService); throw new AssertionError(); } catch (IllegalArgumentException expected) {}
        }
        check(new VoiceContext("app", "字".repeat(400), "", "raw").beforeCursor.length() == 300);
    }
    static short[] tone(int length) {
        short[] pcm = new short[length];
        Arrays.fill(pcm, (short)12000);
        return pcm;
    }
    static void audio() {
        ByteBuffer buffer = ByteBuffer.wrap(WAV).order(ByteOrder.LITTLE_ENDIAN);
        check(WAV.length == 50 && buffer.getInt(4) == 42 && buffer.getInt(24) == 16000 && buffer.getInt(40) == 6);
        check(new String(WAV, 0, 4, UTF_8).equals("RIFF") && new String(WAV, 8, 4, UTF_8).equals("WAVE"));
        check(buffer.getShort(44) == Short.MIN_VALUE && buffer.getShort(48) == Short.MAX_VALUE);
        float[] floats = WavEncoder.pcm16ToFloat(new short[]{1,-32768,32767}, 1, 2);
        check(floats[0] == -1 && floats[1] <= 1 && floats[1] > 0.999);
        PauseDetector detector = new PauseDetector();
        detector.feed(new short[1600], 1600);
        detector.feed(tone(1279), 1279);
        check(!detector.speechStarted());
        detector.feed(tone(1), 1);
        check(detector.speechStarted() && detector.position() == 2880);
        detector.feed(new short[8000], 8000);
        check(detector.silenceSeconds() == .5 && detector.lastLevelDb() < -90);
        check(LiveAsrSession.joinSegments(List.of("foo", "Bar", " 中文", "词", "v", "1")).equals("foo Bar中文词v 1"));
        List<Integer> lengths = new ArrayList<>();
        LiveAsrSession session = new LiveAsrSession(samples -> { lengths.add(samples.length); return "段"; });
        check(session.feed(tone(8799), 8799) == null);
        check("段".equals(session.feed(tone(1), 1)));
        check(lengths.equals(List.of(8800)));
        session.feed(tone(80160), 80160);
        check(!session.append(new short[7040], 7040));
        check(session.append(new short[320], 320));
        check(session.recognizeLatestPreview() == null);
        check("段段".equals(session.feed(tone(8800), 8800)));
        check(lengths.get(lengths.size() - 1) == 8800);
        session.feed(tone(183200), 183200);
        check(session.finalizeLocal().equals("段段") && lengths.contains(192000));
        check(session.feed(tone(8800), 8800).equals("段段段"));
        for (int i = 0; i < 90; i++) session.feed(new short[16000], 16000);
        check(session.isMaxDurationReached() && session.recordedWav().length == 2880044);
        LiveAsrSession paused = new LiveAsrSession(samples -> "停顿");
        check(!paused.append(tone(1280), 1280));
        check(!paused.append(new short[3519], 3519));
        check(!paused.append(new short[640], 640));
        check(paused.append(new short[1], 1));
        check(paused.recognizeLatestPreview().equals("停顿"));
    }
    static void coalescing() throws Exception {
        CountDownLatch started = new CountDownLatch(1), release = new CountDownLatch(1);
        List<Integer> lengths = new ArrayList<>();
        LiveAsrSession session = new LiveAsrSession(samples -> {
            lengths.add(samples.length);
            started.countDown();
            try { check(release.await(5, TimeUnit.SECONDS)); }
            catch (InterruptedException interrupted) { throw new AssertionError(interrupted); }
            return "长度" + samples.length;
        });
        ExecutorService workers = Executors.newFixedThreadPool(2);
        try {
            check(session.append(tone(8800), 8800));
            Future<String> initial = workers.submit(session::recognizeLatestPreview);
            check(started.await(2, TimeUnit.SECONDS));
            Future<byte[]> recording = workers.submit(() -> {
                for (int i = 0; i < 6; i++) session.append(tone(3200), 3200);
                return session.recordedWav();
            });
            check(recording.get(2, TimeUnit.SECONDS).length == 56044);
            check(session.currentDraft().isEmpty());
            release.countDown();
            check(initial.get().equals("长度8800"));
            check(session.recognizeLatestPreview().equals("长度28000"));
            check(session.recognizeLatestPreview() == null);
            check(lengths.equals(List.of(8800, 28000)));
            check(!session.append(tone(3200), 3200) && session.hasUntranscribedTail());
            check(session.finalizeLocal().equals("长度31200"));
            check(session.finalizeLocal().equals("长度31200"));
            check(lengths.equals(List.of(8800, 28000, 31200)));
        } finally { release.countDown(); workers.shutdownNow(); }

        LiveAsrSession shortUtterance = new LiveAsrSession(samples -> "长度" + samples.length);
        check(!shortUtterance.append(tone(3200), 3200));
        check(shortUtterance.currentDraft().isEmpty());
        check(shortUtterance.recordedWav().length == 44 + 3200 * 2);
        check(shortUtterance.finalizeLocal().equals("长度3200"));
        check(shortUtterance.currentDraft().equals("长度3200"));
    }
    static void context() throws Exception {
        for (ContextEnrichMode mode : ContextEnrichMode.values()) {
            check(ContextEnrichMode.fromKey(mode.key) == mode);
            check(mode.requiresAccessibilityService() == (mode != ContextEnrichMode.VOCAB_ONLY));
            check(mode.usesAccessibilityText() == (mode == ContextEnrichMode.VOCAB_A11Y || mode == ContextEnrichMode.AUTO));
            check(mode.usesOcr() == (mode == ContextEnrichMode.VOCAB_OCR || mode == ContextEnrichMode.AUTO));
        }
        check(ContextEnrichMode.fromKey("unknown") == ContextEnrichMode.VOCAB_ONLY);
        for (String app : List.of("", "org.fcitx.fcitx5.android", "com.crossime.companion", "com.bitwarden.app", "com.example.bank", "com.alipay.mobile")) check(isPrivacyBlocked(app, ""));
        check(isPrivacyBlocked("browser", "无痕模式") && isPrivacyBlocked("browser", "Incognito"));
        check(!isPrivacyBlocked("com.taobao.taobao", "商品详情"));
        for (String line : List.of("API_Key abc", "密码", "验证码 123456", "Bearer test", "a".repeat(36))) check(isSensitiveLine(line));
        check(extractScreenTerms("the Gemini GEMINI AI v2 or xx foo-bar.\n密码 HiddenWord").equals(List.of("Gemini", "AI", "v2", "foo-bar")));
        List<ScreenTextItem> items = List.of(new ScreenTextItem("Far", 0, 0, 10, 10, 1),
                new ScreenTextItem("OCR", 90, 0, 100, 100, 1), new ScreenTextItem("CPU", 70, 0, 80, 100, 1),
                new ScreenTextItem("验证码 123456", 90, 0, 100, 100, 1), new ScreenTextItem("Noise", 89, 0, 100, 100, .4f));
        ScreenSnapshot snap = selectScreenContent(items, 95, 50, 7, 60, "ocr");
        check(snap.screenContext.equals("CPU\nOCR") && snap.screenTerms.equals(List.of("OCR", "CPU")));
        check(isAccessibilityTextSparse(snap));
        ScreenSnapshot extra = new ScreenSnapshot("CPU\nGemini 稳定识别周围的中英文型号和文字内容", List.of("CPU", "Gemini"), "a11y");
        ScreenSnapshot merged = mergeSnapshots(snap, extra, MAX_CHARS, MAX_TERMS, "both");
        check(merged.screenContext.equals("CPU\nOCR\nGemini 稳定识别周围的中英文型号和文字内容"));
        check(merged.screenTerms.equals(List.of("CPU", "OCR", "Gemini")) && !isAccessibilityTextSparse(merged));
        String large = "字".repeat(1199) + "😀尾";
        check(selectScreenContent(List.of(new ScreenTextItem(large, 0, 0, 1, 1, 1)), 0, 0, 2000, 60, "ocr").screenContext.length() == 1199);
        VoiceContext enriched = DICTATE.withScreen(large, Collections.nCopies(70, "词".repeat(50)));
        check(enriched.screenContext.length() == 1199 && enriched.screenTerms.size() == 60 && enriched.screenTerms.get(0).length() == 40);
        Map<String,Object> json = JsonCodec.asObject(JsonCodec.parse(JsonCodec.stringify(enriched.toJsonMap())));
        check(json.get("screen_context").equals(enriched.screenContext) && json.get("screen_terms").equals(enriched.screenTerms));
        check(DICTATE.screenContext.isEmpty() && DICTATE.screenTerms.isEmpty());
    }
    static void guard() {
        check(chooseTier("好呀", "dictation", DICTATE, 3).equals("direct"));
        String sample = "春夏秋冬".repeat(11);
        check(chooseTier(sample.substring(0, 12), "dictation", DICTATE, 3).equals("light"));
        check(chooseTier(sample.substring(0, 13), "dictation", DICTATE, 3).equals("medium"));
        check(chooseTier(sample.substring(0, 40), "dictation", DICTATE, 3).equals("medium"));
        check(chooseTier(sample.substring(0, 41), "dictation", DICTATE, 3).equals("restructure"));
        check(chooseTier("那个明天开会", "dictation", DICTATE, 3).equals("medium"));
        check(chooseTier("三点不对四点", "dictation", DICTATE, 3).equals("restructure"));
        check(chooseTier("改成英文", "rewrite", REWRITE, 3).equals("rewrite"));
        check(spokenVersionsToDigits("GPT五点二").equals("GPT 5.2"));
        check(collapsed("今天下午我们一起开会", "好"));
        check(!collapsed("幺三八零零一三八零零零", "13800138000"));
        check(!collapsed("我的手机号是一三八零零一三八零零零", "我的手机号是13800138000。"));
        check(collapsed("幺三八零零一三八零零零", "138"));
        check(collapsed("13800138000", "138"));
        check(units("13800138000") == 1);
        check(applyPunctuationStyle("你好。", "com.tencent.mm").equals("你好"));
        check(unwrapLlmOutput(stripThinkTags("<think>秘密</think>```json\n{\"text\":\"结果\"}\n```"), "输入").equals("结果"));
    }
    static class FakeHub extends HubVoiceClient {
        int calls, status;
        FakeHub() { super(null); }
        @Override VoiceResult finalizeVoice(byte[] audio, String draft, VoiceContext context) throws IOException {
            calls++;
            if (status != 0) throw new WebDavClient.HttpFailure(status);
            return new VoiceResult("中枢结果", draft, context.mode, "hub", "dashscope", "ok", "light", "");
        }
    }
    static class FakeDirect extends DirectVoiceClient {
        int calls;
        boolean failAsr, failLlm;
        FakeDirect() { super(null, "", null, ""); }
        @Override String transcribeQwen(byte[] audio) throws IOException {
            calls++;
            if (failAsr) throw new IOException();
            return "千问转写结果";
        }
        @Override LlmOutcome refineDeepSeek(String spoken, VoiceContext context) {
            return failLlm ? super.refineDeepSeek(spoken, context) : new LlmOutcome(spoken + "校对", "ok", context.mode);
        }
    }
    static void progressiveDisplay() throws Exception {
        for (String cloud : List.of("千问转写结果", "好呀", "改成英文", "")) {
            VoiceContext base = cloud.equals("改成英文") ? REWRITE : DICTATE;
            VoiceContext enriched = base.withScreen("屏幕上下文", List.of("OCR"));
            List<String> steps = new ArrayList<>();
            DirectVoiceClient direct = new DirectVoiceClient(null, "", http("1", "test"), "test") {
                @Override String transcribeQwen(byte[] audio) throws IOException {
                    steps.add("识别");
                    if (cloud.isEmpty()) throw new IOException();
                    return cloud;
                }
                @Override LlmOutcome refineDeepSeek(String spoken, VoiceContext context) {
                    check(context == enriched && spoken.equals(cloud.isEmpty() ? "完整本地稿" : cloud));
                    steps.add("精校");
                    return new LlmOutcome("定稿", "ok", context.mode);
                }
            };
            VoiceResult result = new VoiceFinalizer(DIRECT, null, direct).finalizeVoice(WAV, "草稿", base,
                    () -> { steps.add("上下文"); return enriched; },
                    () -> { steps.add("本机收尾"); return "完整本地稿"; },
                    (text, displayPreview) -> {
                        check(text.equals(cloud) && displayPreview == cloud.equals("千问转写结果"));
                        steps.add("停止本机识别");
                    });
            check(steps.equals(List.of("识别", cloud.isEmpty() ? "本机收尾" : "停止本机识别", "上下文", "精校")));
            check(result.text.equals("定稿") && result.asrText.equals(cloud.isEmpty() ? "完整本地稿" : cloud));
        }
    }
    static void routing() {
        FakeHub hub = new FakeHub();
        FakeDirect direct = new FakeDirect();
        VoiceFinalizer auto = new VoiceFinalizer(AUTO, hub, direct);
        check(auto.finalizeVoice(WAV,"草稿", DICTATE).text.equals("中枢结果") && direct.calls == 0);
        hub.status = 422;
        check(auto.finalizeVoice(WAV,"", DICTATE).text.isEmpty() && direct.calls == 0);
        hub.status = 503;
        check(auto.finalizeVoice(WAV,"", DICTATE).text.equals("千问转写结果校对"));
        check(new VoiceFinalizer(AUTO, hub, null).finalizeVoice(WAV,"草稿", DICTATE).routeUsed.equals("local"));
        int hubCount = hub.calls;
        VoiceFinalizer phone = new VoiceFinalizer(DIRECT, hub, direct);
        direct.failAsr = true;
        check(phone.finalizeVoice(WAV,"本机草稿", DICTATE).text.equals("本机草稿校对"));
        direct.failAsr = false;
        direct.failLlm = true;
        check(phone.finalizeVoice(WAV,"", DICTATE).text.equals("千问转写结果"));
        VoiceResult failed = phone.finalizeVoice(WAV,"", REWRITE);
        check(failed.rewriteFailed && failed.text.isEmpty());
        check(new VoiceResult("口令", "口令", "rewrite", "hub", "local", "fallback", "rewrite", "").text.isEmpty());
        int directCount = direct.calls;
        VoiceFinalizer local = new VoiceFinalizer(LOCAL, hub, direct);
        check(local.finalizeVoice(WAV,"离线", DICTATE).text.equals("离线"));
        check(local.finalizeVoice(WAV,"改写", REWRITE).rewriteFailed);
        check(hub.calls == hubCount && directCount == direct.calls);
        AtomicInteger fallbackCalls = new AtomicInteger();
        VoiceFinalizer.DraftSupplier full = () -> { fallbackCalls.incrementAndGet(); return "完整草稿"; };
        hub.status = 0;
        direct.failLlm = false;
        check(auto.finalizeVoice(WAV, "半句", DICTATE, full).text.equals("中枢结果"));
        check(phone.finalizeVoice(WAV, "半句", DICTATE, full).text.equals("千问转写结果校对"));
        check(fallbackCalls.get() == 0);
        hub.status = 503;
        direct.failAsr = true;
        check(auto.finalizeVoice(WAV, "半句", DICTATE, full).text.equals("完整草稿校对"));
        check(fallbackCalls.get() == 1);
        check(local.finalizeVoice(null, "半句", DICTATE, full).text.equals("完整草稿"));
        check(fallbackCalls.get() == 2);
        check(DirectVoiceClient.DEFAULT_DICTATION_SYSTEM.contains("Inverse Text Normalization"));
        check(DirectVoiceClient.DEFAULT_DICTATION_SYSTEM.contains("绝对不要复述、拼接或输出 context.before_cursor 或 screen_context 中的已有文字"));
        check(!DirectVoiceClient.DEFAULT_DICTATION_SYSTEM.contains("。"));
        Map<String, String> corr = new LinkedHashMap<>();
        corr.put("派森", "Python");
        corr.put("派森三", "Python 3");
        check(applyCorrections("用派森三写派森", corr).equals("用Python 3写Python"));
        check(chooseTier("这是一句六个字", "dictation", DICTATE, 2, 5, 10).equals("medium"));
        check(chooseTier("一二三四五六七八九十", "dictation", DICTATE, 2, 5, 10).equals("restructure"));
    }
    static WebDavClient http(String port, String token) { return new WebDavClient(URI.create("http://127.0.0.1:" + port), "Bearer " + token); }
    static void integration(String[] args) throws Exception {
        HubVoiceClient hub = new HubVoiceClient(http(args[0], "hub-test"));
        HubVoiceClient.HealthResult health = hub.health();
        check(health.status.equals("ok") && health.asrConfigured && health.llmConfigured);
        DirectVoiceClient direct = new DirectVoiceClient(http(args[1], "q-test"), "qwen3-asr-flash", http(args[1], "d-test"), "deepseek-flash");
        check(new VoiceFinalizer(AUTO, hub, direct).finalizeVoice(WAV, "草稿", DICTATE).text.equals("中枢校对完成"));
        check(hub.finalizeVoice(WAV, "改写", REWRITE).text.equals("原文已改写"));
        check(hub.finalizeVoice(null, "本机识别结果", DICTATE).asrSource.equals("local"));
        try { new HubVoiceClient(http(args[0], "wrong")).finalizeVoice(WAV,"",DICTATE); throw new AssertionError(); }
        catch (WebDavClient.HttpFailure denied) { check(denied.status == 401); }
        check(direct.testQwenAuth().contains("可访问") && direct.testDeepSeekAuth().contains("可访问"));
        check(new VoiceFinalizer(DIRECT, hub, direct).finalizeVoice(WAV,"草稿",DICTATE).text.equals("直连校对完成"));
        HubVoiceClient unavailable = new HubVoiceClient(http(args[2], "hub-test"));
        check(new VoiceFinalizer(AUTO, unavailable, direct).finalizeVoice(WAV,"草稿",DICTATE).text.equals("直连校对完成"));
        check(new VoiceFinalizer(DIRECT, hub, direct).finalizeVoice(WAV,"",REWRITE).text.equals("直连改写完成"));
    }
    public static void main(String[] args) throws Exception {
        if (args.length == 0) { json(); audio(); coalescing(); context(); guard(); routing(); progressiveDisplay(); }
        else integration(args);
        System.out.println(args.length == 0 ? "Voice unit tests passed" : "Voice HTTP integration passed");
    }
}
