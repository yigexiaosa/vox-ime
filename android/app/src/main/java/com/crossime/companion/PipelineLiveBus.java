package com.crossime.companion;

import android.os.Handler;
import android.os.Looper;

final class PipelineLiveBus {
    static final class Snapshot {
        final String draft;
        final String asr;
        final String finalText;
        final long asrMs;
        final long llmMs;
        final String llmStatus;

        Snapshot(String draft, String asr, String finalText, long asrMs, long llmMs, String llmStatus) {
            this.draft = draft == null ? "" : draft;
            this.asr = asr == null ? "" : asr;
            this.finalText = finalText == null ? "" : finalText;
            this.asrMs = asrMs;
            this.llmMs = llmMs;
            this.llmStatus = llmStatus == null ? "" : llmStatus;
        }
    }

    interface Listener {
        void onRecordingStart();
        void onAudioLevel(float rms);
        void onDraft(String text);
        void onRefining();
        void onCloudAsr(String text, long asrMs);
        void onDone(Snapshot snapshot);
        void onIdle();
    }

    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static volatile Listener listener;
    private static volatile Snapshot lastDone;

    private PipelineLiveBus() {}

    static void attach(Listener target) {
        listener = target;
        Snapshot cached = lastDone;
        if (target != null && cached != null) {
            MAIN.post(() -> {
                if (listener == target) target.onDone(cached);
            });
        }
    }

    static void detach(Listener target) {
        if (listener == target) listener = null;
    }

    static void emitRecordingStart() {
        Listener target = listener;
        if (target != null) MAIN.post(target::onRecordingStart);
    }

    static void emitAudioLevel(float rms) {
        Listener target = listener;
        if (target != null) MAIN.post(() -> target.onAudioLevel(rms));
    }

    static void emitDraft(String text) {
        Listener target = listener;
        if (target != null && text != null && !text.isEmpty()) MAIN.post(() -> target.onDraft(text));
    }

    static void emitRefining() {
        Listener target = listener;
        if (target != null) MAIN.post(target::onRefining);
    }

    static void emitCloudAsr(String text, long asrMs) {
        Listener target = listener;
        if (target != null) MAIN.post(() -> target.onCloudAsr(text == null ? "" : text, asrMs));
    }

    static void emitDone(String draft, String asr, String finalText, long asrMs, long llmMs, String llmStatus) {
        Snapshot snap = new Snapshot(draft, asr, finalText, asrMs, llmMs, llmStatus);
        lastDone = snap;
        Listener target = listener;
        if (target != null) MAIN.post(() -> target.onDone(snap));
    }

    static void emitIdle() {
        Listener target = listener;
        if (target != null) MAIN.post(target::onIdle);
    }
}
