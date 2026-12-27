package com.crossime.companion;

import java.util.Locale;
import java.util.regex.Pattern;

final class SyncNames {
    private static final Pattern SEGMENT = Pattern.compile("[\\p{L}\\p{N}_-][\\p{L}\\p{N}_ .+-]*");
    private static final Pattern RESERVED = Pattern.compile("CON|PRN|AUX|NUL|CONIN\\$|CONOUT\\$|(?:COM|LPT)[1-9¹²³]");

    static boolean isSafeSegment(String name) {
        if (name == null || !SEGMENT.matcher(name).matches() || name.contains("..")
                || name.endsWith(" ") || name.endsWith(".")) return false;
        String stem = name.split("\\.", 2)[0].trim().toUpperCase(Locale.ROOT);
        return !RESERVED.matcher(stem).matches();
    }

    static boolean isSnapshot(String name) {
        return isSafeSegment(name) && name.endsWith(".userdb.txt");
    }

    static boolean isDevice(String name) {
        if (!isSafeSegment(name)) return false;
        String lower = name.toLowerCase(Locale.ROOT);
        return !lower.equals("lock") && !lower.endsWith(".userdb") && !lower.endsWith(".userdb.txt");
    }

    private SyncNames() {}
}
