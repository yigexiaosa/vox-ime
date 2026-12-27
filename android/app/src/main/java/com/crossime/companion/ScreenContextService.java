package com.crossime.companion;

import android.accessibilityservice.AccessibilityService;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.Rect;
import android.hardware.HardwareBuffer;
import android.os.Build;
import android.view.Display;
import android.view.accessibility.*;
import java.util.*;
import java.util.concurrent.*;
import static com.crossime.companion.ScreenContextSanitizer.*;

public final class ScreenContextService extends AccessibilityService {
    private static volatile ScreenContextService instance;
    private final ExecutorService screenshotExecutor = Executors.newSingleThreadExecutor();
    static boolean isServiceActive() { return instance != null; }
    static ScreenContextService current() { return instance; }
    @Override protected void onServiceConnected() { super.onServiceConnected(); instance = this; }
    @Override public void onAccessibilityEvent(AccessibilityEvent event) {}
    @Override public void onInterrupt() {}
    @Override public boolean onUnbind(Intent intent) {
        if (instance == this) instance = null;
        return super.onUnbind(intent);
    }
    @Override public void onDestroy() {
        if (instance == this) instance = null;
        screenshotExecutor.shutdown();
        super.onDestroy();
    }

    private static final class CaptureTarget implements AutoCloseable {
        final int id;
        final String packageName, title;
        final Rect appRect = new Rect();
        final AccessibilityNodeInfo root;
        int imeTop, visited;
        float anchorX, anchorY;
        CaptureTarget(AccessibilityWindowInfo window, AccessibilityNodeInfo root) {
            this.root = root;
            id = window.getId();
            packageName = String.valueOf(root.getPackageName());
            title = String.valueOf(window.getTitle());
            window.getBoundsInScreen(appRect);
        }
        @Override public void close() { root.recycle(); }
    }
    private CaptureTarget target(String expectedPackage) {
        if (instance != this || Thread.currentThread().isInterrupted() || isPrivacyBlocked(expectedPackage, "")) return null;
        List<AccessibilityWindowInfo> windows = getWindows();
        try {
            int imeTop = 0;
            for (AccessibilityWindowInfo window : windows) {
                if (window.getType() == AccessibilityWindowInfo.TYPE_INPUT_METHOD) {
                    Rect bounds = new Rect();
                    window.getBoundsInScreen(bounds);
                    if (bounds.top > 0) imeTop = bounds.top;
                }
            }
            for (AccessibilityWindowInfo window : windows) {
                if (window.getType() != AccessibilityWindowInfo.TYPE_APPLICATION || !window.isFocused()) continue;
                if (Build.VERSION.SDK_INT >= 33 && window.getDisplayId() != Display.DEFAULT_DISPLAY) continue;
                AccessibilityNodeInfo root = window.getRoot();
                if (root == null) continue;
                CaptureTarget t = new CaptureTarget(window, root);
                if (!expectedPackage.equals(t.packageName) || isPrivacyBlocked(t.packageName, t.title) || t.appRect.isEmpty()) {
                    t.close();
                    continue;
                }
                t.imeTop = imeTop;
                t.anchorX = t.appRect.exactCenterX();
                t.anchorY = imeTop > 0 ? Math.min(imeTop, t.appRect.bottom) : t.appRect.top + t.appRect.height() * .62f;
                return t;
            }
            return null;
        } finally { for (AccessibilityWindowInfo window : windows) window.recycle(); }
    }
    private boolean stillFocused(CaptureTarget original) {
        try (CaptureTarget now = target(original.packageName)) {
            return now != null && now.id == original.id && original.title.equals(now.title) && original.appRect.equals(now.appRect);
        }
    }
    ScreenSnapshot captureAccessibilitySnapshot(String expectedPackage) {
        try (CaptureTarget t = target(expectedPackage)) {
            if (t == null) return ScreenSnapshot.EMPTY;
            List<ScreenTextItem> items = new ArrayList<>();
            collect(t, t.root, 0, items);
            if (!stillFocused(t)) return ScreenSnapshot.EMPTY;
            return selectScreenContent(items, t.anchorY, t.anchorX, MAX_CHARS, MAX_TERMS, "a11y");
        }
    }
    private void collect(CaptureTarget t, AccessibilityNodeInfo node, int depth, List<ScreenTextItem> items) {
        if (++t.visited > 600 || Thread.currentThread().isInterrupted() || !node.isVisibleToUser() || node.isPassword()) return;
        Rect bounds = new Rect();
        node.getBoundsInScreen(bounds);
        if (node.isFocused() && node.isEditable()) {
            t.anchorX = bounds.exactCenterX(); t.anchorY = bounds.exactCenterY();
            return;
        }
        if (bounds.intersect(t.appRect) && (t.imeTop <= 0 || bounds.top < t.imeTop)) {
            CharSequence label = node.getText();
            if (label == null || label.length() == 0) label = node.getContentDescription();
            if (label != null && label.length() > 0 && label.length() <= 8192) {
                items.add(new ScreenTextItem(label.toString(), bounds.top, bounds.left, bounds.bottom, bounds.right, 1f));
            }
        }
        if (depth >= 30) return;
        int count = Math.min(node.getChildCount(), 600 - t.visited);
        for (int i = 0; i < count && t.visited < 600 && !Thread.currentThread().isInterrupted(); i++) {
            AccessibilityNodeInfo child = node.getChild(i);
            if (child == null) { t.visited++; continue; }
            try { collect(t, child, depth + 1, items); } finally { child.recycle(); }
        }
    }
    static final class CapturedBitmap {
        final Bitmap bitmap;
        final float anchorY, anchorX;
        CapturedBitmap(Bitmap bitmap, float y, float x) { this.bitmap = bitmap; anchorY = y; anchorX = x; }
    }
    private static Bitmap softwareCopy(ScreenshotResult result) {
        try (HardwareBuffer buffer = result.getHardwareBuffer()) {
            Bitmap hardware = Bitmap.wrapHardwareBuffer(buffer, result.getColorSpace());
            if (hardware == null) return null;
            try { return hardware.copy(Bitmap.Config.ARGB_8888, false); }
            finally { hardware.recycle(); }
        }
    }
    private Bitmap screenshot(long timeoutMs) throws InterruptedException {
        CountDownLatch ready = new CountDownLatch(1);
        // 超时或取消后回调仍可能到达，所有权只交给一个线程。
        CompletableFuture<Bitmap> frame = new CompletableFuture<>();
        takeScreenshot(Display.DEFAULT_DISPLAY, screenshotExecutor, new TakeScreenshotCallback() {
            @Override public void onSuccess(ScreenshotResult result) {
                try {
                    if (frame.isCancelled()) { result.getHardwareBuffer().close(); return; }
                    Bitmap copy = softwareCopy(result);
                    if (!frame.complete(copy) && copy != null) copy.recycle();
                } catch (RuntimeException | OutOfMemoryError failure) { frame.complete(null); }
                finally { ready.countDown(); }
            }
            @Override public void onFailure(int error) { frame.complete(null); ready.countDown(); }
        });
        boolean received = false;
        try {
            received = ready.await(timeoutMs, TimeUnit.MILLISECONDS);
            return received ? frame.getNow(null) : null;
        } finally {
            if (!received && !frame.cancel(false)) {
                Bitmap late = frame.getNow(null);
                if (late != null) late.recycle();
            }
        }
    }
    CapturedBitmap captureAppBitmap(String expectedPackage, long timeoutMs) throws InterruptedException {
        if (Build.VERSION.SDK_INT < 30) return null;
        try (CaptureTarget t = target(expectedPackage)) {
            if (t == null || Thread.currentThread().isInterrupted()) return null;
            Bitmap full = screenshot(timeoutMs);
            if (full == null) return null;
            try {
                if (!stillFocused(t)) return null;
                int height = full.getHeight();
                int bottom = t.imeTop > 0 ? Math.min(height, t.imeTop) : Math.round(height * .62f);
                Rect crop = new Rect(t.appRect);
                if (!crop.intersect(0, Math.round(height * .04f), full.getWidth(), bottom) || crop.width() < 32 || crop.height() < 32) return null;
                Bitmap region = Bitmap.createBitmap(full, crop.left, crop.top, crop.width(), crop.height());
                return new CapturedBitmap(region, Math.min(t.anchorY - crop.top, crop.height()), t.anchorX - crop.left);
            } finally { full.recycle(); }
        }
    }
}
