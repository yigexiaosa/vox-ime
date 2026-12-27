package com.crossime.companion;

import android.content.Context;
import java.util.concurrent.*;
import static com.crossime.companion.ScreenContextSanitizer.*;

final class ScreenContextCollector {
    private final ExecutorService executor = Executors.newSingleThreadExecutor();
    private final LocalOcrEngine ocr;
    ScreenContextCollector(Context context) { ocr = LocalOcrEngine.getInstance(context); }
    void warmupIfNeeded(ContextEnrichMode mode) {
        if (mode.usesOcr()) executor.execute(ocr::preload);
    }
    Future<ScreenSnapshot> captureAsync(ContextEnrichMode mode, String appName) {
        ScreenContextService service = ScreenContextService.current();
        if (!mode.requiresAccessibilityService() || service == null || isPrivacyBlocked(appName, "")) return null;
        return executor.submit(() -> {
            ScreenSnapshot text = ScreenSnapshot.EMPTY;
            try {
                if (mode.usesAccessibilityText()) text = service.captureAccessibilitySnapshot(appName);
                if (!mode.usesOcr() || !isAccessibilityTextSparse(text) || Thread.currentThread().isInterrupted()) return text;
                ScreenContextService.CapturedBitmap cap = service.captureAppBitmap(appName, 1200);
                if (cap == null) return text;
                try {
                    if (Thread.currentThread().isInterrupted()) return ScreenSnapshot.EMPTY;
                    ScreenSnapshot image = ocr.recognize(cap.bitmap, cap.anchorY, cap.anchorX);
                    return mode == ContextEnrichMode.VOCAB_OCR ? image : mergeSnapshots(text, image, MAX_CHARS, MAX_TERMS, "a11y+ocr");
                } finally { cap.bitmap.recycle(); }
            } catch (RuntimeException | LinkageError | OutOfMemoryError unavailable) { return text; }
        });
    }
    static VoiceContext awaitContext(VoiceContext context, Future<ScreenSnapshot> capture, long releasedAt) throws InterruptedException {
        if (capture == null) return context;
        long remaining = TimeUnit.MILLISECONDS.toNanos(350) - (System.nanoTime() - releasedAt);
        try {
            ScreenSnapshot snap = capture.get(Math.max(0L, remaining), TimeUnit.NANOSECONDS);
            if (!snap.isEmpty() && ScreenContextService.isServiceActive()) return context.withScreen(snap.screenContext, snap.screenTerms);
        } catch (TimeoutException expired) { capture.cancel(true); }
        catch (ExecutionException | CancellationException unavailable) { return context; }
        return context;
    }
    void shutdown() { executor.shutdownNow(); }
}
