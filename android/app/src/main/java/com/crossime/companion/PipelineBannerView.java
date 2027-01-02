package com.crossime.companion;

import android.content.Context;
import android.graphics.*;
import android.text.InputType;
import android.view.*;
import android.view.inputmethod.EditorInfo;
import android.widget.*;
import java.util.Arrays;
import static android.view.ViewGroup.LayoutParams.*;
import static com.crossime.companion.VoxUi.*;

final class PipelineBannerView extends FrameLayout {
    interface OnManualRefine { void onRefineText(String text); }

    private final LinearLayout flowCard;
    private final LiveBarsView barsView;
    private final EditText draftInput;
    private final TextView draftSnapshot, draftBadge, asrTitle, asrBadge, asrText, llmTitle, llmBadge, finalText;
    private final TextView tryRefineBtn;
    private final VoxIconView checkIcon;

    private boolean isSample = true;
    private boolean asrEnabled = true;
    private boolean llmEnabled = true;
    private long probeAsrMs = -1L;
    private long probeLlmMs = -1L;
    private OnManualRefine refineListener;

    PipelineBannerView(Context ctx) {
        super(ctx);
        flowCard = card(ctx);
        int pad = dp(ctx, 16);
        flowCard.setPadding(pad, dp(ctx, 14), pad, dp(ctx, 14));

        // Stage 1: Editable 01 本地草稿 (pops up keyboard for live dictation OR manual refine test)
        LinearLayout h1 = stageHeader(ctx, "01", "本地草稿");
        draftBadge = badge(ctx, "示例", MINT, INK);
        h1.addView(draftBadge);
        tryRefineBtn = new TextView(ctx);
        tryRefineBtn.setText("试精校 ▶");
        tryRefineBtn.setTextSize(11);
        tryRefineBtn.setTypeface(Typeface.DEFAULT_BOLD);
        tryRefineBtn.setTextColor(INK);
        tryRefineBtn.setBackground(pill(ctx, PAPER, 11, 0xFFE2DDD3, 1));
        tryRefineBtn.setPadding(dp(ctx, 10), dp(ctx, 3), dp(ctx, 10), dp(ctx, 3));
        tryRefineBtn.setOnClickListener(v -> triggerManualRefine());
        LinearLayout.LayoutParams tryLp = new LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT);
        tryLp.leftMargin = dp(ctx, 6);
        h1.addView(tryRefineBtn, tryLp);
        flowCard.addView(h1, new LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT));

        draftInput = new EditText(ctx);
        draftInput.setHint("点此弹出键盘试说，或输入文字试精校…");
        draftInput.setHintTextColor(0xFF9A958C);
        draftInput.setText("这个怎么这么难额…");
        draftInput.setTextSize(14);
        draftInput.setTextColor(SUBTLE);
        draftInput.setMaxLines(2);
        draftInput.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE);
        draftInput.setHorizontallyScrolling(false);
        draftInput.setImeOptions(EditorInfo.IME_ACTION_SEND);
        draftInput.setBackground(pill(ctx, INSET, 11, BORDER, 1));
        draftInput.setPadding(dp(ctx, 12), dp(ctx, 8), dp(ctx, 12), dp(ctx, 8));
        draftInput.setOnFocusChangeListener((v, hasFocus) -> {
            if (hasFocus && isSample) {
                isSample = false;
                draftInput.setText("");
                draftInput.setTextColor(INK);
                draftBadge.setText("输入");
            }
        });
        draftInput.setOnEditorActionListener((v, actionId, event) -> {
            if (actionId == EditorInfo.IME_ACTION_SEND || actionId == EditorInfo.IME_ACTION_DONE) {
                triggerManualRefine();
                return true;
            }
            return false;
        });
        LinearLayout.LayoutParams d1Lp = new LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT);
        d1Lp.topMargin = dp(ctx, 6);
        flowCard.addView(draftInput, d1Lp);

        // Shown only when dictating directly into draftInput so we never mutate EditText mid-commit.
        draftSnapshot = label(ctx, "", 12, MUTED, false);
        draftSnapshot.setMaxLines(2);
        draftSnapshot.setVisibility(View.GONE);
        LinearLayout.LayoutParams snapLp = new LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT);
        snapLp.topMargin = dp(ctx, 4);
        flowCard.addView(draftSnapshot, snapLp);

        // Stage 2: 02 百炼千问
        LinearLayout h2 = stageHeader(ctx, "02", "百炼千问");
        asrTitle = (TextView) h2.getChildAt(1);
        asrBadge = badge(ctx, "示例", 0xFFB9D6FF, INK);
        h2.addView(asrBadge);
        LinearLayout.LayoutParams h2Lp = new LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT);
        h2Lp.topMargin = dp(ctx, 10);
        flowCard.addView(h2, h2Lp);

        asrText = stageBox(ctx, "这个怎么这么难啊", INSET, INK, false);
        flowCard.addView(asrText, boxLp(ctx));

        // Stage 3: 03 DeepSeek
        LinearLayout h3 = stageHeader(ctx, "03", "DeepSeek");
        llmTitle = (TextView) h3.getChildAt(1);
        llmBadge = badge(ctx, "示例", LIME, INK);
        h3.addView(llmBadge);
        LinearLayout.LayoutParams h3Lp = new LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT);
        h3Lp.topMargin = dp(ctx, 10);
        flowCard.addView(h3, h3Lp);

        LinearLayout finalRow = new LinearLayout(ctx);
        finalRow.setOrientation(LinearLayout.HORIZONTAL);
        finalRow.setGravity(Gravity.CENTER_VERTICAL);
        finalRow.setBackground(pill(ctx, 0xFFF5FADF, 11));
        finalRow.setPadding(dp(ctx, 12), dp(ctx, 9), dp(ctx, 12), dp(ctx, 9));
        finalText = label(ctx, "这个怎么这么难啊？", 14, INK, true);
        finalText.setMaxLines(3);
        finalRow.addView(finalText, new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f));
        checkIcon = new VoxIconView(ctx, "check", INK, 15);
        LinearLayout.LayoutParams ckLp = new LinearLayout.LayoutParams(dp(ctx, 18), dp(ctx, 18));
        ckLp.leftMargin = dp(ctx, 8);
        finalRow.addView(checkIcon, ckLp);
        flowCard.addView(finalRow, boxLp(ctx));

        addView(flowCard, new FrameLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT));

        // Live Bars Overlay (VSYNC 60/120fps animated while recording)
        barsView = new LiveBarsView(ctx);
        barsView.setVisibility(View.GONE);
        barsView.setAlpha(0f);
        addView(barsView, new FrameLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT));
    }

    private LinearLayout stageHeader(Context ctx, String num, String title) {
        LinearLayout row = new LinearLayout(ctx);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        TextView numTv = monoLabel(ctx, num, 11, MUTED, false);
        row.addView(numTv);
        TextView titleTv = label(ctx, title, 13, INK, true);
        LinearLayout.LayoutParams tlp = new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f);
        tlp.leftMargin = dp(ctx, 6);
        row.addView(titleTv, tlp);
        return row;
    }

    private TextView badge(Context ctx, String text, int bg, int fg) {
        TextView tv = label(ctx, text, 11, fg, true);
        tv.setGravity(Gravity.CENTER);
        tv.setBackground(pill(ctx, bg, 10));
        tv.setPadding(dp(ctx, 9), dp(ctx, 2), dp(ctx, 9), dp(ctx, 2));
        return tv;
    }

    private TextView stageBox(Context ctx, String text, int bg, int fg, boolean bold) {
        TextView tv = label(ctx, text, 14, fg, bold);
        tv.setMaxLines(2);
        tv.setBackground(pill(ctx, bg, 11));
        tv.setPadding(dp(ctx, 12), dp(ctx, 9), dp(ctx, 12), dp(ctx, 9));
        return tv;
    }

    private LinearLayout.LayoutParams boxLp(Context ctx) {
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT);
        lp.topMargin = dp(ctx, 5);
        return lp;
    }

    void setOnManualRefine(OnManualRefine listener) { this.refineListener = listener; }

    private void triggerManualRefine() {
        String text = draftInput.getText().toString().trim();
        if (text.isEmpty() || refineListener == null) return;
        isSample = false;
        draftSnapshot.setVisibility(View.GONE);
        draftInput.setTextColor(INK);
        draftBadge.setText("手输");
        asrBadge.setText("跳过");
        asrText.setText("直接精校手动输入");
        llmBadge.setText("精校中…");
        finalText.setText("正在请求模型精校…");
        checkIcon.setVisibility(View.INVISIBLE);
        refineListener.onRefineText(text);
    }

    void setServiceMeta(boolean asrOn, String asrLabel, boolean llmOn, String llmLabel) {
        this.asrEnabled = asrOn;
        this.llmEnabled = llmOn;
        asrTitle.setText(asrLabel);
        llmTitle.setText(llmLabel);
        if (isSample) {
            asrBadge.setText(asrOn ? (probeAsrMs > 0 ? probeAsrMs + " ms" : "示例") : "已关闭");
            llmBadge.setText(llmOn ? (probeLlmMs > 0 ? probeLlmMs + " ms" : "示例") : "已关闭");
        }
    }

    void setProbeLatency(boolean asr, long ms) {
        if (asr) {
            probeAsrMs = ms;
            if (isSample || "就绪".equals(asrBadge.getText().toString())) asrBadge.setText(ms + " ms");
        } else {
            probeLlmMs = ms;
            if (isSample || "就绪".equals(llmBadge.getText().toString())) llmBadge.setText(ms + " ms");
        }
    }

    void showRecording() {
        isSample = false;
        barsView.startRecording();
        barsView.setVisibility(View.VISIBLE);
        barsView.animate().cancel();
        barsView.animate().alpha(1f).setDuration(160).start();
    }

    void pushAudioLevel(float rms) {
        barsView.pushLevel(rms);
    }

    void updateDraft(String text) {
        isSample = false;
        barsView.setLiveDraft(text);
        if (!draftInput.hasFocus()) {
            draftInput.setText(text);
            draftInput.setTextColor(SUBTLE);
            draftSnapshot.setVisibility(View.GONE);
        }
        draftBadge.setText("实时");
    }

    void showRefining() {
        isSample = false;
        hideBars();
        draftBadge.setText("实时");
        asrBadge.setText(asrEnabled ? "识别中…" : "已关闭");
        asrText.setText(asrEnabled ? "正在云端转写…" : "仅本机");
        llmBadge.setText(llmEnabled ? "精校中…" : "已关闭");
        finalText.setText(llmEnabled ? "等待文字精校…" : "—");
        checkIcon.setVisibility(View.INVISIBLE);
    }

    void updateCloudAsr(String text, long asrMs) {
        isSample = false;
        hideBars();
        asrText.setText(text);
        asrBadge.setText(asrMs > 0 ? asrMs + " ms" : "完成");
    }

    void showDone(PipelineLiveBus.Snapshot snap) {
        isSample = false;
        hideBars();
        // Never call draftInput.setText while focused; fcitx5 verifies cursor & composing text on commit.
        if (!snap.draft.isEmpty()) {
            if (draftInput.hasFocus()) {
                draftSnapshot.setText("草稿原文：" + snap.draft);
                draftSnapshot.setVisibility(View.VISIBLE);
            } else {
                draftInput.setText(snap.draft);
                draftInput.setTextColor(SUBTLE);
                draftSnapshot.setVisibility(View.GONE);
            }
        }
        draftBadge.setText("实时");
        asrText.setText(snap.asr.isEmpty() ? "—" : snap.asr);
        asrBadge.setText(snap.asrMs > 0 ? snap.asrMs + " ms" : (asrEnabled ? "本机" : "已关闭"));
        finalText.setText(snap.finalText.isEmpty() ? "—" : snap.finalText);
        if ("direct".equals(snap.llmStatus)) llmBadge.setText("直出");
        else if ("skipped".equals(snap.llmStatus)) llmBadge.setText("跳过");
        else if (snap.llmMs > 0) llmBadge.setText(snap.llmMs + " ms");
        else llmBadge.setText(llmEnabled ? "未改" : "已关闭");
        checkIcon.setVisibility(snap.finalText.isEmpty() ? View.INVISIBLE : View.VISIBLE);
    }

    void showManualRefineResult(String refined, long llmMs, String status) {
        isSample = false;
        hideBars();
        if ("direct".equals(status)) llmBadge.setText("直出");
        else if ("ok".equals(status)) llmBadge.setText(llmMs + " ms");
        else llmBadge.setText(status);
        finalText.setText(refined);
        checkIcon.setVisibility("ok".equals(status) || "direct".equals(status) ? View.VISIBLE : View.INVISIBLE);
    }

    void showIdle() {
        hideBars();
    }

    private void hideBars() {
        barsView.stopAnimating();
        if (barsView.getVisibility() == View.VISIBLE) {
            barsView.animate().cancel();
            barsView.animate().alpha(0f).setDuration(160).withEndAction(() -> barsView.setVisibility(View.GONE)).start();
        }
    }

    private static final class LiveBarsView extends View {
        private static final int COUNT = 48;
        private static final float SHIFT_INTERVAL_SEC = 0.032f;
        private final float[] bars = new float[COUNT];
        private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private String liveDraft = "";
        private volatile float targetLevel = 0.1f;
        private float smoothLevel = 0.1f;
        private float wavePhase = 0f;
        private float shiftAccum = 0f;
        private long lastFrameNs = 0L;
        private boolean animating = false;

        private final Runnable frameLoop = new Runnable() {
            @Override public void run() {
                if (!animating) return;
                long now = System.nanoTime();
                float dt = lastFrameNs == 0L ? 0.016f : Math.min(0.05f, (now - lastFrameNs) / 1_000_000_000f);
                lastFrameNs = now;

                float target = targetLevel;
                float rate = target > smoothLevel ? 22f : 9f;
                smoothLevel += (target - smoothLevel) * Math.min(1f, dt * rate);
                wavePhase += dt * (7.5f + smoothLevel * 12f);
                shiftAccum += dt;
                while (shiftAccum >= SHIFT_INTERVAL_SEC) {
                    shiftAccum -= SHIFT_INTERVAL_SEC;
                    System.arraycopy(bars, 1, bars, 0, COUNT - 1);
                    float mod = 0.62f + 0.38f * (float) Math.abs(Math.sin(wavePhase));
                    float ripple = 0.85f + 0.15f * (float) Math.sin(wavePhase * 1.9f);
                    bars[COUNT - 1] = Math.max(0.08f, Math.min(1.0f, smoothLevel * mod * ripple));
                }
                invalidate();
                postOnAnimation(this);
            }
        };

        LiveBarsView(Context ctx) {
            super(ctx);
            Arrays.fill(bars, 0.09f);
        }

        void startRecording() {
            Arrays.fill(bars, 0.09f);
            targetLevel = 0.1f;
            smoothLevel = 0.1f;
            wavePhase = 0f;
            shiftAccum = 0f;
            lastFrameNs = 0L;
            liveDraft = "";
            if (!animating) {
                animating = true;
                postOnAnimation(frameLoop);
            }
            invalidate();
        }

        void stopAnimating() {
            animating = false;
            removeCallbacks(frameLoop);
        }

        @Override protected void onDetachedFromWindow() {
            stopAnimating();
            super.onDetachedFromWindow();
        }

        void setLiveDraft(String text) {
            liveDraft = text == null ? "" : text;
        }

        void pushLevel(float rms) {
            targetLevel = (float) Math.min(1.0, Math.max(0.08, Math.pow(Math.max(0f, rms) * 6.5, 0.68)));
        }

        @Override protected void onDraw(Canvas canvas) {
            float w = getWidth(), h = getHeight();
            float r = dpf(getContext(), 22);
            paint.setColor(INK);
            paint.setStyle(Paint.Style.FILL);
            canvas.drawRoundRect(0, 0, w, h, r, r, paint);

            float padX = dpf(getContext(), 20);
            float usable = Math.max(60f, w - padX * 2f);
            float step = usable / COUNT;
            float barW = Math.max(dpf(getContext(), 2.2f), Math.min(dpf(getContext(), 3.6f), step * 0.5f));
            float cy = h * 0.46f;
            float maxH = Math.min(h * 0.48f, dpf(getContext(), 84));
            float frac = shiftAccum / SHIFT_INTERVAL_SEC;

            paint.setColor(0xFF262629);
            canvas.drawRect(padX, cy - 0.5f, w - padX, cy + 0.5f, paint);

            for (int i = 0; i < COUNT; i++) {
                float cur = bars[i];
                float next = (i + 1 < COUNT) ? bars[i + 1] : cur;
                float amp = cur + (next - cur) * frac;
                float bh = Math.max(dpf(getContext(), 5), amp * maxH);
                float x = padX + i * step + (step - barW) / 2f;
                int col = i < COUNT / 3 ? MINT : (i < (2 * COUNT) / 3 ? COBALT : LIME);
                paint.setColor(col);
                canvas.drawRoundRect(x, cy - bh / 2f, x + barW, cy + bh / 2f, barW / 2f, barW / 2f, paint);
            }

            paint.setColor(MINT);
            paint.setTextSize(dpf(getContext(), 12));
            String caption = liveDraft.isEmpty() ? "●  正在听写，松手后自动精校…" : "草稿：" + liveDraft;
            canvas.drawText(caption, padX, h - dpf(getContext(), 20), paint);
        }
    }
}
