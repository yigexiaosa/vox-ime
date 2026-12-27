package com.crossime.companion;

import java.io.*;
import java.util.*;
import static java.nio.charset.StandardCharsets.UTF_8;
import static com.crossime.companion.JsonCodec.*;

class HubVoiceClient {
    private final WebDavClient http;
    HubVoiceClient(WebDavClient http) { this.http = http; }

    static final class HealthResult {
        final String status;
        final boolean asrConfigured, llmConfigured;
        HealthResult(Map<String,Object> payload) {
            status = asString(payload.get("status"));
            asrConfigured = asBool(payload.get("asr_configured"));
            llmConfigured = asBool(payload.get("llm_configured"));
        }
    }
    HealthResult health() throws IOException {
        byte[] data = http.exchange("GET", "/health", null, null, 2500, 4000, 6, false).body;
        return new HealthResult(asObject(parse(new String(data, UTF_8))));
    }
    private static void field(ByteArrayOutputStream out, String boundary, String name, String value) throws IOException {
        out.write(("--" + boundary + "\r\nContent-Disposition: form-data; name=\"" + name + "\"\r\n\r\n" + value + "\r\n").getBytes(UTF_8));
    }
    VoiceResult finalizeVoice(byte[] wav, String draft, VoiceContext context) throws IOException {
        byte[] body;
        String type;
        if (wav != null && wav.length > 0) {
            String boundary = "Voice" + UUID.randomUUID();
            type = "multipart/form-data; boundary=" + boundary;
            ByteArrayOutputStream out = new ByteArrayOutputStream(wav.length + 2048);
            field(out, boundary, "draft_text", draft);
            field(out, boundary, "mode", context.mode);
            field(out, boundary, "context", stringify(context.toJsonMap()));
            out.write(("--" + boundary + "\r\nContent-Disposition: form-data; name=\"audio\"; filename=\"voice.wav\"\r\nContent-Type: audio/wav\r\n\r\n").getBytes(UTF_8));
            out.write(wav);
            out.write(("\r\n--" + boundary + "--\r\n").getBytes(UTF_8));
            body = out.toByteArray();
        } else {
            type = "application/json";
            body = stringify(object("draft_text", draft, "asr_text", draft, "mode", context.mode, "context", context.toJsonMap())).getBytes(UTF_8);
        }
        byte[] response = http.exchange("POST", "/v1/voice/finalize", type, body, 2500, 25000, 30, false).body;
        Map<String,Object> result = asObject(parse(new String(response, UTF_8)));
        String text = asString(result.get("text")).trim(), status = asString(result.get("llm_status"));
        if (!context.mode.equals(result.get("mode")) || text.isEmpty()) throw new IOException("Invalid Hub response");
        String source = asString(result.get("asr_source"));
        String notice = source.equals("draft_fallback") ? "中枢使用本机草稿" : "中枢识别";
        if (status.equals("ok")) notice += " · 已整理";
        if (status.equals("fallback") || status.equals("unconfigured")) notice += " · 未校对";
        return new VoiceResult(text, asString(result.get("asr_text")), context.mode, "hub", source, status,
                asString(result.get("polish_tier")), notice);
    }
}
