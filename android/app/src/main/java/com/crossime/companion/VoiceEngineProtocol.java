package com.crossime.companion;

public final class VoiceEngineProtocol {
    private VoiceEngineProtocol() {}
    public static final int MSG_START = 1, MSG_AUDIO = 2, MSG_FINISH = 3, MSG_CANCEL = 4;
    public static final int MSG_PREVIEW = 10, MSG_REFINING = 11, MSG_DONE = 12, MSG_ERROR = 13;
    public static final String KEY_SESSION_ID = "session", KEY_APP_NAME = "app", KEY_BEFORE_CURSOR = "before",
            KEY_SELECTED_TEXT = "selected", KEY_MODE = "mode", KEY_PCM = "pcm", KEY_TEXT = "text",
            KEY_ASR_TEXT = "asr", KEY_ROUTE_USED = "route", KEY_NOTICE = "notice", KEY_REWRITE_FAILED = "rewrite_failed";
}
