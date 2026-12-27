package com.crossime.companion;

import java.util.*;
import java.util.regex.*;

final class ScreenContextSanitizer {
    static final int MAX_CHARS = 1200, MAX_TERMS = 60;
    private static final Pattern PRIVATE_APP = Pattern.compile(
            "keepass|1password|bitwarden|enpass|lastpass|alipay|unionpay|bank|wallet|icbc|cmb|ccb|abc|boc|agilebits|com\\.android\\.systemui", Pattern.CASE_INSENSITIVE);
    private static final Pattern PRIVATE_TITLE = Pattern.compile(
            "inprivate|incognito|无痕|隐私模式|隐身|password|密码|验证码|付款|收银台|支付确认", Pattern.CASE_INSENSITIVE);
    private static final Pattern SENSITIVE = Pattern.compile(
            "password|密码|验证码|密钥|api[ _-]?key|bearer\\s|sk-[a-z0-9._-]{8,}|[a-z0-9_-]{36,}", Pattern.CASE_INSENSITIVE);
    private static final Pattern TERM = Pattern.compile("(?<![A-Za-z0-9._+-])[A-Za-z][A-Za-z0-9._+-]{1,31}(?![A-Za-z0-9._+-])");
    private static final Set<String> STOP = new HashSet<>(Arrays.asList(("the and for with from this that have your http https www com true false none null "
            + "are you can not will was has all its our use but into out new only any then when what or to in as an it of on at by be if we my do").split(" ")));
    static final class ScreenTextItem {
        final String text;
        final float top, left, bottom, right, score;
        ScreenTextItem(String text, float top, float left, float bottom, float right, float score) {
            this.text = text; this.top = top; this.left = left; this.bottom = bottom; this.right = right; this.score = score;
        }
        double distance(float y, float x) {
            double dy = (top + bottom) / 2.0 - y;
            return Math.abs(dy) * (dy > 0 ? 1.15 : 1) + 1.6 * Math.max(0, Math.max(left - x, x - right));
        }
    }
    static final class ScreenSnapshot {
        static final ScreenSnapshot EMPTY = new ScreenSnapshot("", Collections.emptyList(), "none");
        final String screenContext, source;
        final List<String> screenTerms;
        ScreenSnapshot(String text, List<String> terms, String source) {
            screenContext = text; screenTerms = Collections.unmodifiableList(new ArrayList<>(terms)); this.source = source;
        }
        boolean isEmpty() { return screenContext.isEmpty() && screenTerms.isEmpty(); }
    }
    static boolean isPrivacyBlocked(String pkg, String title) {
        return pkg == null || pkg.trim().isEmpty() || pkg.equals("com.crossime.companion") || pkg.equals("org.fcitx.fcitx5.android")
                || PRIVATE_APP.matcher(pkg).find() || (title != null && PRIVATE_TITLE.matcher(title).find());
    }
    static boolean isSensitiveLine(String text) { return SENSITIVE.matcher(text).find(); }
    static String truncate(String text, int limit) {
        int end = Math.max(0, Math.min(limit, text.length()));
        if (end > 0 && Character.isHighSurrogate(text.charAt(end - 1))) end--;
        return text.substring(0, end);
    }
    static List<String> extractScreenTerms(String text) { return extractScreenTerms(text, MAX_TERMS); }
    static List<String> extractScreenTerms(String text, int limit) {
        Map<String,String> terms = new LinkedHashMap<>();
        for (String line : text.split("\n")) {
            if (isSensitiveLine(line)) continue;
            Matcher matcher = TERM.matcher(line);
            while (matcher.find() && terms.size() < Math.min(limit, MAX_TERMS)) {
                String token = matcher.group().replaceFirst("[._+\\-]+$", "");
                String key = token.toLowerCase(Locale.ROOT);
                if (STOP.contains(key) || token.length() < 2 || (token.length() == 2 && token.matches("[a-z]{2}"))) continue;
                terms.putIfAbsent(key, token);
            }
        }
        return new ArrayList<>(terms.values());
    }
    static ScreenSnapshot selectScreenContent(List<ScreenTextItem> items, float y, float x, int maxChars, int maxTerms, String source) {
        Comparator<ScreenTextItem> order = Comparator.comparingDouble((ScreenTextItem i) -> i.top).thenComparingDouble(i -> i.left);
        List<ScreenTextItem> ranked = new ArrayList<>(items);
        ranked.sort(Comparator.comparingDouble((ScreenTextItem i) -> i.distance(y, x)).thenComparing(order));
        int remaining = Math.min(maxChars, MAX_CHARS);
        Map<String,ScreenTextItem> selected = new LinkedHashMap<>();
        for (ScreenTextItem item : ranked) {
            if (remaining <= 0) break;
            if (!(item.score >= 0.65f) || item.text == null) continue;
            String line = item.text.trim().replaceAll("\\s+", " ");
            if (line.isEmpty() || isSensitiveLine(line) || selected.containsKey(line)) continue;
            line = truncate(line, remaining);
            if (!line.isEmpty() && selected.putIfAbsent(line, item) == null) remaining -= line.length() + 1;
        }
        if (selected.isEmpty()) return ScreenSnapshot.EMPTY;
        List<String> lines = new ArrayList<>(selected.keySet());
        List<String> terms = extractScreenTerms(String.join("\n", lines), maxTerms);
        lines.sort(Comparator.comparing(selected::get, order));
        return new ScreenSnapshot(String.join("\n", lines), terms, source);
    }
    static boolean isAccessibilityTextSparse(ScreenSnapshot snapshot) {
        String text = snapshot.screenContext;
        return text.replaceAll("\\s", "").length() < 24 || text.split("\n").length < 3;
    }
    static ScreenSnapshot mergeSnapshots(ScreenSnapshot primary, ScreenSnapshot secondary, int maxChars, int maxTerms, String source) {
        Set<String> lines = new LinkedHashSet<>();
        for (ScreenSnapshot snap : Arrays.asList(primary, secondary)) {
            for (String line : snap.screenContext.split("\n")) {
                if (!line.trim().isEmpty() && !isSensitiveLine(line)) lines.add(line.trim());
            }
        }
        String text = truncate(String.join("\n", lines), Math.min(maxChars, MAX_CHARS)).trim();
        return text.isEmpty() ? ScreenSnapshot.EMPTY : new ScreenSnapshot(text, extractScreenTerms(text, maxTerms), source);
    }
}
