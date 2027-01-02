package com.crossime.companion;

import android.app.Activity;
import android.content.*;
import android.graphics.*;
import android.net.Uri;
import android.os.*;
import android.provider.DocumentsContract;
import android.text.Editable;
import android.text.InputType;
import android.text.TextWatcher;
import android.view.*;
import android.widget.*;
import java.util.*;
import java.util.concurrent.Callable;
import static android.view.ViewGroup.LayoutParams.*;
import static com.crossime.companion.VoxUi.*;

public final class MainActivity extends Activity implements PipelineLiveBus.Listener {
    private static final int PICK_TREE = 42;
    private static final int ACCESS = Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_WRITE_URI_PERMISSION;

    private SecretPrefs settings;
    private VoxNavBar navBar;
    private VoxSwitch advSwitch;
    private final List<ScrollView> pages = new ArrayList<>();
    private int currentTab = 0;

    // Tab 0: 模型
    private PipelineBannerView pipeline;
    private VoxSwitch asrSwitch, llmSwitch;
    private EditText qwenModel, qwenKey, qwenUrl, deepseekModel, deepseekKey, deepseekUrl;
    private TextView asrStatus, llmStatus, modelFeedback;
    private TextView asrTestBtn, llmTestBtn, saveModelBtn;

    // Tab 1: 输入
    private TextView micStatus, imeStatus, localModelStatus, contextStatus;
    private TextView micGrantBtn;
    private VoxSwitch autoStartSwitch, autoReturnSwitch;
    private VoxSegmentBar contextBar;

    // Tab 2: 同步
    private EditText deviceInput, davInput, userInput, passInput;
    private TextView dirStatus, lastSyncText, webdavStatus, syncFeedback;
    private VoxSwitch autoSyncSwitch;
    private TextView testWebdavBtn, saveSyncBtn, syncNowBtn;

    // Tab 3: 校对 (高级)
    private VoxSegmentBar promptModeBar;
    private EditText dictationPromptInput, rewritePromptInput;
    private TextView shortTierBadge, medTierBadge, longTierBadge, directSummaryText;
    private EditText directMaxInput, medMinInput, restructureMinInput;
    private LinearLayout correctionsList;
    private final List<EditText[]> correctionRows = new ArrayList<>();
    private TextView rulesFeedback;

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        settings = new SecretPrefs(this);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(PAPER);

