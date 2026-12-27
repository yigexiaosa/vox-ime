package com.crossime.companion;

import android.app.Activity;
import android.content.*;
import android.graphics.*;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.*;
import android.provider.DocumentsContract;
import android.text.InputType;
import android.view.*;
import android.widget.*;
import java.util.concurrent.Callable;
import static android.view.ViewGroup.LayoutParams.*;

public final class MainActivity extends Activity {
    private static final int PICK_TREE = 42;
    private static final int ACCESS = Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_WRITE_URI_PERMISSION;
    private static final int INK = 0xff172e36, TEAL = 0xff006b61, MUTED = 0xff465e66;
    private SecretPrefs settings;
    private TextView directory, lastSync, feedback;
    private EditText device, dav, user, password, hub, token;
    private Switch auto;
    private Button save, sync, pick;
    private LinearLayout page;
    private TextView voiceStatus, voiceFeedback, contextStatus;
    private EditText qwenUrl, qwenModel, qwenKey, deepseekUrl, deepseekModel, deepseekKey;
    private Spinner route;
    private Switch autoStart, autoReturn;
    private Button permission, saveVoice, testVoice, clearKeys;
    private ScrollView scroll;
    private TextView voiceHeading;

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        settings = new SecretPrefs(this);
        scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        if (Build.VERSION.SDK_INT >= 30) {
            getWindow().setDecorFitsSystemWindows(false);
            scroll.setOnApplyWindowInsetsListener((view, window) -> {
                Insets insets = window.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.ime() | WindowInsets.Type.displayCutout());
                view.setPadding(insets.left, insets.top, insets.right, insets.bottom);
                return window;
            });
        }
        page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        page.setPadding(dp(20), dp(24), dp(20), dp(32));
        scroll.addView(page, MATCH_PARENT, WRAP_CONTENT);
        text(page, "跨端输入伴侣", 14, TEAL, true);
        button(page, "语音输入 · 设置与测试 ↓", false, v -> scroll.smoothScrollTo(0, voiceHeading.getTop()));
        text(page, "词库同步", 29, INK, true);
        LinearLayout status = card();
        directory = text(status, "", 17, INK, true);
        lastSync = text(status, "", 15, MUTED, false);
        pick = button(status, "选择小企鹅 sync 目录", false, v -> chooseTree());
        text(status, "在系统侧边栏选小企鹅输入法，依次打开 data → rime → sync。", 13, MUTED, false);
        sync = button(page, "立即同步词库", true, v -> persist(true));
        feedback = text(page, "", 14, TEAL, false);
        feedback.setVisibility(View.GONE);
        LinearLayout options = card();
        auto = new Switch(this);
        auto.setText("每 6 小时自动同步");
        auto.setTextColor(INK);
        auto.setTextSize(16);
        auto.setMinHeight(dp(48));
        auto.setChecked(settings.automatic());
        options.addView(auto, MATCH_PARENT, WRAP_CONTENT);
        text(options, "按系统调度交换快照。要导出新词或合并电脑词库，请在中州韵（雾）键盘点「… → 雾凇拼音 → 同步」。", 14, MUTED, false);
        LinearLayout server = card();
        text(server, "设备与 WebDAV", 18, INK, true);
        device = field(server, "设备标识", settings.device(), false);
        dav = field(server, "WebDAV 地址", settings.dav(), false);
        user = field(server, "用户名", settings.user(), false);
        password = field(server, "WebDAV 密码", "", true);
        text(server, "语音中枢 · 可选", 18, INK, true);
        text(server, "保存令牌后，同步会刷新语音热词。清空中枢地址可暂停刷新。", 13, MUTED, false);
        hub = field(server, "中枢地址", settings.hub(), false);
        token = field(server, "中枢令牌", "", true);
        text(server, "密码和令牌加密保存在本机，留空可沿用已保存的值。请保持 FlClash 内网分流开启。", 13, MUTED, false);
        save = button(page, "保存配置", false, v -> persist(false));
        addVoiceSettings();
        setContentView(scroll);
        refresh();
    }

    private Switch toggle(LinearLayout parent, String title, boolean checked) {
        Switch view = new Switch(this);
        view.setText(title);
        view.setTextColor(INK);
        view.setTextSize(15);
        view.setMinHeight(dp(48));
        view.setChecked(checked);
        add(parent, view, 4);
        return view;
    }

    private void addVoiceSettings() {
        voiceHeading = text(page, "语音输入", 29, INK, true);
        LinearLayout state = card();
        voiceStatus = text(state, "", 16, INK, true);
        permission = button(state, "申请麦克风权限", true, v -> requestPermissions(new String[]{android.Manifest.permission.RECORD_AUDIO}, 43));
        button(state, "去系统开启语音输入法", false, v -> startActivity(new Intent(android.provider.Settings.ACTION_INPUT_METHOD_SETTINGS)));
        text(state, "定制小企鹅：长按空格说话，松手自动精校，上滑后松手取消。首次使用请授权小企鹅录音。自动、直连、离线都沿用下方设置和本机模型。\n备用语音键盘：启用「跨端输入语音」后，可在小企鹅的虚拟键盘设置中选择它作为首选语音输入。", 14, MUTED, false);
        LinearLayout options = card();
        text(options, "语音处理方式", 18, INK, true);
        route = new Spinner(this);
        route.setAdapter(new ArrayAdapter<>(this, android.R.layout.simple_spinner_dropdown_item,
                new String[]{"自动 · 中枢不可用时直连", "直连千问与 DeepSeek · 跳过 VPS", "仅本机离线"}));
        route.setSelection(settings.voiceRouteMode().ordinal());
        route.setMinimumHeight(dp(48));
        add(options, route, 4);
        autoStart = toggle(options, "切入语音键盘自动开始录音", settings.voiceAutoStart());
        autoReturn = toggle(options, "完成后自动切回键盘", settings.voiceAutoReturn());
        text(options, "中枢沿用上方已保存的地址和令牌，并保存文字历史。仅本机模式不联网处理语音，不支持改写选区。词库同步独立运行。", 13, MUTED, false);
        addContextSettings();
        LinearLayout api = card();
        text(api, "手机直连", 18, INK, true);
        text(api, "保存密钥后，自动回退和直连会将录音发给千问，将转写、应用包名、光标前最多 300 字及选区发给 DeepSeek，可能产生费用。密钥在本机加密保存，留空沿用。", 14, MUTED, false);
        qwenUrl = field(api, "千问 HTTPS 地址", settings.qwenUrl(), false);
        text(api, "默认北京地域。新加坡地域请填 https://dashscope-intl.aliyuncs.com", 13, MUTED, false);
        qwenModel = field(api, "千问识别模型", settings.qwenModel(), false);
        qwenKey = field(api, "千问 API Key", "", true);
        deepseekUrl = field(api, "DeepSeek HTTPS 地址", settings.deepseekUrl(), false);
        deepseekModel = field(api, "DeepSeek 校对模型", settings.deepseekModel(), false);
        deepseekKey = field(api, "DeepSeek API Key", "", true);
        saveVoice = button(api, "保存语音配置", true, v -> persistVoice());
        testVoice = button(api, "测试语音链路", false, v -> runVoiceTask(this::checkVoice));
        text(api, "测试使用已保存的模式和密钥，只检查模型文件、服务状态和模型列表，不录音。", 13, MUTED, false);
        voiceFeedback = text(api, "", 15, TEAL, true);
        clearKeys = button(api, "清空直连密钥", false, v -> new android.app.AlertDialog.Builder(this)
                .setMessage("清除本机保存的千问和 DeepSeek 密钥？词库和中枢配置会保留。")
                .setNegativeButton("取消", null).setPositiveButton("清除", (dialog, which) -> runVoiceTask(() -> {
                    settings.clearDirectKeys();
                    runOnUiThread(this::resetKeys);
                    return "直连密钥已清除";
                })).show());
    }
    private void addContextSettings() {
        LinearLayout panel = card();
        text(panel, "上下文填充", 18, INK, true);
        text(panel, "仅词库不读取屏幕。其他模式仅在开始听写时采集一次。自动模式优先读文字，内容不足时才用本机 OCR。仅识图也需无障碍截图权限。", 14, MUTED, false);
        text(panel, "截图不会保存或上传。最多 1200 字和 60 个术语可能随请求发给中枢和云端服务，可能包含聊天内容。仅本机离线时不读屏。个人词库由中枢提供。", 13, MUTED, false);
        Spinner modes = new Spinner(this);
        ContextEnrichMode[] values = ContextEnrichMode.values();
        String[] labels = new String[values.length];
        for (int i = 0; i < labels.length; i++) labels[i] = values[i].label;
        modes.setAdapter(new ArrayAdapter<>(this, android.R.layout.simple_spinner_dropdown_item, labels));
        modes.setSelection(settings.contextEnrichMode().ordinal());
        modes.setMinimumHeight(dp(48));
        add(panel, modes, 4);
        contextStatus = text(panel, "", 14, TEAL, true);
        modes.setOnItemSelectedListener(new AdapterView.OnItemSelectedListener() {
            @Override public void onItemSelected(AdapterView<?> parent, View view, int index, long id) {
                settings.saveContextEnrichMode(values[index]);
                refreshContextStatus();
            }
            @Override public void onNothingSelected(AdapterView<?> parent) {}
        });
        button(panel, "去开启无障碍读屏", false, v -> {
            try { startActivity(new Intent(android.provider.Settings.ACTION_ACCESSIBILITY_SETTINGS)); }
            catch (ActivityNotFoundException unavailable) { notifyUser("请在系统设置中搜索无障碍"); }
        });
    }
    private void refreshContextStatus() {
        boolean enabled = ScreenContextService.isServiceActive();
        ContextEnrichMode mode = settings.contextEnrichMode();
        String detail = !mode.requiresAccessibilityService() ? "当前不读屏" : !enabled ? "暂不读屏，请开启「跨端输入伴侣 · 语音读屏」"
                : mode.usesOcr() && Build.VERSION.SDK_INT < 30 ? "本机截图需要 Android 11 或更高版本" : "下次听写生效";
        contextStatus.setText("无障碍服务" + (enabled ? "已开启" : "未开启") + " · " + detail);
    }
    private void resetKeys() { qwenKey.setText(""); deepseekKey.setText(""); }
    private static String value(EditText input) { return input.getText().toString().trim(); }
    private void persistVoice() {
        VoiceRouteMode mode = VoiceRouteMode.values()[route.getSelectedItemPosition()];
        String qUrl = value(qwenUrl), qModel = value(qwenModel), qKey = value(qwenKey);
        String dUrl = value(deepseekUrl), dModel = value(deepseekModel), dKey = value(deepseekKey);
        boolean start = autoStart.isChecked(), back = autoReturn.isChecked();
        runVoiceTask(() -> {
            try { settings.saveVoice(mode, qUrl, qModel, qKey, dUrl, dModel, dKey, start, back); }
            catch (IllegalArgumentException invalid) { return invalid.getMessage(); }
            runOnUiThread(this::resetKeys);
            return "已保存 · " + mode.label;
        });
    }
    private void runVoiceTask(Callable<String> task) {
        voiceFeedback.setText("正在处理…");
        setBusy(true);
        RimeSyncJobService.WORKER.execute(() -> {
            String result;
            try { result = task.call(); } catch (Exception error) { result = "操作失败，请检查配置和系统密钥"; }
            String message = result;
            runOnUiThread(() -> {
                if (isDestroyed()) return;
                setBusy(false);
                refresh();
                voiceFeedback.setText(message);
                voiceFeedback.requestRectangleOnScreen(new Rect(0, 0, voiceFeedback.getWidth(), voiceFeedback.getHeight()));
            });
        });
    }
    private String checkVoice() throws Exception {
        VoiceRouteMode mode = settings.voiceRouteMode();
        String result = mode.label + (LocalSenseVoiceEngine.isModelReady(this) ? " · 本机模型文件就绪" : " · 缺少本机模型");
        if (mode == VoiceRouteMode.LOCAL) return result + "\n未发送网络请求";
        if (mode == VoiceRouteMode.AUTO) {
            try {
                HubVoiceClient client = settings.hubVoiceClient();
                if (client == null) result += "\n中枢未配置";
                else {
                    HubVoiceClient.HealthResult health = client.health();
                    result += "\n中枢" + (health.status.equals("ok") ? "可达" : "异常") + (health.asrConfigured ? " · 已配置识别" : " · 未配置云识别")
                            + (health.llmConfigured ? " · 已配置校对" : " · 未配置校对");
                }
            } catch (Exception unavailable) { result += "\n中枢不可用"; }
        }
        DirectVoiceClient client = settings.directVoiceClient();
        return result + (client == null ? "\n未配置直连密钥" : "\n" + client.testQwenAuth() + "\n" + client.testDeepSeekAuth());
    }
    private int dp(int value) { return Math.round(value * getResources().getDisplayMetrics().density); }

    private GradientDrawable rounded(int color, int radius) {
        GradientDrawable background = new GradientDrawable();
        background.setColor(color);
        background.setCornerRadius(dp(radius));
        return background;
    }

    private void add(LinearLayout parent, View view, int margin) {
        LinearLayout.LayoutParams layout = new LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT);
        layout.topMargin = dp(margin);
        parent.addView(view, layout);
    }

    private LinearLayout card() {
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setPadding(dp(16), dp(12), dp(16), dp(16));
        layout.setBackground(rounded(Color.WHITE, 18));
        add(page, layout, 14);
        return layout;
    }

    private TextView text(LinearLayout parent, String label, int size, int color, boolean bold) {
        TextView view = new TextView(this);
        view.setText(label);
        view.setTextSize(size);
        view.setTextColor(color);
        view.setLineSpacing(dp(2), 1);
        if (bold) view.setTypeface(Typeface.DEFAULT_BOLD);
        add(parent, view, 4);
        return view;
    }

    private Button button(LinearLayout parent, String title, boolean primary, View.OnClickListener onClick) {
        Button button = new Button(this);
        button.setAllCaps(false);
        button.setText(title);
        button.setMinHeight(dp(48));
        button.setTextSize(16);
        button.setBackground(rounded(primary ? TEAL : 0xffdef2ee, 12));
        button.setTextColor(primary ? Color.WHITE : TEAL);
        button.setOnClickListener(onClick);
        add(parent, button, 12);
        return button;
    }

    private EditText field(LinearLayout parent, String title, String value, boolean secret) {
        TextView label = text(parent, title, 14, MUTED, false);
        EditText input = new EditText(this);
        input.setId(View.generateViewId());
        label.setLabelFor(input.getId());
        input.setSingleLine();
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
                | (secret ? InputType.TYPE_TEXT_VARIATION_PASSWORD : InputType.TYPE_TEXT_VARIATION_URI));
        input.setTextSize(16);
        input.setTextColor(INK);
        input.setMinHeight(dp(48));
        input.setText(value);
        if (secret) {
            input.setSaveEnabled(false);
            input.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO);
            input.setImeOptions(android.view.inputmethod.EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING);
        }
        add(parent, input, 0);
        return input;
    }

    private boolean authorized() {
        Uri tree = settings.tree();
        for (UriPermission permission : getContentResolver().getPersistedUriPermissions()) {
            if (permission.getUri().equals(tree) && permission.isReadPermission() && permission.isWritePermission()) return true;
        }
        return false;
    }

    private void refresh() {
        boolean allowed = checkSelfPermission(android.Manifest.permission.RECORD_AUDIO) == android.content.pm.PackageManager.PERMISSION_GRANTED;
        boolean enabled = false;
        for (android.view.inputmethod.InputMethodInfo ime : getSystemService(android.view.inputmethod.InputMethodManager.class).getEnabledInputMethodList()) {
            if (ime.getPackageName().equals(getPackageName())) enabled = true;
        }
        voiceStatus.setText((allowed ? "麦克风已授权" : "麦克风未授权") + (enabled ? " · 语音键盘已启用" : " · 语音键盘未启用")
                + (LocalSenseVoiceEngine.isModelReady(this) ? "\nSenseVoice 模型文件已就绪" : "\n未安装模型，仅云端可用"));
        permission.setVisibility(allowed ? View.GONE : View.VISIBLE);
        qwenKey.setHint(settings.hasQwenKey() ? "已保存" : "未配置");
        deepseekKey.setHint(settings.hasDeepseekKey() ? "已保存" : "未配置");
        directory.setText(authorized() ? "已授权小企鹅同步目录" : "尚未授权同步目录");
        lastSync.setText(settings.prefs.getString("last_sync_summary", "尚未同步"));
        password.setHint(settings.hasPassword() ? "已保存" : "输入 WebDAV 密码");
        token.setHint(settings.hasToken() ? "已保存" : "可留空");
    }

    @Override protected void onResume() { super.onResume(); refresh(); refreshContextStatus(); }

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
        runTask("正在检查目录…", () -> {
            try { new SafSyncStorage(resolver, tree); }
            catch (Exception e) { return "请选择小企鹅输入法下的 data → rime → sync 目录"; }
            if ((data.getFlags() & ACCESS) != ACCESS) return "目录需要读写权限";
            resolver.takePersistableUriPermission(tree, ACCESS);
            Uri old = settings.tree();
            settings.prefs.edit().putString("sync_tree_uri", tree.toString()).apply();
            if (old != null && !old.equals(tree)) {
                try { resolver.releasePersistableUriPermission(old, ACCESS); } catch (SecurityException ignored) {}
            }
            return "目录授权已保存";
        });
    }

    private void persist(boolean startSync) {
        String id = device.getText().toString().trim(), url = dav.getText().toString().trim();
        String account = user.getText().toString().trim(), pass = password.getText().toString();
        String api = hub.getText().toString().trim(), bearer = token.getText().toString().trim();
        boolean periodic = auto.isChecked();
        if ((startSync || periodic) && (!authorized() || (!settings.hasPassword() && pass.isEmpty()))) {
            notifyUser("请先授权小企鹅目录并填写 WebDAV 密码");
            return;
        }
        runTask(startSync ? "正在同步…" : "正在保存…", () -> {
            try { settings.save(id, url, account, pass, api, bearer, periodic); }
            catch (IllegalArgumentException invalid) { return invalid.getMessage(); }
            runOnUiThread(() -> { password.setText(""); token.setText(""); });
            if (!RimeSyncJobService.schedule(this, periodic)) {
                settings.prefs.edit().putBoolean("auto_sync_enabled", false).apply();
                return "配置已保存，系统未能安排自动同步";
            }
            if (!startSync) return "配置已保存";
            RimeSyncJobService.synchronize(getApplicationContext());
            return "请查看上方同步结果";
        });
    }

    private void notifyUser(String message) {
        feedback.setText(message);
        feedback.setVisibility(View.VISIBLE);
        Toast.makeText(this, message, Toast.LENGTH_SHORT).show();
    }

    private void setBusy(boolean busy) {
        for (View view : new View[]{sync, save, pick, auto, device, dav, user, password, hub, token,
                qwenUrl, qwenModel, qwenKey, deepseekUrl, deepseekModel, deepseekKey, route, autoStart, autoReturn,
                saveVoice, testVoice, clearKeys}) view.setEnabled(!busy);
    }

    private void runTask(String message, Callable<String> task) {
        setBusy(true);
        feedback.setVisibility(View.VISIBLE);
        feedback.setText(message);
        RimeSyncJobService.WORKER.execute(() -> {
            String result;
            try { result = task.call(); }
            catch (Exception error) { result = "操作失败，请检查目录权限和系统密钥"; }
            String notice = result;
            runOnUiThread(() -> {
                if (isDestroyed()) return;
                setBusy(false);
                refresh();
                notifyUser(notice);
            });
        });
    }
}
