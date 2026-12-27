package com.crossime.companion;

enum ContextEnrichMode {
    VOCAB_ONLY("vocab", "仅词库"),
    VOCAB_A11Y("vocab_a11y", "词库 + 无障碍"),
    AUTO("auto", "自动（词库 + 无障碍 + 自动 OCR）"),
    VOCAB_OCR("vocab_ocr", "词库 + OCR（仅识图）");

    final String key, label;
    ContextEnrichMode(String key, String label) { this.key = key; this.label = label; }
    boolean usesAccessibilityText() { return this == VOCAB_A11Y || this == AUTO; }
    boolean usesOcr() { return this == VOCAB_OCR || this == AUTO; }
    boolean requiresAccessibilityService() { return this != VOCAB_ONLY; }
    static ContextEnrichMode fromKey(String key) {
        for (ContextEnrichMode mode : values()) if (mode.key.equals(key)) return mode;
        return VOCAB_ONLY;
    }
}