        root.addView(buildTopBar(), new LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT));

        FrameLayout contentHost = new FrameLayout(this);
        pages.add(wrapScroll(buildModelsPage()));
        pages.add(wrapScroll(buildInputPage()));
        pages.add(wrapScroll(buildSyncPage()));
        pages.add(wrapScroll(buildRulesPage()));
        for (int i = 0; i < pages.size(); i++) {
            ScrollView sv = pages.get(i);
            sv.setVisibility(i == 0 ? View.VISIBLE : View.GONE);
            contentHost.addView(sv, MATCH_PARENT, MATCH_PARENT);
        }
        root.addView(contentHost, new LinearLayout.LayoutParams(MATCH_PARENT, 0, 1f));

        FrameLayout navWrap = new FrameLayout(this);
        navWrap.setPadding(dp(this, 16), dp(this, 8), dp(this, 16), dp(this, 12));
        navBar = new VoxNavBar(this);
        navBar.addTab("模型", "layers");
        navBar.addTab("输入", "wave");
        navBar.addTab("同步", "monitor");
        navBar.addTab("校对", "spark");
        navBar.setTabVisible(3, settings.showAdvanced());
        navBar.setOnTabSelected(this::switchTab);
        navWrap.addView(navBar, new FrameLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT));
        root.addView(navWrap, new LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT));

        if (Build.VERSION.SDK_INT >= 30) {
            getWindow().setDecorFitsSystemWindows(false);
            root.setOnApplyWindowInsetsListener((view, window) -> {
                Insets insets = window.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.ime() | WindowInsets.Type.displayCutout());
                view.setPadding(insets.left, insets.top, insets.right, insets.bottom);
                navWrap.setVisibility(window.isVisible(WindowInsets.Type.ime()) ? View.GONE : View.VISIBLE);
                return window;
            });
        }

        setContentView(root);
        if (state != null) {
            int savedTab = state.getInt("active_tab", 0);
            if (savedTab > 0 && savedTab < pages.size() && (savedTab != 3 || settings.showAdvanced())) {
                navBar.select(savedTab, false);
                switchTab(savedTab);
            }
        }
        refreshAll();
    }

    @Override protected void onSaveInstanceState(Bundle outState) {
        super.onSaveInstanceState(outState);
        outState.putInt("active_tab", currentTab);
    }

    @Override protected void onStart() {
        super.onStart();
        PipelineLiveBus.attach(this);
    }

    @Override protected void onStop() {
        PipelineLiveBus.detach(this);
        super.onStop();
    }

    @Override protected void onResume() {
        super.onResume();
        refreshAll();
    }

    private ScrollView wrapScroll(View child) {
        ScrollView sv = new ScrollView(this);
        sv.setFillViewport(true);
        sv.setOverScrollMode(View.OVER_SCROLL_NEVER);
        sv.addView(child, MATCH_PARENT, WRAP_CONTENT);
        return sv;
    }

    private LinearLayout pageColumn() {
        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setPadding(dp(this, 16), dp(this, 6), dp(this, 16), dp(this, 16));
        return col;
    }

    private View buildTopBar() {
        LinearLayout bar = new LinearLayout(this);
        bar.setOrientation(LinearLayout.HORIZONTAL);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        bar.setPadding(dp(this, 18), dp(this, 12), dp(this, 18), dp(this, 8));

        VoxIconView logo = new VoxIconView(this, "voxime", INK, 22);
        bar.addView(logo, new LinearLayout.LayoutParams(dp(this, 26), dp(this, 26)));

        TextView brand = label(this, "VoxIME", 20, INK, true);
        LinearLayout.LayoutParams blp = new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f);
        blp.leftMargin = dp(this, 8);
        bar.addView(brand, blp);

        TextView advTxt = label(this, "高级", 13, SUBTLE, false);
        bar.addView(advTxt);

        advSwitch = new VoxSwitch(this, settings.showAdvanced());
        advSwitch.setOnToggle(on -> {
            settings.saveShowAdvanced(on);
            navBar.setTabVisible(3, on);
            if (!on && currentTab == 3) switchTab(0);
        });
        LinearLayout.LayoutParams slp = new LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT);
        slp.leftMargin = dp(this, 8);
        bar.addView(advSwitch, slp);
        return bar;
    }

    private void switchTab(int idx) {
        if (idx == currentTab) return;
        pages.get(currentTab).setVisibility(View.GONE);
        currentTab = idx;
        ScrollView next = pages.get(idx);
        next.setAlpha(0.35f);
        next.setVisibility(View.VISIBLE);
        next.animate().alpha(1f).setDuration(150).start();
    }

    private void addGap(LinearLayout parent, View child, int topDp) {
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT);
        lp.topMargin = dp(this, topDp);
        parent.addView(child, lp);
    }

    // ────────────────────────── Tab 0: 模型 ──────────────────────────
    private View buildModelsPage() {
        LinearLayout col = pageColumn();

        pipeline = new PipelineBannerView(this);
        pipeline.setOnManualRefine(this::runManualRefine);
        col.addView(pipeline, new LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT));

        // ASR Card
        LinearLayout asrCard = card(this);
        LinearLayout asrHead = new LinearLayout(this);
        asrHead.setOrientation(LinearLayout.HORIZONTAL);
        asrHead.setGravity(Gravity.CENTER_VERTICAL);
        asrHead.addView(new VoxIconView(this, "mic", INK, 16, COBALT, 16), new LinearLayout.LayoutParams(dp(this, 32), dp(this, 32)));
        TextView asrName = label(this, "语音转文字", 16, INK, true);
        LinearLayout.LayoutParams nlp = new LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT);
        nlp.leftMargin = dp(this, 10);
        asrHead.addView(asrName, nlp);
        TextView asrTag = monoLabel(this, "ASR", 11, MUTED, true);
        LinearLayout.LayoutParams tlp = new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f);
        tlp.leftMargin = dp(this, 6);
        asrHead.addView(asrTag, tlp);
        asrSwitch = new VoxSwitch(this, settings.asrEnabled());
        asrSwitch.setOnToggle(on -> syncPipelineMeta());
        asrHead.addView(asrSwitch);
        asrCard.addView(asrHead);

        addGap(asrCard, label(this, "模型", 12, SUBTLE, true), 12);
        qwenModel = insetInput(this, "qwen3-asr-flash", settings.qwenModel(), true, false);
        addGap(asrCard, qwenModel, 4);

        addGap(asrCard, label(this, "API Key", 12, SUBTLE, true), 10);
        qwenKey = insetInput(this, "已加密保存，留空沿用", "", true, true);
        addGap(asrCard, passwordRow(this, qwenKey), 4);

        CollapsibleBox asrMore = new CollapsibleBox(this);
        asrMore.addView(label(this, "服务地址（HTTPS 或局域网，可含路径）", 12, SUBTLE, true));
        qwenUrl = insetInput(this, "https://dashscope.aliyuncs.com", settings.qwenUrl(), true, false);
        addGap(asrMore, qwenUrl, 4);
        addGap(asrCard, asrMore, 10);

        asrCard.addView(divider(this));
        LinearLayout asrFoot = new LinearLayout(this);
        asrFoot.setOrientation(LinearLayout.HORIZONTAL);
        asrFoot.setGravity(Gravity.CENTER_VERTICAL);
        TextView asrMoreBtn = label(this, "更多设置 ⌄", 12, SUBTLE, false);
        asrMoreBtn.setPadding(dp(this, 4), dp(this, 6), dp(this, 10), dp(this, 6));
        asrMoreBtn.setOnClickListener(v -> {
            boolean open = !asrMore.isExpanded();
            asrMore.setExpanded(open, true);
            asrMoreBtn.setText(open ? "收起设置 ⌃" : "更多设置 ⌄");
        });
        asrFoot.addView(asrMoreBtn);
        asrStatus = label(this, "", 12, MUTED, false);
        asrStatus.setGravity(Gravity.END);
        asrFoot.addView(asrStatus, new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f));
        asrTestBtn = pillButton(this, "测试连接", false, v -> probeAsr());
        LinearLayout.LayoutParams asrBtnLp = new LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT);
        asrBtnLp.leftMargin = dp(this, 8);
        asrFoot.addView(asrTestBtn, asrBtnLp);
        asrCard.addView(asrFoot);
        addGap(col, asrCard, 12);

        // LLM Card
        LinearLayout llmCard = card(this);
        LinearLayout llmHead = new LinearLayout(this);
        llmHead.setOrientation(LinearLayout.HORIZONTAL);
        llmHead.setGravity(Gravity.CENTER_VERTICAL);
        llmHead.addView(new VoxIconView(this, "spark", INK, 16, MINT, 11), new LinearLayout.LayoutParams(dp(this, 32), dp(this, 32)));
        TextView llmName = label(this, "文字精校", 16, INK, true);
        LinearLayout.LayoutParams llmNameLp = new LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT);
        llmNameLp.leftMargin = dp(this, 10);
        llmHead.addView(llmName, llmNameLp);
        TextView llmTag = monoLabel(this, "LLM", 11, MUTED, true);
        LinearLayout.LayoutParams llmTagLp = new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f);
        llmTagLp.leftMargin = dp(this, 6);
        llmHead.addView(llmTag, llmTagLp);
        llmSwitch = new VoxSwitch(this, settings.llmEnabled());
        llmSwitch.setOnToggle(on -> syncPipelineMeta());
        llmHead.addView(llmSwitch);
        llmCard.addView(llmHead);

        addGap(llmCard, label(this, "模型", 12, SUBTLE, true), 12);
        deepseekModel = insetInput(this, "deepseek-chat", settings.deepseekModel(), true, false);
        addGap(llmCard, deepseekModel, 4);

        addGap(llmCard, label(this, "API Key", 12, SUBTLE, true), 10);
        deepseekKey = insetInput(this, "已加密保存，留空沿用", "", true, true);
        addGap(llmCard, passwordRow(this, deepseekKey), 4);

        CollapsibleBox llmMore = new CollapsibleBox(this);
        llmMore.addView(label(this, "服务地址（HTTPS 或局域网，可含 /v1）", 12, SUBTLE, true));
        deepseekUrl = insetInput(this, "https://api.deepseek.com/v1", settings.deepseekUrl(), true, false);
        addGap(llmMore, deepseekUrl, 4);
        addGap(llmCard, llmMore, 10);

        llmCard.addView(divider(this));
        LinearLayout llmFoot = new LinearLayout(this);
        llmFoot.setOrientation(LinearLayout.HORIZONTAL);
        llmFoot.setGravity(Gravity.CENTER_VERTICAL);
        TextView llmMoreBtn = label(this, "更多设置 ⌄", 12, SUBTLE, false);
        llmMoreBtn.setPadding(dp(this, 4), dp(this, 6), dp(this, 10), dp(this, 6));
        llmMoreBtn.setOnClickListener(v -> {
            boolean open = !llmMore.isExpanded();
            llmMore.setExpanded(open, true);
            llmMoreBtn.setText(open ? "收起设置 ⌃" : "更多设置 ⌄");
        });
        llmFoot.addView(llmMoreBtn);
        llmStatus = label(this, "", 12, MUTED, false);
        llmStatus.setGravity(Gravity.END);
        llmFoot.addView(llmStatus, new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f));
        llmTestBtn = pillButton(this, "测试连接", false, v -> probeLlm());
        LinearLayout.LayoutParams llmBtnLp = new LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT);
        llmBtnLp.leftMargin = dp(this, 8);
        llmFoot.addView(llmTestBtn, llmBtnLp);
        llmCard.addView(llmFoot);
        addGap(col, llmCard, 12);

        // Save row
        LinearLayout saveRow = new LinearLayout(this);
        saveRow.setOrientation(LinearLayout.HORIZONTAL);
        saveRow.setGravity(Gravity.CENTER_VERTICAL);
        modelFeedback = label(this, "", 12, MUTED, false);
        saveRow.addView(modelFeedback, new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f));
        saveModelBtn = pillButton(this, "✓  保存并应用", true, v -> persistVoice());
        saveRow.addView(saveModelBtn);
        addGap(col, saveRow, 12);
        return col;
    }

    // ────────────────────────── Tab 1: 输入 ──────────────────────────
    private View buildInputPage() {
        LinearLayout col = pageColumn();

        LinearLayout permCard = card(this);
        permCard.addView(cardHeader("键盘与权限", "IME"));
        micStatus = label(this, "", 13, INK, true);
        addGap(permCard, micStatus, 10);
        imeStatus = label(this, "", 13, SUBTLE, false);
        addGap(permCard, imeStatus, 6);
        localModelStatus = label(this, "", 13, SUBTLE, false);
        addGap(permCard, localModelStatus, 6);

        LinearLayout permBtns = new LinearLayout(this);
        permBtns.setOrientation(LinearLayout.HORIZONTAL);
        micGrantBtn = pillButton(this, "授权麦克风", true, v ->
                requestPermissions(new String[]{android.Manifest.permission.RECORD_AUDIO}, 43));
        permBtns.addView(micGrantBtn);
        TextView imeBtn = pillButton(this, "输入法设置", false, v ->
                startActivity(new Intent(android.provider.Settings.ACTION_INPUT_METHOD_SETTINGS)));
        LinearLayout.LayoutParams imeLp = new LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT);
        imeLp.leftMargin = dp(this, 8);
        permBtns.addView(imeBtn, imeLp);
        TextView switchImeBtn = pillButton(this, "切换输入法", false, v ->
                getSystemService(android.view.inputmethod.InputMethodManager.class).showInputMethodPicker());
        LinearLayout.LayoutParams swImeLp = new LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT);
        swImeLp.leftMargin = dp(this, 8);
        permBtns.addView(switchImeBtn, swImeLp);
        addGap(permCard, permBtns, 12);
        col.addView(permCard);

        LinearLayout behaviorCard = card(this);
        behaviorCard.addView(cardHeader("语音键盘", "BEHAVIOR"));
        autoStartSwitch = new VoxSwitch(this, settings.voiceAutoStart());
        autoReturnSwitch = new VoxSwitch(this, settings.voiceAutoReturn());
        autoStartSwitch.setOnToggle(on -> settings.saveInputBehavior(on, autoReturnSwitch.isChecked()));
        autoReturnSwitch.setOnToggle(on -> settings.saveInputBehavior(autoStartSwitch.isChecked(), on));
        addGap(behaviorCard, toggleRow("切入语音键盘自动开始录音", autoStartSwitch), 10);
        addGap(behaviorCard, toggleRow("完成后自动切回键盘", autoReturnSwitch), 10);
        addGap(col, behaviorCard, 12);

        LinearLayout ctxCard = card(this);
        ctxCard.addView(cardHeader("屏幕上下文", "OCR"));
        ContextEnrichMode[] modes = ContextEnrichMode.values();
        String[] shortNames = new String[modes.length];
        for (int i = 0; i < modes.length; i++) {
            String full = modes[i].label;
            int dot = full.indexOf('·');
            shortNames[i] = (dot > 0 ? full.substring(0, dot) : full).trim();
        }
        contextBar = new VoxSegmentBar(this, shortNames);
        contextBar.select(settings.contextEnrichMode().ordinal(), false);
        contextBar.setOnSelect(idx -> {
            settings.saveContextEnrichMode(modes[idx]);
            refreshContextStatus();
        });
        addGap(ctxCard, contextBar, 12);
        contextStatus = label(this, "", 12, MUTED, false);
        addGap(ctxCard, contextStatus, 10);
        TextView accBtn = pillButton(this, "去开启无障碍读屏", false, v -> {
            try { startActivity(new Intent(android.provider.Settings.ACTION_ACCESSIBILITY_SETTINGS)); }
            catch (ActivityNotFoundException unavailable) { toast("请在系统设置中搜索无障碍"); }
        });
        addGap(ctxCard, accBtn, 10);
        addGap(col, ctxCard, 12);
        return col;
    }

    // ────────────────────────── Tab 2: 同步 ──────────────────────────
    private View buildSyncPage() {
        LinearLayout col = pageColumn();

        LinearLayout davCard = card(this);
        davCard.addView(cardHeader("WebDAV 词库同步", "SYNC"));

        addGap(davCard, label(this, "设备标识", 12, SUBTLE, true), 12);
        deviceInput = insetInput(this, "android_phone", settings.device(), true, false);
        addGap(davCard, deviceInput, 4);

        addGap(davCard, label(this, "WebDAV 地址", 12, SUBTLE, true), 10);
        davInput = insetInput(this, "https://dav.example.com", settings.dav(), true, false);
        addGap(davCard, davInput, 4);

        addGap(davCard, label(this, "用户名", 12, SUBTLE, true), 10);
        userInput = insetInput(this, "voice", settings.user(), true, false);
        addGap(davCard, userInput, 4);

        addGap(davCard, label(this, "WebDAV 密码", 12, SUBTLE, true), 10);
        passInput = insetInput(this, "已加密保存，留空沿用", "", true, true);
        addGap(davCard, passwordRow(this, passInput), 4);

        addGap(davCard, label(this, "小企鹅 sync 目录", 12, SUBTLE, true), 10);
        LinearLayout dirRow = new LinearLayout(this);
        dirRow.setOrientation(LinearLayout.HORIZONTAL);
        dirRow.setGravity(Gravity.CENTER_VERTICAL);
        dirStatus = label(this, "", 13, SUBTLE, false);
        dirStatus.setBackground(pill(this, INSET, 12, BORDER, 1));
        dirStatus.setPadding(dp(this, 12), dp(this, 10), dp(this, 12), dp(this, 10));
        dirRow.addView(dirStatus, new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f));
        TextView pickBtn = pillButton(this, "选择目录", false, v -> chooseTree());
        LinearLayout.LayoutParams plp = new LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT);
        plp.leftMargin = dp(this, 8);
        dirRow.addView(pickBtn, plp);
        addGap(davCard, dirRow, 4);

        autoSyncSwitch = new VoxSwitch(this, settings.automatic());
        addGap(davCard, toggleRow("每 6 小时自动同步词库", autoSyncSwitch), 12);

        lastSyncText = label(this, "", 12, MUTED, false);
        addGap(davCard, lastSyncText, 6);

        davCard.addView(divider(this));
        webdavStatus = label(this, "", 12, MUTED, false);
        davCard.addView(webdavStatus);

        LinearLayout davBtns = new LinearLayout(this);
        davBtns.setOrientation(LinearLayout.HORIZONTAL);
        davBtns.setGravity(Gravity.CENTER_VERTICAL);
        testWebdavBtn = pillButton(this, "测试连接", false, v -> probeWebDav());
        saveSyncBtn = pillButton(this, "保存", false, v -> persistSync(false));
        syncNowBtn = pillButton(this, "立即同步", true, v -> persistSync(true));
        davBtns.addView(testWebdavBtn);
        LinearLayout.LayoutParams saveLp = new LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT);
        saveLp.leftMargin = dp(this, 8);
        davBtns.addView(saveSyncBtn, saveLp);
        LinearLayout.LayoutParams slp = new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f);
        slp.leftMargin = dp(this, 8);
        davBtns.addView(syncNowBtn, slp);
        addGap(davCard, davBtns, 10);

        syncFeedback = label(this, "", 12, SYNC_GREEN, false);
        syncFeedback.setVisibility(View.GONE);
        addGap(davCard, syncFeedback, 8);
        col.addView(davCard);

        LinearLayout secCard = card(this);
        secCard.addView(cardHeader("密钥管理", "SECURITY"));
        TextView clearBtn = pillButton(this, "清空本机保存的直连密钥", false, v ->
                new android.app.AlertDialog.Builder(this)
                        .setMessage("清除本机保存的语音转写和文字精校密钥？词库同步配置会保留。")
                        .setNegativeButton("取消", null)
                        .setPositiveButton("清除", (d, w) -> runWorker(() -> {
                            settings.clearDirectKeys();
                            return "直连密钥已清除";
                        }, msg -> {
                            qwenKey.setText("");
                            deepseekKey.setText("");
                            refreshAll();
                            toast(msg);
                        })).show());
        clearBtn.setTextColor(ERROR_RED);
        addGap(secCard, clearBtn, 10);
        addGap(col, secCard, 12);
        return col;
    }

    // ────────────────────────── Tab 3: 校对 (高级) ──────────────────────────
    private View buildRulesPage() {
        LinearLayout col = pageColumn();

        LinearLayout promptCard = card(this);
        LinearLayout pHead = new LinearLayout(this);
        pHead.setOrientation(LinearLayout.HORIZONTAL);
        pHead.setGravity(Gravity.CENTER_VERTICAL);
        pHead.addView(new VoxIconView(this, "prompt", INK, 18), new LinearLayout.LayoutParams(dp(this, 22), dp(this, 22)));
        TextView pTitle = label(this, "系统提示词", 16, INK, true);
        LinearLayout.LayoutParams ptlp = new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f);
        ptlp.leftMargin = dp(this, 8);
        pHead.addView(pTitle, ptlp);
        TextView resetBtn = label(this, "恢复默认", 12, SUBTLE, true);
        resetBtn.setPadding(dp(this, 8), dp(this, 6), dp(this, 4), dp(this, 6));
        resetBtn.setOnClickListener(v -> restoreDefaultRules());
        pHead.addView(resetBtn);
        promptCard.addView(pHead);

        promptModeBar = new VoxSegmentBar(this, "听写校对", "选区改写");
        addGap(promptCard, promptModeBar, 10);

        dictationPromptInput = promptEditor(settings.dictationPrompt());
        rewritePromptInput = promptEditor(settings.rewritePrompt());
        rewritePromptInput.setVisibility(View.GONE);
        promptModeBar.setOnSelect(idx -> {
            dictationPromptInput.setVisibility(idx == 0 ? View.VISIBLE : View.GONE);
            rewritePromptInput.setVisibility(idx == 1 ? View.VISIBLE : View.GONE);
        });
        addGap(promptCard, dictationPromptInput, 10);
        addGap(promptCard, rewritePromptInput, 10);
        col.addView(promptCard);

        // Tier Card
        LinearLayout tierCard = card(this);
        LinearLayout tHead = new LinearLayout(this);
        tHead.setOrientation(LinearLayout.HORIZONTAL);
        tHead.setGravity(Gravity.CENTER_VERTICAL);
        tHead.addView(label(this, "校对分档", 16, INK, true), new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f));
        CollapsibleBox tierBox = new CollapsibleBox(this);
        TextView editTierBtn = label(this, "编辑阈值 ⌄", 12, SUBTLE, false);
        editTierBtn.setOnClickListener(v -> {
            boolean open = !tierBox.isExpanded();
            tierBox.setExpanded(open, true);
            editTierBtn.setText(open ? "收起阈值 ⌃" : "编辑阈值 ⌄");
        });
        tHead.addView(editTierBtn);
        tierCard.addView(tHead);

        LinearLayout pills = new LinearLayout(this);
        pills.setOrientation(LinearLayout.HORIZONTAL);
        shortTierBadge = tierPill(COBALT_SOFT, COBALT_TEXT);
        medTierBadge = tierPill(MINT_SOFT, MINT_TEXT);
        longTierBadge = tierPill(LIME_SOFT, LIME_TEXT);
        pills.addView(shortTierBadge, new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f));
        LinearLayout.LayoutParams mp1 = new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f);
        mp1.leftMargin = dp(this, 8);
        pills.addView(medTierBadge, mp1);
        LinearLayout.LayoutParams mp2 = new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f);
        mp2.leftMargin = dp(this, 8);
        pills.addView(longTierBadge, mp2);
        addGap(tierCard, pills, 10);

        directSummaryText = label(this, "", 12, MUTED, false);
        addGap(tierCard, directSummaryText, 8);

        directMaxInput = numberInput(settings.directMaxUnits());
        medMinInput = numberInput(settings.mediumMinUnits());
        restructureMinInput = numberInput(settings.restructureMinUnits());
        TextWatcher watcher = new TextWatcher() {
            @Override public void beforeTextChanged(CharSequence s, int a, int b, int c) {}
            @Override public void onTextChanged(CharSequence s, int a, int b, int c) { updateTierBadges(); }
            @Override public void afterTextChanged(Editable s) {}
        };
        directMaxInput.addTextChangedListener(watcher);
        medMinInput.addTextChangedListener(watcher);
        restructureMinInput.addTextChangedListener(watcher);
        tierBox.addView(label(this, "免校对上限（不超过此字数直接上屏）", 12, SUBTLE, true));
        addGap(tierBox, directMaxInput, 4);
        addGap(tierBox, label(this, "常规校对起点", 12, SUBTLE, true), 8);
        addGap(tierBox, medMinInput, 4);
        addGap(tierBox, label(this, "长句整理起点", 12, SUBTLE, true), 8);
        addGap(tierBox, restructureMinInput, 4);
        addGap(tierCard, tierBox, 10);
        addGap(col, tierCard, 12);

        // Corrections Card
        LinearLayout corrCard = card(this);
        LinearLayout cHead = new LinearLayout(this);
        cHead.setOrientation(LinearLayout.HORIZONTAL);
        cHead.setGravity(Gravity.CENTER_VERTICAL);
        cHead.addView(label(this, "固定纠错", 16, INK, true), new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f));
        TextView addRuleBtn = label(this, "+ 添加规则", 12, INK, true);
        addRuleBtn.setPadding(dp(this, 8), dp(this, 4), dp(this, 4), dp(this, 4));
        addRuleBtn.setOnClickListener(v -> addCorrectionRow("", ""));
        cHead.addView(addRuleBtn);
        corrCard.addView(cHead);

        correctionsList = new LinearLayout(this);
        correctionsList.setOrientation(LinearLayout.VERTICAL);
        addGap(corrCard, correctionsList, 8);
        addGap(corrCard, label(this, "识别到左侧词语时，自动替换为右侧文本", 12, MUTED, false), 6);
        addGap(col, corrCard, 12);

        LinearLayout saveRuleRow = new LinearLayout(this);
        saveRuleRow.setOrientation(LinearLayout.HORIZONTAL);
        saveRuleRow.setGravity(Gravity.CENTER_VERTICAL);
        rulesFeedback = label(this, "", 12, MUTED, false);
        saveRuleRow.addView(rulesFeedback, new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f));
        saveRuleRow.addView(pillButton(this, "✓  保存校对规则", true, v -> persistRules()));
        addGap(col, saveRuleRow, 12);

        loadCorrectionsIntoUi(settings.corrections());
        updateTierBadges();
        return col;
    }

    private LinearLayout cardHeader(String title, String tag) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.addView(label(this, title, 16, INK, true));
        TextView mono = monoLabel(this, tag, 11, MUTED, true);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT);
        lp.leftMargin = dp(this, 8);
        row.addView(mono, lp);
        return row;
    }

    private LinearLayout toggleRow(String title, VoxSwitch sw) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.addView(label(this, title, 14, INK, false), new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f));
        row.addView(sw);
        return row;
    }

    private EditText promptEditor(String text) {
        EditText ed = new EditText(this);
        ed.setText(text);
        ed.setTextSize(12.5f);
        ed.setTextColor(INK);
        ed.setTypeface(Typeface.MONOSPACE);
        ed.setGravity(Gravity.TOP | Gravity.START);
        ed.setMinLines(8);
        ed.setBackground(pill(this, EDITOR_BG, 14, BORDER, 1));
        ed.setPadding(dp(this, 12), dp(this, 10), dp(this, 12), dp(this, 10));
        return ed;
    }

    private TextView tierPill(int bg, int fg) {
        TextView tv = label(this, "", 12, fg, true);
        tv.setGravity(Gravity.CENTER);
        tv.setBackground(pill(this, bg, 16));
        tv.setPadding(dp(this, 8), dp(this, 8), dp(this, 8), dp(this, 8));
        return tv;
    }

    private EditText numberInput(int value) {
        EditText ed = insetInput(this, "", String.valueOf(value), true, false);
        ed.setInputType(InputType.TYPE_CLASS_NUMBER);
        return ed;
    }

    private void loadCorrectionsIntoUi(Map<String, String> map) {
        correctionsList.removeAllViews();
        correctionRows.clear();
        for (Map.Entry<String, String> e : map.entrySet()) {
            addCorrectionRow(e.getKey(), e.getValue());
        }
    }

    private void addCorrectionRow(String from, String to) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        EditText left = insetInput(this, "误识别词", from, false, false);
        EditText right = insetInput(this, "替换为", to, true, false);
        VoxIconView arrow = new VoxIconView(this, "arrow", MUTED, 15);
        VoxIconView del = new VoxIconView(this, "trash", SUBTLE, 16);
        del.setBackground(pill(this, PAPER, 16));
        del.setPadding(dp(this, 7), dp(this, 7), dp(this, 7), dp(this, 7));

        row.addView(left, new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f));
        LinearLayout.LayoutParams alp = new LinearLayout.LayoutParams(dp(this, 24), dp(this, 24));
        alp.leftMargin = dp(this, 4);
        alp.rightMargin = dp(this, 4);
        row.addView(arrow, alp);
        row.addView(right, new LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f));
        LinearLayout.LayoutParams dlp = new LinearLayout.LayoutParams(dp(this, 34), dp(this, 34));
        dlp.leftMargin = dp(this, 6);
        row.addView(del, dlp);

        EditText[] pair = new EditText[]{left, right};
        correctionRows.add(pair);
        del.setOnClickListener(v -> {
            correctionsList.removeView(row);
            correctionRows.remove(pair);
        });
        addGap(correctionsList, row, 8);
    }

    private void updateTierBadges() {
        int d = parseInt(directMaxInput, 3);
        int m = parseInt(medMinInput, 13);
        int r = parseInt(restructureMinInput, 41);
        int s1 = d + 1;
        int s2 = Math.max(s1, m - 1);
        int m2 = Math.max(m, r - 1);
        shortTierBadge.setText("短句 " + s1 + "–" + s2);
        medTierBadge.setText("中句 " + m + "–" + m2);
        longTierBadge.setText("长句 ≥" + r);
        directSummaryText.setText(d > 0 ? "不超过 " + d + " 个单位的简单短句直接上屏" : "所有句子均进入模型校对");
    }

    private static int parseInt(EditText ed, int fallback) {
        try { return Integer.parseInt(ed.getText().toString().trim()); }
        catch (NumberFormatException ignored) { return fallback; }
    }

    private void restoreDefaultRules() {
        dictationPromptInput.setText(DirectVoiceClient.DEFAULT_DICTATION_SYSTEM);
        rewritePromptInput.setText(DirectVoiceClient.DEFAULT_REWRITE_SYSTEM);
        directMaxInput.setText("3");
        medMinInput.setText("13");
        restructureMinInput.setText("41");
        updateTierBadges();
        rulesFeedback.setText("已恢复默认，点击保存生效");
        rulesFeedback.setTextColor(MUTED);
    }

    private void persistRules() {
        String dict = dictationPromptInput.getText().toString();
        String rew = rewritePromptInput.getText().toString();
        int d = parseInt(directMaxInput, 3);
        int m = parseInt(medMinInput, 13);
        int r = parseInt(restructureMinInput, 41);
        Map<String, String> corr = new LinkedHashMap<>();
        for (EditText[] pair : correctionRows) {
            String k = pair[0].getText().toString().trim();
            String v = pair[1].getText().toString().trim();
            if (!k.isEmpty()) corr.put(k, v);
        }
        runWorker(() -> {
            try {
                settings.saveRules(dict, rew, d, m, r, corr);
                return "OK:校对规则已保存";
            } catch (IllegalArgumentException e) {
                return "ERR:" + e.getMessage();
            }
        }, res -> {
            boolean ok = res.startsWith("OK:");
            rulesFeedback.setText(res.substring(res.indexOf(':') + 1));
            rulesFeedback.setTextColor(ok ? SYNC_GREEN : ERROR_RED);
        });
    }

    // ────────────────────────── Actions & Probes ──────────────────────────
    private static String trim(EditText ed) { return ed.getText().toString().trim(); }

    private void syncPipelineMeta() {
        pipeline.setServiceMeta(asrSwitch.isChecked(), "百炼千问", llmSwitch.isChecked(), "DeepSeek");
    }

    private void persistVoice() {
        boolean asrOn = asrSwitch.isChecked(), llmOn = llmSwitch.isChecked();
        String qU = trim(qwenUrl), qM = trim(qwenModel), qK = trim(qwenKey);
        String dU = trim(deepseekUrl), dM = trim(deepseekModel), dK = trim(deepseekKey);
        boolean start = autoStartSwitch.isChecked(), back = autoReturnSwitch.isChecked();
        modelFeedback.setText("正在保存…");
        modelFeedback.setTextColor(MUTED);
        runWorker(() -> {
            try {
                settings.saveVoice(asrOn, llmOn, qU, qM, qK, dU, dM, dK, start, back);
                return "OK:已保存并应用";
            } catch (IllegalArgumentException invalid) {
                return "ERR:" + invalid.getMessage();
            }
        }, res -> {
            boolean ok = res.startsWith("OK:");
            if (ok) {
                qwenKey.setText("");
                deepseekKey.setText("");
                refreshAll();
            }
            modelFeedback.setText(res.substring(res.indexOf(':') + 1));
            modelFeedback.setTextColor(ok ? SYNC_GREEN : ERROR_RED);
        });
    }

    private void probeAsr() {
        asrTestBtn.setEnabled(false);
        asrStatus.setText("测试中…");
        asrStatus.setTextColor(MUTED);
        String u = trim(qwenUrl), m = trim(qwenModel), k = trim(qwenKey);
        RimeSyncJobService.WORKER.execute(() -> {
            DirectVoiceClient.ProbeOutcome outcome = settings.probeAsr(u, m, k);
            runOnUiThread(() -> {
                if (isDestroyed()) return;
                asrTestBtn.setEnabled(true);
                asrStatus.setText((outcome.ok ? "● " : "● ") + outcome.message);
                asrStatus.setTextColor(outcome.ok ? SYNC_GREEN : ERROR_RED);
                if (outcome.ok && outcome.elapsedMs > 0) pipeline.setProbeLatency(true, outcome.elapsedMs);
            });
        });
    }

    private void probeLlm() {
        llmTestBtn.setEnabled(false);
        llmStatus.setText("测试中…");
        llmStatus.setTextColor(MUTED);
        String u = trim(deepseekUrl), m = trim(deepseekModel), k = trim(deepseekKey);
        RimeSyncJobService.WORKER.execute(() -> {
            DirectVoiceClient.ProbeOutcome outcome = settings.probeLlm(u, m, k);
            runOnUiThread(() -> {
                if (isDestroyed()) return;
                llmTestBtn.setEnabled(true);
                llmStatus.setText("● " + outcome.message);
                llmStatus.setTextColor(outcome.ok ? SYNC_GREEN : ERROR_RED);
                if (outcome.ok && outcome.elapsedMs > 0) pipeline.setProbeLatency(false, outcome.elapsedMs);
            });
        });
    }

    private void runManualRefine(String text) {
        String u = trim(deepseekUrl), m = trim(deepseekModel), k = trim(deepseekKey);
        RimeSyncJobService.WORKER.execute(() -> {
            long startNs = System.nanoTime();
            try {
                DirectVoiceClient client = settings.directVoiceClientForRefine(u, m, k);
                if (client == null) {
                    runOnUiThread(() -> {
                        if (!isDestroyed()) pipeline.showManualRefineResult("请先填写文字精校模型与 API Key", -1L, "未配置");
                    });
                    return;
                }
                VoiceContext ctx = new VoiceContext(getPackageName(), "", "", "dictation");
                DirectVoiceClient.LlmOutcome out = client.refineDeepSeek(text, ctx);
                long ms = Math.max(1L, (System.nanoTime() - startNs) / 1_000_000L);
                runOnUiThread(() -> {
                    if (!isDestroyed()) pipeline.showManualRefineResult(out.text, ms, out.status);
                });
            } catch (Exception e) {
                runOnUiThread(() -> {
                    if (!isDestroyed()) pipeline.showManualRefineResult("精校请求失败，请检查地址与密钥", -1L, "失败");
                });
            }
        });
    }

    private void probeWebDav() {
        testWebdavBtn.setEnabled(false);
        webdavStatus.setText("● 测试中…");
        webdavStatus.setTextColor(MUTED);
        String u = trim(davInput), acc = trim(userInput), pw = passInput.getText().toString();
        RimeSyncJobService.WORKER.execute(() -> {
            DirectVoiceClient.ProbeOutcome outcome = settings.probeWebDav(u, acc, pw);
            runOnUiThread(() -> {
                if (isDestroyed()) return;
                testWebdavBtn.setEnabled(true);
                webdavStatus.setText("● " + outcome.message);
                webdavStatus.setTextColor(outcome.ok ? SYNC_GREEN : ERROR_RED);
            });
        });
    }

    private void persistSync(boolean startSync) {
        String id = trim(deviceInput), url = trim(davInput), account = trim(userInput), pass = passInput.getText().toString();
        boolean periodic = autoSyncSwitch.isChecked();
        if ((startSync || periodic) && (!authorized() || (!settings.hasPassword() && pass.isEmpty()))) {
            showSyncMessage("请先授权小企鹅同步目录并填写 WebDAV 密码", false);
            return;
        }
        syncNowBtn.setEnabled(false);
        saveSyncBtn.setEnabled(false);
        showSyncMessage(startSync ? "正在同步…" : "正在保存…", true);
        runWorker(() -> {
            try { settings.saveWebDav(id, url, account, pass, periodic); }
            catch (IllegalArgumentException invalid) { return "ERR:" + invalid.getMessage(); }
            if (!RimeSyncJobService.schedule(this, periodic)) {
                settings.prefs.edit().putBoolean("auto_sync_enabled", false).apply();
                return "ERR:配置已保存，但系统未能安排自动同步";
            }
            if (!startSync) return "OK:WebDAV 配置已保存";
            RimeSyncJobService.synchronize(getApplicationContext());
            return "OK:同步完成，请查看上方同步摘要";
        }, res -> {
            syncNowBtn.setEnabled(true);
            saveSyncBtn.setEnabled(true);
            boolean ok = res.startsWith("OK:");
            if (ok) passInput.setText("");
            refreshAll();
            showSyncMessage(res.substring(res.indexOf(':') + 1), ok);
        });
    }

    private void showSyncMessage(String msg, boolean ok) {
        syncFeedback.setVisibility(View.VISIBLE);
        syncFeedback.setText(msg);
        syncFeedback.setTextColor(ok ? SYNC_GREEN : ERROR_RED);
    }

    private boolean authorized() {
        Uri tree = settings.tree();
        for (UriPermission permission : getContentResolver().getPersistedUriPermissions()) {
            if (permission.getUri().equals(tree) && permission.isReadPermission() && permission.isWritePermission()) return true;
        }
        return false;
    }

    private void chooseTree() {
        Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE)
                .addFlags(ACCESS | Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION | Intent.FLAG_GRANT_PREFIX_URI_PERMISSION);
        if (settings.tree() != null) intent.putExtra(DocumentsContract.EXTRA_INITIAL_URI, settings.tree());
        startActivityForResult(intent, PICK_TREE);
    }

    @Override protected void onActivityResult(int code, int result, Intent data) {
        super.onActivityResult(code, result, data);
        if (code != PICK_TREE || result != RESULT_OK || data == null || data.getData() == null) return;
        Uri tree = data.getData();
        ContentResolver resolver = getContentResolver();
        runWorker(() -> {
            try { new SafSyncStorage(resolver, tree); }
            catch (Exception e) { return "ERR:请选择小企鹅输入法下的 data → rime → sync 目录"; }
            if ((data.getFlags() & ACCESS) != ACCESS) return "ERR:目录需要读写权限";
            resolver.takePersistableUriPermission(tree, ACCESS);
            Uri old = settings.tree();
            settings.prefs.edit().putString("sync_tree_uri", tree.toString()).apply();
            if (old != null && !old.equals(tree)) {
                try { resolver.releasePersistableUriPermission(old, ACCESS); } catch (SecurityException ignored) {}
            }
            return "OK:目录授权已保存";
        }, res -> {
            refreshAll();
            showSyncMessage(res.substring(res.indexOf(':') + 1), res.startsWith("OK:"));
        });
    }

    private void refreshAll() {
        boolean micAllowed = checkSelfPermission(android.Manifest.permission.RECORD_AUDIO)
                == android.content.pm.PackageManager.PERMISSION_GRANTED;
        boolean imeEnabled = false;
        for (android.view.inputmethod.InputMethodInfo ime :
                getSystemService(android.view.inputmethod.InputMethodManager.class).getEnabledInputMethodList()) {
            if (ime.getPackageName().equals(getPackageName())) imeEnabled = true;
        }
        micStatus.setText("● 麦克风权限：" + (micAllowed ? "已授权" : "未授权"));
        micStatus.setTextColor(micAllowed ? SYNC_GREEN : ERROR_RED);
        micGrantBtn.setVisibility(micAllowed ? View.GONE : View.VISIBLE);
        imeStatus.setText("● 备用语音输入法：" + (imeEnabled ? "已启用" : "未启用（小企鹅长按空格可直接使用）"));
        localModelStatus.setText("● 本地 SenseVoice：" + (LocalSenseVoiceEngine.isModelReady(this) ? "模型已就绪" : "未安装本地模型"));

        qwenKey.setHint(settings.hasQwenKey() ? "已保存（留空沿用）" : "填写 API Key");
        deepseekKey.setHint(settings.hasDeepseekKey() ? "已保存（留空沿用）" : "填写 API Key");
        asrStatus.setText(settings.hasQwenKey() ? "● 已配置" : "● 待配置");
        asrStatus.setTextColor(settings.hasQwenKey() ? SYNC_GREEN : MUTED);
        llmStatus.setText(settings.hasDeepseekKey() ? "● 已配置" : "● 待配置");
        llmStatus.setTextColor(settings.hasDeepseekKey() ? SYNC_GREEN : MUTED);

        dirStatus.setText(authorized() ? "已授权 · rime/sync" : "尚未授权目录");
        dirStatus.setTextColor(authorized() ? INK : MUTED);
        passInput.setHint(settings.hasPassword() ? "已保存（留空沿用）" : "输入 WebDAV 密码");
        lastSyncText.setText("上次同步：" + settings.prefs.getString("last_sync_summary", "尚未同步"));
        webdavStatus.setText(settings.hasPassword() ? "● 已配置" : "● 待配置");
        webdavStatus.setTextColor(settings.hasPassword() ? SYNC_GREEN : MUTED);

        syncPipelineMeta();
        refreshContextStatus();
    }

    private void refreshContextStatus() {
        boolean enabled = ScreenContextService.isServiceActive();
        ContextEnrichMode mode = settings.contextEnrichMode();
        String detail = !mode.requiresAccessibilityService() ? "当前仅使用词库"
                : !enabled ? "请开启「VoxIME · 语音读屏」"
                : mode.usesOcr() && Build.VERSION.SDK_INT < 30 ? "本机截图需要 Android 11+" : "下次听写生效";
        contextStatus.setText("● 无障碍读屏：" + (enabled ? "已开启" : "未开启") + " · " + detail);
        contextStatus.setTextColor(enabled ? SYNC_GREEN : MUTED);
    }

    private interface Callback { void onResult(String message); }

    private void runWorker(Callable<String> task, Callback done) {
        RimeSyncJobService.WORKER.execute(() -> {
            String result;
            try { result = task.call(); }
            catch (Exception error) { result = "ERR:操作失败，请检查配置与权限"; }
            String finalResult = result;
            runOnUiThread(() -> { if (!isDestroyed()) done.onResult(finalResult); });
        });
    }

    private void toast(String message) {
        Toast.makeText(this, message, Toast.LENGTH_SHORT).show();
    }

    // ────────────────────────── Live Pipeline Callbacks ──────────────────────────
    @Override public void onRecordingStart() { pipeline.showRecording(); }
    @Override public void onAudioLevel(float rms) { pipeline.pushAudioLevel(rms); }
    @Override public void onDraft(String text) { pipeline.updateDraft(text); }
    @Override public void onRefining() { pipeline.showRefining(); }
    @Override public void onCloudAsr(String text, long asrMs) { pipeline.updateCloudAsr(text, asrMs); }
    @Override public void onDone(PipelineLiveBus.Snapshot snapshot) { pipeline.showDone(snapshot); }
    @Override public void onIdle() { pipeline.showIdle(); }
}
