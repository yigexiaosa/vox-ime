package com.crossime.companion;

enum VoiceRouteMode {
    AUTO("auto", "自动"), DIRECT("direct", "直连"), LOCAL("local", "离线");
    final String key, label;
    VoiceRouteMode(String key, String label) { this.key = key; this.label = label; }
    static VoiceRouteMode fromKey(String key) {
        for (VoiceRouteMode mode : values()) if (mode.key.equals(key)) return mode;
        return AUTO;
    }
}
