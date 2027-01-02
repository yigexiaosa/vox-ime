package com.crossime.companion;

import android.animation.ValueAnimator;
import android.content.Context;
import android.graphics.*;
import android.graphics.drawable.GradientDrawable;
import android.text.InputType;
import android.view.*;
import android.view.animation.DecelerateInterpolator;
import android.view.inputmethod.EditorInfo;
import android.widget.*;
import java.util.*;
import static android.view.ViewGroup.LayoutParams.*;

final class VoxUi {
    static final int PAPER = 0xFFF3EFEA;
    static final int INK = 0xFF111111;
    static final int WHITE = 0xFFFFFFFF;
    static final int LIME = 0xFFDAEF68;
    static final int LIME_SOFT = 0xFFF1F7CC;
    static final int LIME_TEXT = 0xFF4D6100;
    static final int LIME_ACCENT = 0xFF7D9B00;
    static final int MINT = 0xFF46ED93;
    static final int MINT_SOFT = 0xFFE7FAF1;
    static final int MINT_TEXT = 0xFF0F766E;
    static final int COBALT = 0xFF609DFF;
    static final int COBALT_SOFT = 0xFFEBF2FF;
    static final int COBALT_TEXT = 0xFF1D5FD6;
    static final int INSET = 0xFFF6F3EE;
    static final int EDITOR_BG = 0xFFFAF8F5;
    static final int BORDER = 0xFFE4DFD6;
    static final int CARD_BORDER = 0xFFEAE5DC;
    static final int TRACK = 0xFFE8E3DA;
    static final int MUTED = 0xFF6E6A62;
    static final int SUBTLE = 0xFF545458;
    static final int SYNC_GREEN = 0xFF16A34A;
    static final int ERROR_RED = 0xFFC83E32;

    private VoxUi() {}

    static int dp(Context ctx, float value) {
        return Math.round(value * ctx.getResources().getDisplayMetrics().density);
    }

    static float dpf(Context ctx, float value) {
        return value * ctx.getResources().getDisplayMetrics().density;
    }

    static int lerpColor(int a, int b, float t) {
        float k = Math.max(0f, Math.min(1f, t));
        int ca = Math.round(Color.alpha(a) + (Color.alpha(b) - Color.alpha(a)) * k);
        int cr = Math.round(Color.red(a) + (Color.red(b) - Color.red(a)) * k);
        int cg = Math.round(Color.green(a) + (Color.green(b) - Color.green(a)) * k);
        int cb = Math.round(Color.blue(a) + (Color.blue(b) - Color.blue(a)) * k);
        return Color.argb(ca, cr, cg, cb);
    }

    static GradientDrawable pill(Context ctx, int fill, float radiusDp) {
        return pill(ctx, fill, radiusDp, 0, 0);
    }

