package com.crossime.companion;

import java.io.IOException;
import java.util.*;
import java.util.regex.*;

final class VoiceTextGuard {
    private static final Pattern UNIT = Pattern.compile("[\u3400-\u9fff]|[A-Za-z0-9]+(?:[.\\-_'][A-Za-z0-9]+)*");
    private static final Pattern COLLAPSE_UNIT = Pattern.compile("[\u3400-\u9fff]|[0-9]|[A-Za-z]+(?:['\\-_][A-Za-z]+)*");
    private static final String DIGITS = "零一二三四五六七八九";
    private static final Pattern VERSION = Pattern.compile("(?<=[A-Za-z]) *([" + DIGITS + "])点([" + DIGITS + "])(?![" + DIGITS + "十百刻分秒])");
    private static final Pattern CORRECTION = Pattern.compile("不对|算了|重来|不是|改成|说错了|重说|应该说|另外一个点|首先|第一|回到前面|刚才说的");
    private static final Pattern FILLER = Pattern.compile("嗯|呃|啊|那个|就是|然后呢|怎么说|([\\p{L}\\p{N}_])\\1\\1|(这个|就是|然后|那个)\\2");
    private static final List<String> CHAT = Arrays.asList("wechat", "weixin", "qq", "tim", "feishu", "lark", "dingtalk",
            "telegram", "discord", "slack", "whatsapp", "signal", "微信", "飞书", "钉钉", "com.tencent.mm", "com.tencent.mobileqq",
            "com.tencent.tim", "com.ss.android.lark", "com.alibaba.android.rimet", "org.telegram.messenger", "com.discord",
            "com.slack", "com.whatsapp", "org.thoughtcrime.securesms");
    static String visible(String text) { return text.replaceAll("[\u200b\u2060\ufeff\ufffc]", "").trim(); }
    private static int countPattern(Pattern pattern, String text) {
        Matcher words = pattern.matcher(text);
        int count = 0;
        while (words.find()) count++;
        return count;
    }
    static int units(String text) {
        return countPattern(UNIT, text);
    }
    static boolean collapsed(String spoken, String polished) {
        int count = countPattern(COLLAPSE_UNIT, spoken);
        return count >= 8 && 2 * countPattern(COLLAPSE_UNIT, polished) < count;
    }
    static String spokenVersionsToDigits(String text) {
        Matcher version = VERSION.matcher(text);
        StringBuffer out = new StringBuffer();
        while (version.find()) version.appendReplacement(out, " " + DIGITS.indexOf(version.group(1)) + "." + DIGITS.indexOf(version.group(2)));
        return version.appendTail(out).toString();
    }
    static boolean isChatApp(String app) {
        String name = app.trim().toLowerCase(Locale.ROOT).replace('\\', '/').replaceFirst("\\.exe$", "");
        return CHAT.contains(name.substring(name.lastIndexOf('/') + 1));
    }
    static String applyPunctuationStyle(String text, String app) {
        return isChatApp(app) && text.endsWith("。") ? text.substring(0, text.length() - 1) : text;
    }
    static String applyCorrections(String text, Map<String, String> corrections) {
        if (text == null || text.isEmpty() || corrections == null || corrections.isEmpty()) return text;
        List<Map.Entry<String, String>> entries = new ArrayList<>(corrections.entrySet());
        entries.sort((a, b) -> Integer.compare(b.getKey().length(), a.getKey().length()));
        String result = text;
        for (Map.Entry<String, String> entry : entries) {
            String key = entry.getKey();
            if (key != null && !key.isEmpty()) {
                result = result.replace(key, entry.getValue() == null ? "" : entry.getValue());
            }
        }
        return result;
    }
    static String chooseTier(String text, String mode, VoiceContext context, int directMaxUnits) {
        return chooseTier(text, mode, context, directMaxUnits, 13, 41);
    }
    static String chooseTier(String text, String mode, VoiceContext context, int directMaxUnits,
                             int mediumMinUnits, int restructureMinUnits) {
        if (mode.equals("raw") || mode.equals("rewrite")) return mode;
        int count = units(text);
        int restructureMin = Math.max(2, restructureMinUnits);
        int mediumMin = Math.max(1, Math.min(mediumMinUnits, restructureMin - 1));
        if (CORRECTION.matcher(text).find() || count >= restructureMin) return "restructure";
        if (FILLER.matcher(text).find() || count >= mediumMin) return "medium";
        int clauses = 0;
        for (String part : text.split("[，,。！？!?；;：:\n]+")) if (!part.trim().isEmpty()) clauses++;
        if (count > 0 && count <= directMaxUnits && clauses <= 2 && context.selectedText.isEmpty()
                && text.matches("[\u3400-\u9fff0-9，。！？、：；,.!?:;\\s]+")) return "direct";
        return "light";
    }
    static String stripThinkTags(String text) { return visible(text.replaceAll("(?is)<think>.*?(?:</think>|\\z)", "")); }
    static String unwrapLlmOutput(String result, String baseText) {
        String text = visible(result);
        if (baseText.startsWith("{") || baseText.startsWith("```")) return text;
        Matcher fence = Pattern.compile("(?is)^```(?:json|text|markdown)?\\s*(.*?)\\s*```$").matcher(text);
        if (fence.matches() && !fence.group(1).contains("```")) text = visible(fence.group(1));
        if (text.startsWith("{") && text.endsWith("}")) {
            try {
                Map<String,Object> parsed = JsonCodec.asObject(JsonCodec.parse(text));
                for (String name : Arrays.asList("voice", "text", "result", "output", "content", "selected_text")) {
                    if (parsed.get(name) instanceof String) return visible((String)parsed.get(name));
                }
                if (parsed.size() == 1) {
                    Object item = parsed.values().iterator().next();
                    if (item instanceof String) return visible((String)item);
                }
            } catch (IOException ignored) {}
        }
        return text;
    }
}
