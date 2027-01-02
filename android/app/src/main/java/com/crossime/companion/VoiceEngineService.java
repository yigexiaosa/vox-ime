package com.crossime.companion;

import android.app.Service;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.*;
import android.os.Process;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicBoolean;
import com.crossime.companion.ScreenContextSanitizer.ScreenSnapshot;
import static com.crossime.companion.VoiceEngineProtocol.*;

public final class VoiceEngineService extends Service {
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Messenger input = new Messenger(new Handler(Looper.getMainLooper(), this::receive));
    private final ExecutorService inference = Executors.newSingleThreadExecutor();
    private final ExecutorService network = Executors.newFixedThreadPool(2);
    private LocalSenseVoiceEngine engine;
    private SecretPrefs settings;
    private Session active;
    private static final long IDLE_UNLOAD_MS = 10 * 60 * 1000L;
    private ScreenContextCollector collector;
    private final Runnable idleUnload = () -> { if (active == null) inference.execute(engine::close); };

    private final class Session {
        final long id;
        final Messenger client;
        final VoiceRouteMode route = settings.voiceRouteMode();
        final VoiceContext context;
        final LiveAsrSession speech = new LiveAsrSession(engine);
        final IBinder.DeathRecipient death = () -> main.post(() -> { if (active == this) cancel(); });
        final AtomicBoolean previewScheduled = new AtomicBoolean();
        volatile boolean cloudAsrReady;
        volatile Future<?> finishPreviewTask;

        void cancelLocalTail() {
            Future<?> task = finishPreviewTask;
            if (task != null) task.cancel(false);
        }

        final ContextEnrichMode enrichMode = settings.contextEnrichMode();
        final Future<ScreenSnapshot> screenFuture;
        volatile boolean finishing;
        boolean linked;
        long releasedAt;
        int queuedSamples;
        volatile boolean cancelled;
        Future<?> request;
        Session(long id, Messenger client, VoiceContext context) {
            this.id = id;
            this.client = client;
            this.context = context;
            screenFuture = route == VoiceRouteMode.LOCAL ? null : collector.captureAsync(enrichMode, context.appName);
        }
    }