    static GradientDrawable pill(Context ctx, int fill, float radiusDp, int strokeColor, float strokeDp) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(fill);
        d.setCornerRadius(dpf(ctx, radiusDp));
        if (strokeDp > 0 && strokeColor != 0) {
            d.setStroke(Math.max(1, dp(ctx, strokeDp)), strokeColor);
        }
        return d;
    }

    static LinearLayout card(Context ctx) {
        LinearLayout box = new LinearLayout(ctx);
        box.setOrientation(LinearLayout.VERTICAL);
        int pad = dp(ctx, 18);
        box.setPadding(pad, dp(ctx, 16), pad, dp(ctx, 16));
        box.setBackground(pill(ctx, WHITE, 22, CARD_BORDER, 1));
        return box;
    }

    static View divider(Context ctx) {
        View line = new View(ctx);
        line.setBackgroundColor(0xFFECE7DF);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(MATCH_PARENT, Math.max(1, dp(ctx, 1)));
        lp.topMargin = dp(ctx, 12);
        lp.bottomMargin = dp(ctx, 10);
        line.setLayoutParams(lp);
        return line;
    }

    static TextView label(Context ctx, String text, float sp, int color, boolean bold) {
        TextView tv = new TextView(ctx);
        tv.setText(text);
        tv.setTextSize(sp);
        tv.setTextColor(color);
        if (bold) tv.setTypeface(Typeface.DEFAULT_BOLD);
        return tv;
    }

    static TextView monoLabel(Context ctx, String text, float sp, int color, boolean bold) {
        TextView tv = label(ctx, text, sp, color, bold);
        tv.setTypeface(Typeface.MONOSPACE, bold ? Typeface.BOLD : Typeface.NORMAL);
        return tv;
    }

    static TextView pillButton(Context ctx, String title, boolean primary, View.OnClickListener click) {
        TextView btn = new TextView(ctx);
        btn.setText(title);
        btn.setTextSize(13);
        btn.setTypeface(Typeface.DEFAULT_BOLD);
        btn.setGravity(Gravity.CENTER);
        btn.setTextColor(primary ? WHITE : INK);
        btn.setBackground(primary ? pill(ctx, INK, 18) : pill(ctx, PAPER, 16, 0xFFE2DDD3, 1));
        btn.setPadding(dp(ctx, 16), dp(ctx, 9), dp(ctx, 16), dp(ctx, 9));
        btn.setMinHeight(dp(ctx, 36));
        btn.setOnClickListener(click);
        return btn;
    }

    static EditText insetInput(Context ctx, String hint, String value, boolean mono, boolean secret) {
        EditText edit = new EditText(ctx);
        edit.setHint(hint);
        edit.setHintTextColor(0xFF9A958C);
        edit.setText(value);
        edit.setTextSize(14);
        edit.setTextColor(INK);
        edit.setSingleLine(true);
        if (mono) edit.setTypeface(Typeface.MONOSPACE);
        edit.setBackground(pill(ctx, INSET, 12, BORDER, 1));
        edit.setPadding(dp(ctx, 12), dp(ctx, 10), dp(ctx, 12), dp(ctx, 10));
        edit.setMinHeight(dp(ctx, 42));
        edit.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
                | (secret ? InputType.TYPE_TEXT_VARIATION_PASSWORD : InputType.TYPE_TEXT_VARIATION_URI));
        if (secret) {
            edit.setSaveEnabled(false);
            edit.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO);
            edit.setImeOptions(EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING);
        }
        return edit;
    }

    static LinearLayout passwordRow(Context ctx, EditText secretField) {
        LinearLayout row = new LinearLayout(ctx);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        LinearLayout.LayoutParams inputLp = new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f);
        row.addView(secretField, inputLp);

        final boolean[] visible = {false};
        VoxIconView eye = new VoxIconView(ctx, "eye", MUTED, 18);
        int sz = dp(ctx, 38);
        eye.setPadding(dp(ctx, 8), dp(ctx, 8), dp(ctx, 8), dp(ctx, 8));
        eye.setBackground(pill(ctx, PAPER, 19));
        eye.setOnClickListener(v -> {
            visible[0] = !visible[0];
            int cursor = secretField.getSelectionEnd();
            secretField.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
                    | (visible[0] ? InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD : InputType.TYPE_TEXT_VARIATION_PASSWORD));
            secretField.setTypeface(Typeface.MONOSPACE);
            if (cursor >= 0) secretField.setSelection(Math.min(cursor, secretField.getText().length()));
            eye.setIcon(visible[0] ? "eye_off" : "eye", visible[0] ? INK : MUTED);
        });
        LinearLayout.LayoutParams eyeLp = new LinearLayout.LayoutParams(sz, sz);
        eyeLp.leftMargin = dp(ctx, 8);
        row.addView(eye, eyeLp);
        return row;
    }

    static void paintIcon(Canvas canvas, String name, float cx, float cy, float size, int color, float stroke) {
        canvas.save();
        canvas.translate(cx - size / 2f, cy - size / 2f);
        canvas.scale(size / 24f, size / 24f);
        Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
        p.setColor(color);
        p.setStyle(Paint.Style.STROKE);
        p.setStrokeWidth(stroke);
        p.setStrokeCap(Paint.Cap.ROUND);
        p.setStrokeJoin(Paint.Join.ROUND);

        if ("voxime".equals(name)) {
            p.setStyle(Paint.Style.FILL);
            float[] heights = {8f, 15f, 22f, 14f, 7f};
            for (int i = 0; i < heights.length; i++) {
                float h = heights[i];
                canvas.drawRoundRect(2.2f + i * 4.4f, 12f - h / 2f, 5.0f + i * 4.4f, 12f + h / 2f, 1.4f, 1.4f, p);
            }
        } else if ("layers".equals(name)) {
            drawPoly(canvas, p, 12, 3, 21, 8, 12, 13, 3, 8, 12, 3);
            drawPoly(canvas, p, 3, 12.5f, 12, 17.5f, 21, 12.5f);
            drawPoly(canvas, p, 3, 16.5f, 12, 21.5f, 21, 16.5f);
        } else if ("wave".equals(name)) {
            float[] heights = {6f, 14f, 20f, 11f, 6f};
            for (int i = 0; i < heights.length; i++) {
                float x = 3.5f + i * 4.25f;
                canvas.drawLine(x, 12f - heights[i] / 2f, x, 12f + heights[i] / 2f, p);
            }
        } else if ("monitor".equals(name)) {
            canvas.drawRoundRect(2.5f, 4f, 21.5f, 17f, 2f, 2f, p);
            canvas.drawLine(8f, 20.5f, 16f, 20.5f, p);
            canvas.drawLine(12f, 17f, 12f, 20.5f, p);
        } else if ("spark".equals(name)) {
            Path path = new Path();
            path.moveTo(12f, 2.5f);
            path.quadTo(13f, 11f, 21.5f, 12f);
            path.quadTo(13f, 13f, 12f, 21.5f);
            path.quadTo(11f, 13f, 2.5f, 12f);
            path.quadTo(11f, 11f, 12f, 2.5f);
            canvas.drawPath(path, p);
        } else if ("mic".equals(name)) {
            canvas.drawRoundRect(8.5f, 2.5f, 15.5f, 14f, 3.5f, 3.5f, p);
            canvas.drawArc(5f, 5f, 19f, 17.5f, 0f, 180f, false, p);
            canvas.drawLine(12f, 17.5f, 12f, 21.5f, p);
            canvas.drawLine(9f, 21.5f, 15f, 21.5f, p);
        } else if ("eye".equals(name)) {
            Path eye = new Path();
            eye.moveTo(2f, 12f);
            eye.cubicTo(7f, 4f, 17f, 4f, 22f, 12f);
            eye.cubicTo(17f, 20f, 7f, 20f, 2f, 12f);
            canvas.drawPath(eye, p);
            canvas.drawCircle(12f, 12f, 2.8f, p);
        } else if ("eye_off".equals(name)) {
            Path eye = new Path();
            eye.moveTo(2f, 12f);
            eye.cubicTo(7f, 4f, 17f, 4f, 22f, 12f);
            eye.cubicTo(17f, 20f, 7f, 20f, 2f, 12f);
            canvas.drawPath(eye, p);
            canvas.drawLine(4f, 4f, 20f, 20f, p);
        } else if ("check".equals(name)) {
            drawPoly(canvas, p, 4.5f, 12.5f, 9.5f, 17.5f, 19.5f, 7f);
        } else if ("prompt".equals(name)) {
            drawPoly(canvas, p, 8, 5, 6, 5, 6, 10, 4, 12, 6, 14, 6, 19, 8, 19);
            drawPoly(canvas, p, 16, 5, 18, 5, 18, 10, 20, 12, 18, 14, 18, 19, 16, 19);
        } else if ("arrow".equals(name)) {
            canvas.drawLine(4f, 12f, 19.5f, 12f, p);
            drawPoly(canvas, p, 14f, 6.5f, 19.5f, 12f, 14f, 17.5f);
        } else if ("folder".equals(name)) {
            drawPoly(canvas, p, 3, 6, 9, 6, 11, 8.5f, 21, 8.5f, 21, 19, 3, 19, 3, 6);
        } else if ("trash".equals(name)) {
            canvas.drawLine(4f, 6f, 20f, 6f, p);
            drawPoly(canvas, p, 9, 6, 9, 4, 15, 4, 15, 6);
            canvas.drawRoundRect(6f, 6f, 18f, 20f, 2f, 2f, p);
            canvas.drawLine(10f, 10f, 10f, 16f, p);
            canvas.drawLine(14f, 10f, 14f, 16f, p);
        }
        canvas.restore();
    }

    private static void drawPoly(Canvas c, Paint p, float... coords) {
        Path path = new Path();
        path.moveTo(coords[0], coords[1]);
        for (int i = 2; i < coords.length; i += 2) path.lineTo(coords[i], coords[i + 1]);
        c.drawPath(path, p);
    }

    static final class VoxIconView extends View {
        private String icon;
        private int color;
        private final float sizeDp;
        private final int bg;
        private final float radiusDp;

        VoxIconView(Context ctx, String icon, int color, float sizeDp) {
            this(ctx, icon, color, sizeDp, 0, 0);
        }

        VoxIconView(Context ctx, String icon, int color, float sizeDp, int bg, float radiusDp) {
            super(ctx);
            this.icon = icon;
            this.color = color;
            this.sizeDp = sizeDp;
            this.bg = bg;
            this.radiusDp = radiusDp;
        }

        void setIcon(String icon, int color) {
            this.icon = icon;
            this.color = color;
            invalidate();
        }

        @Override protected void onDraw(Canvas canvas) {
            if (bg != 0) {
                Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
                p.setColor(bg);
                float r = dpf(getContext(), radiusDp);
                canvas.drawRoundRect(0, 0, getWidth(), getHeight(), r, r, p);
            }
            paintIcon(canvas, icon, getWidth() / 2f, getHeight() / 2f, dpf(getContext(), sizeDp), color, 1.85f);
        }
    }

    static final class VoxSwitch extends View {
        interface OnToggle { void onToggle(boolean checked); }
        private boolean checked;
        private float pos;
        private OnToggle listener;
        private ValueAnimator anim;
        private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);

        VoxSwitch(Context ctx, boolean initial) {
            super(ctx);
            checked = initial;
            pos = initial ? 1f : 0f;
            setClickable(true);
            setOnClickListener(v -> setChecked(!checked, true));
        }

        void setOnToggle(OnToggle listener) { this.listener = listener; }
        boolean isChecked() { return checked; }

        void setChecked(boolean value, boolean animate) {
            if (checked == value) return;
            checked = value;
            if (anim != null) anim.cancel();
            if (animate && isAttachedToWindow()) {
                anim = ValueAnimator.ofFloat(pos, checked ? 1f : 0f);
                anim.setDuration(165);
                anim.setInterpolator(new DecelerateInterpolator());
                anim.addUpdateListener(a -> { pos = (float) a.getAnimatedValue(); invalidate(); });
                anim.start();
            } else {
                pos = checked ? 1f : 0f;
                invalidate();
            }
            if (listener != null) listener.onToggle(checked);
        }

        @Override protected void onMeasure(int wSpec, int hSpec) {
            setMeasuredDimension(dp(getContext(), 44), dp(getContext(), 26));
        }

        @Override protected void onDraw(Canvas canvas) {
            float w = getWidth(), h = getHeight();
            float trackH = dpf(getContext(), 24);
            float top = (h - trackH) / 2f;
            paint.setColor(lerpColor(0xFFD5CFC6, INK, pos));
            canvas.drawRoundRect(0, top, w, top + trackH, trackH / 2f, trackH / 2f, paint);
            float r = dpf(getContext(), 8.5f);
            float pad = dpf(getContext(), 3.5f);
            float cx = pad + r + (w - 2 * (pad + r)) * pos;
            paint.setColor(lerpColor(WHITE, LIME, pos));
            canvas.drawCircle(cx, h / 2f, r, paint);
        }
    }

    static final class VoxSegmentBar extends FrameLayout {
        interface OnSelect { void onSelect(int index); }
        private final LinearLayout row;
        private final List<TextView> items = new ArrayList<>();
        private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private int selected = 0;
        private float pillLeft = 0f, pillWidth = 0f;
        private ValueAnimator anim;
        private OnSelect listener;

        VoxSegmentBar(Context ctx, String... titles) {
            super(ctx);
            setWillNotDraw(false);
            int pad = dp(ctx, 3);
            setPadding(pad, pad, pad, pad);
            row = new LinearLayout(ctx);
            row.setOrientation(LinearLayout.HORIZONTAL);
            addView(row, MATCH_PARENT, WRAP_CONTENT);
            for (int i = 0; i < titles.length; i++) {
                final int idx = i;
                TextView tv = new TextView(ctx);
                tv.setText(titles[i]);
                tv.setTextSize(12);
                tv.setGravity(Gravity.CENTER);
                tv.setPadding(dp(ctx, 14), dp(ctx, 7), dp(ctx, 14), dp(ctx, 7));
                tv.setOnClickListener(v -> select(idx, true));
                row.addView(tv, new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f));
                items.add(tv);
            }
            updateColors();
        }

        void setOnSelect(OnSelect listener) { this.listener = listener; }
        int selectedIndex() { return selected; }

        void select(int index, boolean animate) {
            if (index < 0 || index >= items.size()) return;
            boolean changed = index != selected;
            selected = index;
            updateColors();
            movePill(animate);
            if (changed && listener != null) listener.onSelect(index);
        }

        private void updateColors() {
            for (int i = 0; i < items.size(); i++) {
                TextView tv = items.get(i);
                tv.setTextColor(i == selected ? WHITE : SUBTLE);
                tv.setTypeface(i == selected ? Typeface.DEFAULT_BOLD : Typeface.DEFAULT);
            }
        }

        private void movePill(boolean animate) {
            if (items.isEmpty()) return;
            View target = items.get(selected);
            float tLeft = getPaddingLeft() + target.getLeft();
            float tWidth = target.getWidth();
            if (tWidth <= 0) return;
            if (anim != null) anim.cancel();
            if (animate && pillWidth > 0) {
                float sLeft = pillLeft, sWidth = pillWidth;
                anim = ValueAnimator.ofFloat(0f, 1f);
                anim.setDuration(180);
                anim.setInterpolator(new DecelerateInterpolator());
                anim.addUpdateListener(a -> {
                    float f = (float) a.getAnimatedValue();
                    pillLeft = sLeft + (tLeft - sLeft) * f;
                    pillWidth = sWidth + (tWidth - sWidth) * f;
                    invalidate();
                });
                anim.start();
            } else {
                pillLeft = tLeft;
                pillWidth = tWidth;
                invalidate();
            }
        }

        @Override protected void onLayout(boolean changed, int l, int t, int r, int b) {
            super.onLayout(changed, l, t, r, b);
            if (anim == null || !anim.isRunning()) movePill(false);
        }

        @Override protected void onDraw(Canvas canvas) {
            float r = getHeight() / 2f;
            paint.setColor(0xFFEFECE6);
            canvas.drawRoundRect(0, 0, getWidth(), getHeight(), r, r, paint);
            if (pillWidth > 0) {
                float pad = getPaddingTop();
                float pr = (getHeight() - pad * 2) / 2f;
                paint.setColor(INK);
                canvas.drawRoundRect(pillLeft, pad, pillLeft + pillWidth, getHeight() - pad, pr, pr, paint);
            }
        }
    }

    static final class VoxNavBar extends FrameLayout {
        interface OnTabSelected { void onTab(int index); }
        private final LinearLayout row;
        private final List<LinearLayout> tabs = new ArrayList<>();
        private final List<VoxIconView> icons = new ArrayList<>();
        private final List<TextView> labels = new ArrayList<>();
        private final List<String> iconNames = new ArrayList<>();
        private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private int active = 0;
        private float pillLeft = 0f, pillWidth = 0f;
        private ValueAnimator anim;
        private OnTabSelected listener;

        VoxNavBar(Context ctx) {
            super(ctx);
            setWillNotDraw(false);
            int pad = dp(ctx, 5);
            setPadding(pad, pad, pad, pad);
            row = new LinearLayout(ctx);
            row.setOrientation(LinearLayout.HORIZONTAL);
            addView(row, MATCH_PARENT, dp(ctx, 44));
        }

        void setOnTabSelected(OnTabSelected listener) { this.listener = listener; }

        void addTab(String title, String iconName) {
            Context ctx = getContext();
            int idx = tabs.size();
            LinearLayout cell = new LinearLayout(ctx);
            cell.setOrientation(LinearLayout.HORIZONTAL);
            cell.setGravity(Gravity.CENTER);
            cell.setOnClickListener(v -> select(idx, true));
            VoxIconView icon = new VoxIconView(ctx, iconName, SUBTLE, 16);
            cell.addView(icon, new LinearLayout.LayoutParams(dp(ctx, 18), dp(ctx, 18)));
            TextView tv = label(ctx, title, 13, SUBTLE, false);
            LinearLayout.LayoutParams tlp = new LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT);
            tlp.leftMargin = dp(ctx, 5);
            cell.addView(tv, tlp);
            row.addView(cell, new LinearLayout.LayoutParams(0, MATCH_PARENT, 1f));
            tabs.add(cell);
            icons.add(icon);
            labels.add(tv);
            iconNames.add(iconName);
            updateStyles();
        }

        void setTabVisible(int idx, boolean visible) {
            if (idx < 0 || idx >= tabs.size()) return;
            tabs.get(idx).setVisibility(visible ? View.VISIBLE : View.GONE);
            if (!visible && active == idx) select(0, false);
            post(() -> movePill(false));
        }

        void select(int idx, boolean animate) {
            if (idx < 0 || idx >= tabs.size() || tabs.get(idx).getVisibility() != View.VISIBLE) return;
            boolean changed = idx != active;
            active = idx;
            updateStyles();
            movePill(animate);
            if (changed && listener != null) listener.onTab(idx);
        }

        private void updateStyles() {
            for (int i = 0; i < tabs.size(); i++) {
                boolean on = i == active;
                icons.get(i).setIcon(iconNames.get(i), on ? WHITE : SUBTLE);
                labels.get(i).setTextColor(on ? WHITE : SUBTLE);
                labels.get(i).setTypeface(on ? Typeface.DEFAULT_BOLD : Typeface.DEFAULT);
            }
        }

        private void movePill(boolean animate) {
            if (active < 0 || active >= tabs.size()) return;
            View target = tabs.get(active);
            float tLeft = getPaddingLeft() + target.getLeft();
            float tWidth = target.getWidth();
            if (tWidth <= 0) return;
            if (anim != null) anim.cancel();
            if (animate && pillWidth > 0) {
                float sLeft = pillLeft, sWidth = pillWidth;
                anim = ValueAnimator.ofFloat(0f, 1f);
                anim.setDuration(190);
                anim.setInterpolator(new DecelerateInterpolator());
                anim.addUpdateListener(a -> {
                    float f = (float) a.getAnimatedValue();
                    pillLeft = sLeft + (tLeft - sLeft) * f;
                    pillWidth = sWidth + (tWidth - sWidth) * f;
                    invalidate();
                });
                anim.start();
            } else {
                pillLeft = tLeft;
                pillWidth = tWidth;
                invalidate();
            }
        }

        @Override protected void onLayout(boolean changed, int l, int t, int r, int b) {
            super.onLayout(changed, l, t, r, b);
            if (anim == null || !anim.isRunning()) movePill(false);
        }

        @Override protected void onDraw(Canvas canvas) {
            float r = getHeight() / 2f;
            paint.setColor(TRACK);
            canvas.drawRoundRect(0, 0, getWidth(), getHeight(), r, r, paint);
            if (pillWidth > 0) {
                float pad = getPaddingTop();
                float pr = (getHeight() - pad * 2) / 2f;
                paint.setColor(INK);
                canvas.drawRoundRect(pillLeft, pad, pillLeft + pillWidth, getHeight() - pad, pr, pr, paint);
            }
        }
    }

    static final class CollapsibleBox extends LinearLayout {
        private boolean expanded;
        private ValueAnimator anim;

        CollapsibleBox(Context ctx) {
            super(ctx);
            setOrientation(VERTICAL);
            setBackground(pill(ctx, INSET, 14, BORDER, 1));
            int p = dp(ctx, 14);
            setPadding(p, dp(ctx, 12), p, dp(ctx, 12));
            setVisibility(View.GONE);
        }

        boolean isExpanded() { return expanded; }

        void setExpanded(boolean open, boolean animate) {
            expanded = open;
            if (anim != null) anim.cancel();
            if (!animate || !isAttachedToWindow()) {
                getLayoutParams().height = WRAP_CONTENT;
                setVisibility(open ? View.VISIBLE : View.GONE);
                requestLayout();
                return;
            }
            if (open) {
                setVisibility(View.VISIBLE);
                int widthSpec = MeasureSpec.makeMeasureSpec(((View) getParent()).getWidth() - dp(getContext(), 36), MeasureSpec.AT_MOST);
                measure(widthSpec, MeasureSpec.makeMeasureSpec(0, MeasureSpec.UNSPECIFIED));
                int target = Math.max(1, getMeasuredHeight());
                getLayoutParams().height = 0;
                anim = ValueAnimator.ofInt(0, target);
                anim.setDuration(200);
                anim.setInterpolator(new DecelerateInterpolator());
                anim.addUpdateListener(a -> {
                    getLayoutParams().height = (int) a.getAnimatedValue();
                    requestLayout();
                });
                anim.addListener(new android.animation.AnimatorListenerAdapter() {
                    @Override public void onAnimationEnd(android.animation.Animator animation) {
                        if (expanded) {
                            getLayoutParams().height = WRAP_CONTENT;
                            requestLayout();
                        }
                    }
                });
                anim.start();
            } else {
                int start = Math.max(1, getHeight());
                anim = ValueAnimator.ofInt(start, 0);
                anim.setDuration(180);
                anim.setInterpolator(new DecelerateInterpolator());
                anim.addUpdateListener(a -> {
                    getLayoutParams().height = (int) a.getAnimatedValue();
                    requestLayout();
                });
                anim.addListener(new android.animation.AnimatorListenerAdapter() {
                    @Override public void onAnimationEnd(android.animation.Animator animation) {
                        if (!expanded) {
                            setVisibility(View.GONE);
                            getLayoutParams().height = WRAP_CONTENT;
                        }
                    }
                });
                anim.start();
            }
        }
    }
}
