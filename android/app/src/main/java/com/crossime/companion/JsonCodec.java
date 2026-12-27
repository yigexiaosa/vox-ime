package com.crossime.companion;

import java.io.IOException;
import java.util.*;
import java.util.regex.*;

final class JsonCodec {
    private static final Pattern NUMBER = Pattern.compile("-?(?:0|[1-9][0-9]*)(?:\\.[0-9]+)?(?:[eE][+-]?[0-9]+)?");
    private final String source;
    private int index;

    private JsonCodec(String source) { this.source = source; }

    static Object parse(String source) throws IOException {
        JsonCodec reader = new JsonCodec(source);
        Object value = reader.value(0);
        reader.whitespace();
        if (reader.index != source.length()) throw invalid();
        return value;
    }

    private static IOException invalid() { return new IOException("Invalid JSON"); }
    private void whitespace() {
        while (index < source.length() && " \t\r\n".indexOf(source.charAt(index)) >= 0) index++;
    }
    private boolean take(char expected) {
        if (index == source.length() || source.charAt(index) != expected) return false;
        index++;
        return true;
    }
    private Object value(int depth) throws IOException {
        whitespace();
        if (depth > 64 || index == source.length()) throw invalid();
        if (take('"')) return string();
        if (take('{')) {
            Map<String,Object> map = new LinkedHashMap<>();
            whitespace();
            if (take('}')) return map;
            do {
                whitespace();
                if (!take('"')) throw invalid();
                String key = string();
                whitespace();
                if (!take(':')) throw invalid();
                map.put(key, value(depth + 1));
                whitespace();
            } while (take(','));
            if (!take('}')) throw invalid();
            return map;
        }
        if (take('[')) {
            List<Object> list = new ArrayList<>();
            whitespace();
            if (take(']')) return list;
            do { list.add(value(depth + 1)); whitespace(); } while (take(','));
            if (!take(']')) throw invalid();
            return list;
        }
        if (source.startsWith("true", index)) { index += 4; return true; }
        if (source.startsWith("false", index)) { index += 5; return false; }
        if (source.startsWith("null", index)) { index += 4; return null; }
        Matcher number = NUMBER.matcher(source).region(index, source.length());
        if (!number.lookingAt()) throw invalid();
        index = number.end();
        String token = number.group();
        try { return Long.valueOf(token); }
        catch (NumberFormatException fractional) {
            double result = Double.parseDouble(token);
            if (!Double.isFinite(result)) throw invalid();
            return result;
        }
    }

    private String string() throws IOException {
        StringBuilder out = new StringBuilder();
        while (index < source.length()) {
            char ch = source.charAt(index++);
            if (ch == '"') return out.toString();
            if (ch < 32) throw invalid();
            if (ch != '\\') { out.append(ch); continue; }
            if (index == source.length()) throw invalid();
            char escape = source.charAt(index++);
            if (escape == 'u') {
                if (index + 4 > source.length()) throw invalid();
                int code = 0;
                for (int i = 0; i < 4; i++) {
                    char digit = source.charAt(index++);
                    int hex = Character.digit(digit, 16);
                    if (digit > 127 || hex < 0) throw invalid();
                    code = code * 16 + hex;
                }
                out.append((char)code);
            } else {
                int pos = "\"\\/bfnrt".indexOf(escape);
                if (pos < 0) throw invalid();
                out.append("\"\\/\b\f\n\r\t".charAt(pos));
            }
        }
        throw invalid();
    }

    static Map<String,Object> object(Object... pairs) {
        Map<String,Object> result = new LinkedHashMap<>();
        for (int i = 0; i < pairs.length; i += 2) result.put((String)pairs[i], pairs[i + 1]);
        return result;
    }

    static String stringify(Object value) {
        StringBuilder out = new StringBuilder();
        write(out, value);
        return out.toString();
    }
    private static void write(StringBuilder out, Object value) {
        if (value == null || value instanceof Boolean) out.append(value);
        else if (value instanceof Number && NUMBER.matcher(value.toString()).matches()) out.append(value);
        else if (value instanceof String) {
            String text = (String)value;
            out.append('"');
            for (int i = 0; i < text.length(); i++) {
                char ch = text.charAt(i);
                if (ch == '"' || ch == '\\') out.append('\\').append(ch);
                else if (ch < 32 || Character.isSurrogate(ch)) out.append(String.format(Locale.ROOT,"\\u%04x", (int)ch));
                else out.append(ch);
            }
            out.append('"');
        } else if (value instanceof Map) {
            out.append('{');
            boolean first = true;
            for (Map.Entry<?,?> entry : ((Map<?,?>)value).entrySet()) {
                if (!(entry.getKey() instanceof String)) throw new IllegalArgumentException();
                if (!first) out.append(',');
                first = false;
                write(out, entry.getKey()); out.append(':'); write(out, entry.getValue());
            }
            out.append('}');
        } else if (value instanceof List) {
            out.append('[');
            boolean first = true;
            for (Object item : (List<?>)value) {
                if (!first) out.append(',');
                first = false;
                write(out, item);
            }
            out.append(']');
        } else throw new IllegalArgumentException();
    }

    @SuppressWarnings("unchecked") static Map<String,Object> asObject(Object value) {
        return value instanceof Map ? (Map<String,Object>)value : Collections.emptyMap();
    }
    static List<?> asList(Object value) { return value instanceof List ? (List<?>)value : Collections.emptyList(); }
    static String asString(Object value) { return value instanceof String ? (String)value : ""; }
    static boolean asBool(Object value) { return Boolean.TRUE.equals(value); }
}
