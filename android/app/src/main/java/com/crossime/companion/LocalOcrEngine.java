package com.crossime.companion;

import android.content.Context;
import android.graphics.Bitmap;
import com.benjaminwan.ocrlibrary.*;
import java.util.*;
import static com.crossime.companion.ScreenContextSanitizer.*;

final class LocalOcrEngine {
    // RapidOCR 的 JNI 全局共享同一份模型，预热和推理必须串行。
    private static LocalOcrEngine instance;
    private final Context context;
    private OcrEngine engine;
    private LocalOcrEngine(Context context) { this.context = context.getApplicationContext(); }
    static synchronized LocalOcrEngine getInstance(Context context) {
        if (instance == null) instance = new LocalOcrEngine(context);
        return instance;
    }
    synchronized boolean preload() {
        if (isReady()) return true;
        try {
            OcrEngine model = new OcrEngine(context);
            model.setDoAngle(false);
            model.setMostAngle(false);
            model.setPadding(24);
            model.setBoxScoreThresh(0.5f);
            model.setBoxThresh(0.3f);
            model.setUnClipRatio(1.6f);
            engine = model;
            return true;
        } catch (RuntimeException | LinkageError | OutOfMemoryError unavailable) { return false; }
    }
    synchronized boolean isReady() { return engine != null; }
    synchronized ScreenSnapshot recognize(Bitmap source, float anchorY, float anchorX) {
        Bitmap input = null, output = null;
        try {
            if (!preload() || Thread.currentThread().isInterrupted()) return ScreenSnapshot.EMPTY;
            int width = source.getWidth(), height = source.getHeight();
            float scale = Math.min(1f, 960f / Math.max(width, height));
            input = scale == 1 ? source : Bitmap.createScaledBitmap(source, Math.max(1, Math.round(width * scale)),
                    Math.max(1, Math.round(height * scale)), true);
            output = Bitmap.createBitmap(input.getWidth(), input.getHeight(), Bitmap.Config.ARGB_8888);
            OcrResult result = engine.detect(input, output, 960);
            List<ScreenTextItem> items = new ArrayList<>();
            for (TextBlock block : result.getTextBlocks()) {
                if (block.getBoxPoint().isEmpty()) continue;
                int left = input.getWidth(), top = input.getHeight(), right = 0, bottom = 0;
                for (Point point : block.getBoxPoint()) {
                    left = Math.min(left, point.getX()); right = Math.max(right, point.getX());
                    top = Math.min(top, point.getY()); bottom = Math.max(bottom, point.getY());
                }
                float score = 0;
                float[] scores = block.getCharScores();
                for (float value : scores) score += value;
                score = scores.length == 0 ? block.getBoxScore() : score / scores.length;
                items.add(new ScreenTextItem(block.getText(), top, left, bottom, right, score));
            }
            return selectScreenContent(items, anchorY * scale, anchorX * scale, MAX_CHARS, MAX_TERMS, "ocr");
        } catch (RuntimeException | LinkageError | OutOfMemoryError unavailable) {
            return ScreenSnapshot.EMPTY;
        } finally {
            if (input != null && input != source) input.recycle();
            if (output != null) output.recycle();
        }
    }
}
