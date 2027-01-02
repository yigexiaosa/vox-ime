package com.crossime.companion;

import android.Manifest;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.inputmethodservice.InputMethodService;
import android.media.*;
import android.os.*;
import android.text.*;
import android.view.*;
import android.view.inputmethod.*;
import android.widget.*;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.*;
import static android.view.ViewGroup.LayoutParams.*;

public final class VoiceInputMethodService extends InputMethodService {
    private static final int PAPER = 0xFFF3EFEA, INK = 0xFF111111, LIME = 0xFFDAEF68, LIME_SOFT = 0xFFF1F7CC;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService microphone = Executors.newSingleThreadExecutor();
    private final ExecutorService inference = Executors.newSingleThreadExecutor();
    private final ExecutorService network = Executors.newCachedThreadPool();
    private LocalSenseVoiceEngine engine;
    private ScreenContextCollector collector;
    private SecretPrefs settings;
    private TextView route, mode, status, preview;
    private ProgressBar meter;
    private Button action, cancel, undo, delete, enter;
    private Session current;
    private String lastCommitted = "", replaced = "";
    private int generation;
    private boolean visible, blocked;

    private final class Session {
        final int id = ++generation;
        final InputConnection editor;
        final VoiceContext context;
        final LiveAsrSession speech = new LiveAsrSession(engine);
        final VoiceRouteMode routeMode = settings.voiceRouteMode();
        final AtomicBoolean previewScheduled = new AtomicBoolean();
        volatile boolean cloudAsrReady;
        volatile Future<?> finishPreviewTask;

        void cancelLocalTail() {
            Future<?> task = finishPreviewTask;
            if (task != null) task.cancel(false);
        }

