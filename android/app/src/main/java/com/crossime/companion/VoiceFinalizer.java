package com.crossime.companion;

import java.io.*;

final class VoiceFinalizer {
    private final VoiceRouteMode mode;
    private final HubVoiceClient hub;
    private final DirectVoiceClient direct;
    VoiceFinalizer(VoiceRouteMode mode, HubVoiceClient hub, DirectVoiceClient direct) {
        this.mode = mode;
        this.hub = hub;
        this.direct = direct;
    }
    private static VoiceResult local(String draft, VoiceContext context) {
        String text = LiveAsrSession.hasSpeech(draft) ? draft : "";
        return new VoiceResult(text, text, context.mode, "local", "local", "skipped", "raw",
                text.isEmpty() ? "没有识别到文字" : "本机识别");
    }
    interface DraftSupplier { String get(); }
    interface ContextSupplier { VoiceContext get() throws InterruptedException; }
    interface StageListener { void onCloudTranscript(String text, boolean displayPreview); }
    VoiceResult finalizeVoice(byte[] wav, String draft, VoiceContext context) {
        return finalizeVoice(wav, draft, context, null);
    }
    VoiceResult finalizeVoice(byte[] wav, String draft, VoiceContext context, DraftSupplier localFallback) {
        try {
            return finalizeVoice(wav, draft, context, () -> context, localFallback, null);
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            return local(draft, context);
        }
    }
    VoiceResult finalizeVoice(byte[] wav, String draft, VoiceContext context, ContextSupplier enrichedContext,
                              DraftSupplier localFallback, StageListener listener) throws InterruptedException {
        if (Thread.currentThread().isInterrupted()) return local(draft, context);
        if (mode == VoiceRouteMode.LOCAL) return local(localFallback == null ? draft : localFallback.get(), context);
        VoiceContext enriched = null;
        if (mode == VoiceRouteMode.AUTO && hub != null) {
            enriched = enrichedContext.get();
            if (Thread.currentThread().isInterrupted()) return local(draft, context);
            try {
                VoiceResult result = hub.finalizeVoice(wav, draft, enriched);
                // 中枢也可能只返回了尚未包含末尾语音的预览稿。
                if (localFallback == null || !result.asrSource.equals("draft_fallback")) return result;
            } catch (WebDavClient.HttpFailure failure) {
                if (failure.status == 422 && localFallback == null) return local("", context);
            } catch (IOException unavailable) { /* 中枢不可达时继续直连。 */ }
        }
        if (Thread.currentThread().isInterrupted()) return local(draft, context);
        if (direct == null) return local(localFallback == null ? draft : localFallback.get(), context);
        String cloud = "";
        try { cloud = direct.transcribeQwen(wav); } catch (IOException unavailable) { /* 仍可校对本机草稿。 */ }
        boolean qwen = LiveAsrSession.hasSpeech(cloud);
        if (Thread.currentThread().isInterrupted()) return local(draft, context);
        if (qwen && listener != null) {
            listener.onCloudTranscript(cloud, !context.rewrite() && direct.willRefine(cloud, context));
        }
        String spoken = qwen ? cloud : (localFallback == null ? draft : localFallback.get());
        if (!LiveAsrSession.hasSpeech(spoken) || Thread.currentThread().isInterrupted()) return local("", context);
        if (enriched == null) enriched = enrichedContext.get();
        if (Thread.currentThread().isInterrupted()) return local(draft, context);
        DirectVoiceClient.LlmOutcome result = direct.refineDeepSeek(spoken, enriched);
        boolean refined = result.status.equals("ok");
        String notice = qwen ? "直连千问" : "本机识别";
        if (refined) notice += " · DeepSeek 已整理";
        else if (!result.status.equals("direct") && !result.status.equals("skipped")) notice += " · 未校对";
        return new VoiceResult(result.text, spoken, context.mode, qwen || refined ? "direct" : "local",
                qwen ? "dashscope" : "local", result.status, result.tier, notice);
    }
}
