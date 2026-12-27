package com.crossime.companion;

import java.util.*;

final class VoiceContext {
    final String appName, beforeCursor, selectedText, mode;
    final String screenContext;
    final List<String> screenTerms;
    VoiceContext(String app, String before, String selected, String mode) {
        this(app, before, selected, mode, "", Collections.emptyList());
    }
    private VoiceContext(String app, String before, String selected, String mode, String screen, List<String> terms) {
        screenContext = ScreenContextSanitizer.truncate(screen, 1200);
        List<String> valid = new ArrayList<>();
        for (String term : terms) {
            if (term == null || term.trim().isEmpty() || ScreenContextSanitizer.isSensitiveLine(term)) continue;
            valid.add(ScreenContextSanitizer.truncate(term.trim(), 40));
            if (valid.size() == 60) break;
        }
        screenTerms = Collections.unmodifiableList(valid);
        if (selected.length() > 10000 || !Arrays.asList("dictation", "rewrite", "raw").contains(mode)
                || mode.equals("rewrite") != !selected.isEmpty()) throw new IllegalArgumentException();
        this.mode = mode;
        appName = app;
        int start = Math.max(0, before.length() - 300);
        if (start < before.length() && Character.isLowSurrogate(before.charAt(start))) start++;
        beforeCursor = before.substring(start);
        selectedText = selected;
    }
    VoiceContext withScreen(String text, List<String> terms) {
        return new VoiceContext(appName, beforeCursor, selectedText, mode, text, terms);
    }
    boolean rewrite() { return mode.equals("rewrite"); }
    Map<String,Object> toJsonMap() {
        return JsonCodec.object("app_name", appName, "window_title", "", "before_cursor", beforeCursor,
                "selected_text", selectedText, "screen_context", screenContext, "screen_terms", screenTerms);
    }
}
