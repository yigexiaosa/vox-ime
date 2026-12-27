package com.crossime.companion;

final class VoiceResult {
    final String text, asrText, mode, routeUsed, asrSource, llmStatus, polishTier, notice;
    final boolean rewriteFailed;
    VoiceResult(String text, String asrText, String mode, String route, String source,
                String status, String tier, String notice) {
        rewriteFailed = mode.equals("rewrite") && (!status.equals("ok") || text.trim().isEmpty());
        this.text = rewriteFailed ? "" : text;
        this.asrText = asrText;
        this.mode = mode;
        routeUsed = route;
        asrSource = source;
        llmStatus = status;
        polishTier = tier;
        this.notice = rewriteFailed ? (route.equals("local") ? "本机无法改写，已保留原选区" : "改写失败，已保留原选区") : notice;
    }
}