    @Override public void onCreate() {
        super.onCreate();
        settings = new SecretPrefs(this);
        engine = new LocalSenseVoiceEngine(this);
        collector = new ScreenContextCollector(this);
        inference.execute(engine::preload);
        collector.warmupIfNeeded(settings.contextEnrichMode());
        main.postDelayed(idleUnload, IDLE_UNLOAD_MS);
    }
    @Override public IBinder onBind(Intent intent) { return input.getBinder(); }
    private boolean receive(Message message) {
        if (message.sendingUid < 0 || message.replyTo == null || getPackageManager().checkSignatures(
                Process.myUid(), message.sendingUid) != PackageManager.SIGNATURE_MATCH) return true;
        Bundle data = message.getData();
        long id = data.getLong(KEY_SESSION_ID);
        if (id == 0) return true;
        if (message.what == MSG_START) {
            start(id, message.replyTo, data);
            return true;
        }
        Session s = active;
        if (s == null || s.id != id || !s.client.equals(message.replyTo)) return true;
        if (message.what == MSG_CANCEL) cancel();
        else if (!s.finishing && message.what == MSG_FINISH) finish(s);
        else if (!s.finishing && message.what == MSG_AUDIO) {
            short[] pcm = data.getShortArray(KEY_PCM);
            if (pcm == null || pcm.length == 0 || pcm.length > 6400) { error(s, "录音数据异常"); return true; }
            double sum = 0.0;
            for (short sample : pcm) {
                double norm = sample / 32768.0;
                sum += norm * norm;
            }
            PipelineLiveBus.emitAudioLevel((float) Math.sqrt(sum / pcm.length));
            s.queuedSamples += pcm.length;
            if (s.speech.append(pcm, pcm.length) && s.previewScheduled.compareAndSet(false, true)) {
                inference.execute(() -> preview(s));
            }
            if (s.queuedSamples >= LiveAsrSession.LIMIT) finish(s);
        }
        return true;
    }
    private void postPreview(Session s, String text, int stage) {
        if (stage == 1) PipelineLiveBus.emitDraft(text);
        main.post(() -> {
            if (active != s || s.cancelled || (stage < 2 && s.cloudAsrReady)) return;
            reply(s, MSG_PREVIEW, text, "", null);
        });
    }
    private void preview(Session s) {
        do {
            if (s.cancelled || s.cloudAsrReady || s.finishing) return;
            try {
                String draft = s.speech.recognizeLatestPreview();
                if (draft != null && !s.cancelled) postPreview(s, draft, 1);
            } catch (RuntimeException failure) {
                main.post(() -> { if (!s.finishing) error(s, "本机识别失败"); });
                return;
            } finally { s.previewScheduled.set(false); }
        } while (!s.cancelled && !s.cloudAsrReady && !s.finishing && s.speech.shouldPreview()
                && s.previewScheduled.compareAndSet(false, true));
    }
    private void finishPreview(Session s) {
        if (s.cancelled || s.cloudAsrReady) return;
        try {
            String text = s.speech.finalizeLocal();
            if (LiveAsrSession.hasSpeech(text) && !s.cancelled) {
                postPreview(s, text, 1);
            }
        } catch (RuntimeException ignored) {
            // 松手后预览失败仍可使用云端定稿。
        }
    }
    private void start(long id, Messenger client, Bundle data) {
        cancel();
        String before = data.getString(KEY_BEFORE_CURSOR, ""), selected = data.getString(KEY_SELECTED_TEXT, "");
        String mode = data.getString(KEY_MODE, "");
        if (before.length() > 300 || selected.length() > 10000 || !mode.equals(selected.isEmpty() ? "dictation" : "rewrite")) {
            send(client, id, MSG_ERROR, "", "输入上下文无效", null);
            return;
        }
        main.removeCallbacks(idleUnload);
        inference.execute(engine::preload);
        Session s = new Session(id, client, new VoiceContext(data.getString(KEY_APP_NAME, ""), before, selected, mode));
        active = s;
        try { client.getBinder().linkToDeath(s.death, 0); s.linked = true; }
        catch (RemoteException e) { cancel(); return; }
        if (s.route == VoiceRouteMode.LOCAL) {
            if (s.context.rewrite()) error(s, "离线模式不支持改写，已保留选区");
            else if (!LocalSenseVoiceEngine.isModelReady(this)) error(s, "未找到本机模型");
            else PipelineLiveBus.emitRecordingStart();
        } else {
            PipelineLiveBus.emitRecordingStart();
        }
    }
    private void finish(Session s) {
        s.finishing = true;
        s.releasedAt = System.nanoTime();
        if (!s.speech.hasRecordedAudio() || !s.speech.speechStarted()) {
            error(s, "未检测到说话声");
            return;
        }
        String draft = s.speech.currentDraft();
        PipelineLiveBus.emitRefining();
        reply(s, MSG_REFINING, draft, "", null);
        if (active != s) return;
        if (s.route == VoiceRouteMode.LOCAL) {
            inference.execute(() -> {
                if (s.cancelled) return;
                try {
                    String text = s.speech.finalizeLocal();
                    VoiceResult result = new VoiceFinalizer(VoiceRouteMode.LOCAL, null, null).finalizeVoice(null, text, s.context);
                    PipelineLiveBus.emitDone(text, text, result.text, -1L, -1L, result.llmStatus);
                    main.post(() -> reply(s, MSG_DONE, result.text, result.notice, result));
                } catch (RuntimeException failure) { main.post(() -> error(s, "本机识别失败")); }
            });
        } else {
            byte[] wav = s.speech.recordedWav();
            if (!s.context.rewrite()) s.finishPreviewTask = inference.submit(() -> finishPreview(s));
            s.request = network.submit(() -> refine(s, draft, wav));
        }
    }
    private void refine(Session s, String draft, byte[] wav) {
        try {
            if (s.cancelled) return;
            VoiceFinalizer finalizer = settings.voiceFinalizer();
            if (s.route != settings.voiceRouteMode()) { main.post(() -> error(s, "语音配置已更改，请重试")); return; }
            if (s.cancelled) return;
            final long startNs = System.nanoTime();
            final long[] asrDoneNs = {0L};
            final long[] asrMsBox = {-1L};
            VoiceResult result = finalizer.finalizeVoice(wav, draft, s.context, () -> {
                VoiceContext enriched = ScreenContextCollector.awaitContext(s.context, s.screenFuture, s.releasedAt);
                if (s.cancelled || s.route != settings.voiceRouteMode()) throw new InterruptedException();
                return s.enrichMode == settings.contextEnrichMode() ? enriched : s.context;
            }, s.speech::finalizeLocal, (text, displayPreview) -> {
                s.cloudAsrReady = true;
                s.cancelLocalTail();
                asrDoneNs[0] = System.nanoTime();
                asrMsBox[0] = Math.max(1L, (asrDoneNs[0] - startNs) / 1_000_000L);
                PipelineLiveBus.emitCloudAsr(text, asrMsBox[0]);
                if (displayPreview) postPreview(s, text, 2);
            });
            long llmStartNs = asrDoneNs[0] > 0 ? asrDoneNs[0] : startNs;
            long llmMs = "ok".equals(result.llmStatus)
                    ? Math.max(1L, (System.nanoTime() - llmStartNs) / 1_000_000L) : -1L;
            String latestDraft = s.speech.currentDraft();
            PipelineLiveBus.emitDone(latestDraft.isEmpty() ? draft : latestDraft,
                    result.asrText, result.text, asrMsBox[0], llmMs, result.llmStatus);
            main.post(() -> reply(s, MSG_DONE, result.text, result.notice, result));
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            if (!s.cancelled) main.post(() -> error(s, "语音处理已中断"));
        } catch (RuntimeException e) { main.post(() -> error(s, "语音处理失败")); }
    }
    private boolean send(Messenger client, long id, int what, String text, String notice, VoiceResult result) {
        Message response = Message.obtain(null, what);
        Bundle data = response.getData();
        data.putLong(KEY_SESSION_ID, id);
        data.putString(KEY_TEXT, text);
        data.putString(KEY_NOTICE, notice);
        if (result != null) {
            data.putString(KEY_ASR_TEXT, result.asrText);
            data.putString(KEY_ROUTE_USED, result.routeUsed);
            data.putBoolean(KEY_REWRITE_FAILED, result.rewriteFailed);
        }
        try { client.send(response); return true; } catch (RemoteException gone) { return false; }
    }
    private void error(Session s, String notice) {
        PipelineLiveBus.emitIdle();
        reply(s, MSG_ERROR, "", notice, null);
    }
    private void reply(Session s, int what, String text, String notice, VoiceResult result) {
        if (active != s) return;
        if (!send(s.client, s.id, what, text, notice, result) || what == MSG_ERROR || what == MSG_DONE) cancel();
    }
    private void cancel() {
        Session s = active;
        active = null;
        if (s == null) return;
        s.cancelled = true;
        if (!s.finishing) PipelineLiveBus.emitIdle();
        s.cancelLocalTail();
        if (s.screenFuture != null) s.screenFuture.cancel(true);
        main.removeCallbacks(idleUnload);
        main.postDelayed(idleUnload, IDLE_UNLOAD_MS);
        if (s.linked) s.client.getBinder().unlinkToDeath(s.death, 0);
        if (s.request != null) s.request.cancel(true);
    }
    @Override public boolean onUnbind(Intent intent) { cancel(); return false; }
    @Override public void onDestroy() {
        cancel();
        main.removeCallbacks(idleUnload);
        collector.shutdown();
        network.shutdownNow();
        inference.execute(engine::close);
        inference.shutdown();
        super.onDestroy();
    }
}
