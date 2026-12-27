package com.crossime.companion;

import java.util.*;
import static com.crossime.companion.PauseDetector.RATE;

final class LiveAsrSession {
    interface LocalTranscriber { String transcribe(float[] audio); }
    static final int LIMIT = RATE * 90;
    final PauseDetector detector = new PauseDetector();
    private static final int MIN_PREVIEW_SAMPLES = RATE * 3 / 10, PERIODIC_SAMPLES = RATE * 11 / 20;
    private static final int MIN_PAUSE_ELAPSED = RATE * 3 / 20, COMMIT_MIN_SAMPLES = RATE * 6, COMMIT_FORCE_SAMPLES = RATE * 12;
    private static final double PAUSE_SEC = 0.25, COMMIT_PAUSE_SEC = 0.45;
    private final LocalTranscriber engine;
    private final Object decodeLock = new Object();
    private final short[] recorded = new short[LIMIT];
    private int total, committed, lastRecognition;
    private String prefix = "", tail = "", preview = "";

    LiveAsrSession(LocalTranscriber engine) { this.engine = engine; }
    synchronized boolean isMaxDurationReached() { return total == LIMIT; }
    synchronized boolean hasRecordedAudio() { return total > 0; }
    synchronized byte[] recordedWav() { return WavEncoder.encodePcm16Mono(recorded, total, RATE); }
    static boolean hasSpeech(String text) { return text != null && text.codePoints().anyMatch(Character::isLetterOrDigit); }
    private static boolean asciiWord(char ch) { return ch < 128 && Character.isLetterOrDigit(ch); }
    static String joinSegments(List<String> parts) {
        StringBuilder out = new StringBuilder();
        for (String part : parts) {
            String word = part.trim();
            if (word.isEmpty()) continue;
            if (out.length() > 0 && asciiWord(out.charAt(out.length() - 1)) && asciiWord(word.charAt(0))) out.append(' ');
            out.append(word);
        }
        return out.toString();
    }
    synchronized boolean speechStarted() { return detector.speechStarted(); }
    synchronized String currentDraft() { return preview; }
    synchronized boolean hasUntranscribedTail() {
        return total > committed && detector.spokeSince(committed) && (tail.isEmpty() || detector.spokeSince(lastRecognition)
                || (total % PauseDetector.FRAME != 0 && total != lastRecognition));
    }
    synchronized boolean append(short[] pcm, int length) {
        length = Math.min(length, LIMIT - total);
        if (length <= 0) return false;
        System.arraycopy(pcm, 0, recorded, total, length);
        total += length;
        detector.feed(pcm, length);
        return shouldPreview();
    }
    private boolean shouldCommit() {
        int pending = total - committed;
        return pending >= COMMIT_FORCE_SAMPLES || (pending >= COMMIT_MIN_SAMPLES && detector.silenceSeconds() >= COMMIT_PAUSE_SEC);
    }
    synchronized boolean shouldPreview() {
        int elapsed = total - lastRecognition;
        boolean paused = detector.silenceSeconds() >= PAUSE_SEC && elapsed >= MIN_PAUSE_ELAPSED;
        return shouldCommit() || (total - committed >= MIN_PREVIEW_SAMPLES && detector.spokeSince(lastRecognition)
                && (paused || elapsed >= PERIODIC_SAMPLES));
    }
    private String decode(boolean finishing) {
        // 兜底与预览共用解码锁，录音和 WAV 导出只在复制快照时需要等待。
        synchronized (decodeLock) {
            final int end;
            final boolean commit;
            final float[] samples;
            synchronized (this) {
                if (!finishing && !shouldPreview()) return null;
                end = total;
                commit = shouldCommit();
                samples = hasUntranscribedTail() ? WavEncoder.pcm16ToFloat(recorded, committed, end - committed) : null;
            }
            String result = samples == null ? "" : engine.transcribe(samples).trim();
            synchronized (this) {
                if (hasSpeech(result)) tail = result;
                lastRecognition = end;
                String text = joinSegments(Arrays.asList(prefix, tail));
                if (commit) {
                    prefix = text;
                    tail = "";
                    committed = end;
                }
                boolean changed = !preview.equals(text) && hasSpeech(text);
                if (changed) preview = text;
                return finishing ? preview : (changed ? text : null);
            }
        }
    }
    String recognizeLatestPreview() { return decode(false); }
    String finalizeLocal() { return decode(true); }
    String feed(short[] pcm, int length) {
        return append(pcm, length) ? recognizeLatestPreview() : null;
    }
}
