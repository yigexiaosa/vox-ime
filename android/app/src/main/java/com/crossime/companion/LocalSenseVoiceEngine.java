package com.crossime.companion;

import android.content.Context;
import com.k2fsa.sherpa.onnx.*;
import java.io.File;

final class LocalSenseVoiceEngine implements AutoCloseable, LiveAsrSession.LocalTranscriber {
    private final Context context;
    private OfflineRecognizer recognizer;
    private boolean failed;
    LocalSenseVoiceEngine(Context context) { this.context = context.getApplicationContext(); }
    private static boolean hasModelFiles(File dir) {
        if (dir == null) return false;
        File model = new File(dir, "model.int8.onnx");
        File tokens = new File(dir, "tokens.txt");
        return model.isFile() && model.canRead() && model.length() == 239233841L
                && tokens.isFile() && tokens.canRead() && tokens.length() == 315894L;
    }
    static File modelDir(Context context) {
        File base = context.getExternalFilesDir("models");
        return hasModelFiles(base) ? base : context.getExternalFilesDir("models/sense-voice");
    }
    static boolean isModelReady(Context context) {
        return hasModelFiles(modelDir(context));
    }
    private synchronized boolean ensureLoaded() {
        if (recognizer != null) return true;
        if (failed || !isModelReady(context)) return false;
        File dir = modelDir(context);
        OfflineSenseVoiceModelConfig voice = new OfflineSenseVoiceModelConfig();
        voice.setModel(new File(dir, "model.int8.onnx").getAbsolutePath());
        voice.setLanguage("auto");
        voice.setUseInverseTextNormalization(true);
        OfflineModelConfig model = new OfflineModelConfig();
        model.setSenseVoice(voice);
        model.setTokens(new File(dir, "tokens.txt").getAbsolutePath());
        model.setProvider("cpu");
        model.setNumThreads(4);
        OfflineRecognizerConfig config = new OfflineRecognizerConfig();
        config.setModelConfig(model);
        recognizer = new OfflineRecognizer(null, config);
        return true;
    }
    synchronized boolean preload() {
        try { return ensureLoaded(); }
        catch (RuntimeException | LinkageError | OutOfMemoryError error) { failed = true; return false; }
    }
    @Override public synchronized String transcribe(float[] audio) {
        try {
            if (audio.length == 0 || !ensureLoaded()) return "";
            OfflineStream stream = recognizer.createStream();
            try {
                stream.acceptWaveform(audio, PauseDetector.RATE);
                recognizer.decode(stream);
                return recognizer.getResult(stream).getText();
            } finally { stream.release(); }
        } catch (RuntimeException | LinkageError | OutOfMemoryError error) {
            close();
            failed = true;
            return "";
        }
    }
    @Override public synchronized void close() {
        if (recognizer != null) {
            try { recognizer.release(); } catch (RuntimeException | LinkageError ignored) {}
        }
        recognizer = null;
        failed = false;
    }
}