        final ContextEnrichMode enrichMode = settings.contextEnrichMode();
        final Future<ScreenContextSanitizer.ScreenSnapshot> screenFuture;
        volatile boolean cancelled, stopping;
        volatile long releasedAt;
        volatile AudioRecord recorder;
        volatile Future<?> request;
        String composing = "";
        Session(InputConnection editor, VoiceContext context) {
            this.editor = editor;
            this.context = context;
            screenFuture = routeMode == VoiceRouteMode.LOCAL ? null : collector.captureAsync(enrichMode, context.appName);
        }
        void stop() {
            if (!stopping) releasedAt = System.nanoTime();
            stopping = true;
            AudioRecord active = recorder;
            if (active != null) {
                try { active.stop(); } catch (IllegalStateException ignored) {}
            }
        }
    }
    @Override public void onCreate() {
        super.onCreate();
        settings = new SecretPrefs(this);
        engine = new LocalSenseVoiceEngine(this);
        collector = new ScreenContextCollector(this);
    }
    @Override public boolean onEvaluateFullscreenMode() { return false; }
    @Override public boolean onEvaluateInputViewShown() { return true; }
    private int dp(int value) { return Math.round(getResources().getDisplayMetrics().density * value); }
    private GradientDrawable background(int color) {
        GradientDrawable shape = new GradientDrawable();
        shape.setColor(color);
        shape.setCornerRadius(dp(12));
        return shape;
    }
    private LinearLayout row(LinearLayout parent) {
        LinearLayout line = new LinearLayout(this);
        line.setGravity(Gravity.CENTER_VERTICAL);
        parent.addView(line, MATCH_PARENT, WRAP_CONTENT);
        return line;
    }
    private TextView label(LinearLayout line, boolean chip) {
        TextView text = new TextView(this);
        text.setTextColor(INK);
        text.setTextSize(13);
        text.setPadding(dp(10), dp(4), dp(10), dp(4));
        if (chip) text.setBackground(background(LIME_SOFT));
        LinearLayout.LayoutParams layout = new LinearLayout.LayoutParams(chip ? WRAP_CONTENT : 0, WRAP_CONTENT, chip ? 0 : 1);
        layout.setMarginEnd(dp(4));
        line.addView(text, layout);
        return text;
    }
    private Button button(LinearLayout line, String title, float weight, Runnable click) {
        Button key = new Button(this);
        key.setAllCaps(false);
        key.setText(title);
        key.setTextSize(weight > 1 ? 16 : 14);
        key.setTextColor(weight > 1 ? Color.WHITE : INK);
        key.setBackground(background(weight > 1 ? INK : Color.WHITE));
        key.setPadding(0, 0, 0, 0);
        key.setOnClickListener(v -> click.run());
        LinearLayout.LayoutParams layout = new LinearLayout.LayoutParams(0, dp(48), weight);
        layout.setMargins(dp(3), dp(6), dp(3), 0);
        line.addView(key, layout);
        return key;
    }
    @Override public View onCreateInputView() {
        LinearLayout panel = new LinearLayout(this);
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setBackgroundColor(PAPER);
        panel.setPadding(dp(12), dp(12), dp(12), dp(12));
        LinearLayout header = row(panel);
        route = label(header, true);
        mode = label(header, true);
        status = label(header, false);
        preview = new TextView(this);
        preview.setTextSize(17);
        preview.setTextColor(INK);
        preview.setLines(3);
        preview.setEllipsize(TextUtils.TruncateAt.END);
        preview.setGravity(Gravity.CENTER_VERTICAL);
        preview.setPadding(dp(8), dp(6), dp(8), dp(6));
        panel.addView(preview, MATCH_PARENT, WRAP_CONTENT);
        meter = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        meter.setProgressTintList(android.content.res.ColorStateList.valueOf(INK));
        panel.addView(meter, MATCH_PARENT, dp(5));
        LinearLayout controls = row(panel);
        action = button(controls, "开始说话", 2, this::primary);
        cancel = button(controls, "取消", 1, () -> abandon("已取消"));
        LinearLayout keys = row(panel);
        undo = button(keys, "撤销", 1, this::undoCommit);
        delete = button(keys, "退格", 1, () -> sendDownUpKeyEvents(KeyEvent.KEYCODE_DEL));
        enter = button(keys, "回车", 1, () -> sendKeyChar('\n'));
        button(keys, "切回键盘", 1, this::switchBack);
        return panel;
    }
    private static boolean isSensitiveField(EditorInfo info) {
        if (info == null || info.inputType == InputType.TYPE_NULL || (info.imeOptions & EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING) != 0) return true;
        int type = info.inputType & InputType.TYPE_MASK_CLASS;
        int variation = info.inputType & InputType.TYPE_MASK_VARIATION;
        return (type == InputType.TYPE_CLASS_TEXT && (variation == InputType.TYPE_TEXT_VARIATION_PASSWORD
                || variation == InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD || variation == InputType.TYPE_TEXT_VARIATION_WEB_PASSWORD))
                || (type == InputType.TYPE_CLASS_NUMBER && variation == InputType.TYPE_NUMBER_VARIATION_PASSWORD);
    }
    private boolean permitted() { return checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED; }
    private void controls(String message) {
        if (status == null) return;
        status.setText(message);
        boolean idle = current == null;
        action.setEnabled(!blocked && (idle || !current.stopping));
        action.setText(idle ? (permitted() ? "开始说话" : "去授权麦克风") : (current.stopping ? "正在整理…" : "说完了"));
        cancel.setEnabled(!idle);
        undo.setEnabled(idle && !lastCommitted.isEmpty() && !blocked);
        delete.setEnabled(idle);
        enter.setEnabled(idle);
        if (idle) meter.setProgress(0);
        for (Button button : new Button[]{action, cancel, undo, delete, enter}) button.setAlpha(button.isEnabled() ? 1f : .45f);
    }
    @Override public void onStartInput(EditorInfo info, boolean restarting) {
        abandon("");
        lastCommitted = replaced = "";
        super.onStartInput(info, restarting);
        blocked = isSensitiveField(info);
    }
    @Override public void onStartInputView(EditorInfo info, boolean restarting) {
        super.onStartInputView(info, restarting);
        boolean entering = !visible;
        visible = true;
        blocked = isSensitiveField(info);
        route.setText(settings.voiceRouteMode().label);
        mode.setText("听写");
        preview.setText("");
        controls(blocked ? "敏感输入框已禁用语音" : permitted() ? "准备就绪" : "请先允许录音");
        if (entering && !blocked && permitted() && settings.voiceAutoStart()) startRecording();
    }
    private void primary() {
        if (blocked) return;
        if (!permitted()) {
            startActivity(new Intent(this, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
        } else if (current == null) startRecording();
        else { current.stop(); controls("正在整理…"); }
    }
    private static String string(CharSequence value) { return value == null ? "" : value.toString(); }
    private void startRecording() {
        InputConnection editor = getCurrentInputConnection();
        EditorInfo info = getCurrentInputEditorInfo();
        if (!visible || editor == null || isSensitiveField(info) || !permitted() || current != null) return;
        if (settings.voiceRouteMode() == VoiceRouteMode.LOCAL && !LocalSenseVoiceEngine.isModelReady(this)) {
            controls("请先安装本机模型"); return;
        }
        String selected = string(editor.getSelectedText(0));
        if (selected.length() > 10000 || (!selected.isEmpty() && selected.trim().isEmpty())) { controls("请调整选区范围"); return; }
        if (!selected.isEmpty() && settings.voiceRouteMode() == VoiceRouteMode.LOCAL) { controls("离线模式不支持改写"); return; }
        VoiceContext context = new VoiceContext(string(info.packageName), string(editor.getTextBeforeCursor(300, 0)), selected,
                selected.isEmpty() ? "dictation" : "rewrite");
        inference.execute(engine::preload);
        Session session = new Session(editor, context);
        current = session;
        mode.setText(context.rewrite() ? "改写选区" : "听写");
        route.setText(session.routeMode.label);
        preview.setText("");
        preview.setHint(context.rewrite() ? "说出修改要求，原文会保留到改写成功" : "请说话，结束时点「说完了」");
        controls(LocalSenseVoiceEngine.isModelReady(this) ? "正在听…" : "仅云端 · 正在听…");
        PipelineLiveBus.emitRecordingStart();
        microphone.execute(() -> capture(session));
    }
    private boolean active(Session s) {
        return visible && current == s && generation == s.id && !s.cancelled && getCurrentInputConnection() == s.editor
                && !isSensitiveField(getCurrentInputEditorInfo());
    }
    private void capture(Session s) {
        int total = 0;
        AudioRecord recorder = null;
        try {
            if (s.cancelled || s.stopping) { main.post(() -> { if (current == s) abandon("未录到声音"); }); return; }
            int minimum = AudioRecord.getMinBufferSize(PauseDetector.RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
            if (minimum <= 0) throw new IllegalStateException();
            recorder = new AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, PauseDetector.RATE,
                    AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, Math.max(6400, minimum * 2));
            if (recorder.getState() != AudioRecord.STATE_INITIALIZED) throw new IllegalStateException();
            s.recorder = recorder;
            if (!s.stopping) recorder.startRecording();
            short[] buffer = new short[PauseDetector.FRAME * 4];
            while (!s.stopping && total < LiveAsrSession.LIMIT) {
                int count = recorder.read(buffer, 0, Math.min(buffer.length, LiveAsrSession.LIMIT - total));
                if (s.stopping && count <= 0) break;
                if (count <= 0) throw new IllegalStateException();
                total += count;
                double sum = 0.0;
                for (int i = 0; i < count; i++) {
                    double norm = buffer[i] / 32768.0;
                    sum += norm * norm;
                }
                PipelineLiveBus.emitAudioLevel((float) Math.sqrt(sum / count));
                boolean previewDue = s.speech.append(buffer, count);
                int level = Math.min(100, Math.max(0, (int)((s.speech.detector.lastLevelDb() + 60) * 2)));
                main.post(() -> { if (active(s) && !s.stopping) meter.setProgress(level); });
                if (previewDue && s.previewScheduled.compareAndSet(false, true)) inference.execute(() -> process(s));
            }
        } catch (RuntimeException error) {
            if (!s.stopping) {
                main.post(() -> { if (current == s) abandon("录音失败，请检查权限或麦克风占用"); });
                return;
            }
        } finally {
            s.recorder = null;
            if (recorder != null) recorder.release();
        }
        if (s.cancelled) return;
        if (!s.stopping) s.releasedAt = System.nanoTime();
        s.stopping = true;
        main.post(() -> { if (active(s)) controls("正在整理…"); });
        finishRecording(s);
    }
    private void process(Session s) {
        do {
            if (s.cancelled || s.cloudAsrReady || s.stopping) return;
            try {
                String text = s.speech.recognizeLatestPreview();
                if (text != null && !s.cancelled) showDraft(s, text, 1);
            } catch (RuntimeException failure) {
                main.post(() -> { if (active(s) && !s.stopping) abandon("本机识别失败"); });
                return;
            } finally { s.previewScheduled.set(false); }
        } while (!s.cancelled && !s.cloudAsrReady && !s.stopping && s.speech.shouldPreview()
                && s.previewScheduled.compareAndSet(false, true));
    }
    private void finishPreview(Session s) {
        if (s.cancelled || s.cloudAsrReady) return;
        try {
            String text = s.speech.finalizeLocal();
            if (LiveAsrSession.hasSpeech(text) && !s.cancelled) showDraft(s, text, 1);
        } catch (RuntimeException ignored) {
            // 松手后预览失败仍可使用云端定稿。
        }
    }
    private void showDraft(Session s, String text, int stage) {
        if (stage == 1) PipelineLiveBus.emitDraft(text);
        main.post(() -> {
            if (!active(s) || (stage < 2 && s.cloudAsrReady)) return;
            if (stage >= 2) controls("已转写，正在精校…");
            preview.setText(text);
            if (s.context.rewrite() || text.equals(s.composing)) return;
            if (!editorMatches(s)) { abandon("光标已改变"); return; }
            if (s.editor.setComposingText(text, 1)) s.composing = text;
        });
    }
    private boolean editorMatches(Session s) {
        if (!string(s.editor.getSelectedText(0)).equals(s.context.selectedText)) return false;
        String expected = s.context.beforeCursor + s.composing;
        return expected.isEmpty() || expected.equals(string(s.editor.getTextBeforeCursor(expected.length(), 0)));
    }
    private void finishRecording(Session s) {
        if (s.cancelled) return;
        if (!s.speech.hasRecordedAudio() || !s.speech.speechStarted()) {
            main.post(() -> { if (current == s) abandon("未检测到说话声"); }); return;
        }
        String draft = s.speech.currentDraft();
        if (s.cancelled) return;
        PipelineLiveBus.emitRefining();
        if (s.routeMode != VoiceRouteMode.LOCAL) s.finishPreviewTask = inference.submit(() -> finishPreview(s));
        s.request = network.submit(() -> {
            if (s.cancelled || settings.voiceRouteMode() != s.routeMode) {
                main.post(() -> { if (current == s) abandon("语音模式已改变"); }); return;
            }
            try {
                final long startNs = System.nanoTime();
                final long[] asrDoneNs = {0L};
                final long[] asrMsBox = {-1L};
                VoiceFinalizer finalizer = settings.voiceFinalizer();
                byte[] wav = s.routeMode == VoiceRouteMode.LOCAL ? null : s.speech.recordedWav();
                VoiceResult result = finalizer.finalizeVoice(wav, draft, s.context, () -> {
                    VoiceContext enriched = ScreenContextCollector.awaitContext(s.context, s.screenFuture, s.releasedAt);
                    if (s.cancelled || settings.voiceRouteMode() != s.routeMode) throw new InterruptedException();
                    return s.enrichMode == settings.contextEnrichMode() ? enriched : s.context;
                }, s.speech::finalizeLocal, (text, displayPreview) -> {
                    s.cloudAsrReady = true;
                    s.cancelLocalTail();
                    asrDoneNs[0] = System.nanoTime();
                    asrMsBox[0] = Math.max(1L, (asrDoneNs[0] - startNs) / 1_000_000L);
                    PipelineLiveBus.emitCloudAsr(text, asrMsBox[0]);
                    if (displayPreview) showDraft(s, text, 2);
                });
                long llmStartNs = asrDoneNs[0] > 0 ? asrDoneNs[0] : startNs;
                long llmMs = "ok".equals(result.llmStatus)
                        ? Math.max(1L, (System.nanoTime() - llmStartNs) / 1_000_000L) : -1L;
                String latestDraft = s.speech.currentDraft();
                PipelineLiveBus.emitDone(latestDraft.isEmpty() ? draft : latestDraft,
                        result.asrText, result.text, asrMsBox[0], llmMs, result.llmStatus);
                main.post(() -> commit(s, result));
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
                main.post(() -> { if (current == s) abandon("语音处理已中断"); });
            } catch (RuntimeException error) { main.post(() -> { if (current == s) abandon("语音处理失败"); }); }
        });
    }
    private void commit(Session s, VoiceResult result) {
        if (!active(s)) { if (current == s) abandon("输入框已切换"); return; }
        if (result.rewriteFailed || result.text.isEmpty()) { abandon(result.notice); return; }
        if (!editorMatches(s)) { abandon("选区或光标已改变，未写入"); return; }
        if (!s.editor.commitText(result.text, 1)) { abandon("输入框拒绝写入"); return; }
        s.composing = "";
        lastCommitted = result.text;
        replaced = s.context.selectedText;
        current = null;
        preview.setText(result.text);
        controls(result.notice);
        if (settings.voiceAutoReturn()) switchBack();
    }
    private void undoCommit() {
        InputConnection editor = getCurrentInputConnection();
        if (current != null || editor == null || lastCommitted.isEmpty() || isSensitiveField(getCurrentInputEditorInfo())) return;
        if (!string(editor.getSelectedText(0)).isEmpty() || !lastCommitted.equals(string(editor.getTextBeforeCursor(lastCommitted.length(), 0)))) {
            controls("光标或内容已改变，未撤销"); return;
        }
        editor.beginBatchEdit();
        try {
            if (!editor.deleteSurroundingText(lastCommitted.length(), 0)) { controls("撤销失败"); return; }
            if (!replaced.isEmpty() && !editor.commitText(replaced, 1)) { editor.commitText(lastCommitted, 1); controls("恢复失败"); return; }
        } finally { editor.endBatchEdit(); }
        lastCommitted = replaced = "";
        preview.setText("");
        controls("已撤销");
    }
    private void abandon(String notice) {
        Session s = current;
        current = null;
        generation++;
        if (s != null) {
            PipelineLiveBus.emitIdle();
            s.cancelled = true;
            s.cancelLocalTail();
            if (s.screenFuture != null) s.screenFuture.cancel(true);
            s.stop();
            Future<?> request = s.request;
            if (request != null) request.cancel(true);
            if (!s.composing.isEmpty() && getCurrentInputConnection() == s.editor && !isSensitiveField(getCurrentInputEditorInfo())) {
                if (editorMatches(s)) s.editor.setComposingText("", 1);
                s.editor.finishComposingText();
            }
        }
        if (preview != null) { preview.setText(""); preview.setHint(""); }
        controls(notice);
    }
    private void switchBack() {
        abandon("");
        if (!switchToPreviousInputMethod()) getSystemService(InputMethodManager.class).showInputMethodPicker();
    }
    private void leave() {
        visible = false;
        lastCommitted = replaced = "";
        abandon("");
    }
    @Override public void onWindowHidden() { leave(); super.onWindowHidden(); }
    @Override public void onFinishInputView(boolean finishingInput) { leave(); super.onFinishInputView(finishingInput); }
    @Override public void onFinishInput() { leave(); super.onFinishInput(); }
    @Override public void onDestroy() {
        leave();
        collector.shutdown();
        microphone.shutdownNow();
        network.shutdownNow();
        inference.execute(engine::close);
        inference.shutdown();
        super.onDestroy();
    }
}
