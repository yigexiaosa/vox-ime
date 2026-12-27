package com.crossime.companion;

import java.io.IOException;
import java.util.ArrayList;
import java.util.List;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

final class RimeSyncEngine {
    static final class SyncSummary {
        final List<String> uploaded = new ArrayList<>();
        final List<String> downloaded = new ArrayList<>();
        int unchanged;
        int hotwordCount = -1;
        long timestamp;
    }

    private final WebDavClient dav;
    private final WebDavClient hub;
    private final SyncStorage storage;

    RimeSyncEngine(WebDavClient dav, WebDavClient hub, SyncStorage storage) {
        this.dav = dav;
        this.hub = hub;
        this.storage = storage;
    }

    SyncSummary sync(String deviceId) throws IOException {
        if (!SyncNames.isDevice(deviceId)) throw new IllegalArgumentException("Invalid device ID");
        SyncSummary result = new SyncSummary();
        String home = "/rime/" + deviceId + "/";
        var local = storage.readDeviceSnapshots(deviceId);
        dav.mkdir("/rime/");
        dav.mkdir(home);
        for (var entry : local.entrySet()) {
            String name = entry.getKey();
            if (!SyncNames.isSnapshot(name)) continue;
            if (entry.getValue().length == 0) throw new IOException("Empty local snapshot");
            dav.put(home + name, entry.getValue());
            result.uploaded.add(deviceId + "/" + name);
        }
        for (var peer : dav.children("/rime/")) {
            if (!peer.directory || peer.name.equalsIgnoreCase(deviceId)) continue;
            String folder = "/rime/" + peer.name + "/";
            for (var snapshot : dav.children(folder)) {
                if (snapshot.directory || !SyncNames.isSnapshot(snapshot.name)) continue;
                byte[] data = dav.get(folder + snapshot.name);
                if (data.length == 0) throw new IOException("Empty remote snapshot");
                if (storage.writePeerSnapshotIfChanged(peer.name, snapshot.name, data)) {
                    result.downloaded.add(peer.name + "/" + snapshot.name);
                } else result.unchanged++;
            }
        }
        if (hub != null) result.hotwordCount = countTerms(hub.refresh());
        result.timestamp = System.currentTimeMillis();
        return result;
    }

    // The hub returns a flat string array. Count JSON string tokens, including escaped quotes and commas.
    static int countTerms(String json) throws IOException {
        String string = "\"(?:[^\"\\\\]++|\\\\.)*+\"";
        Matcher field = Pattern.compile(string + "|\\s+").matcher(json);
        Pattern array = Pattern.compile("\\s*:\\s*\\[\\s*");
        Pattern term = Pattern.compile(string + "\\s*([,\\]])\\s*");
        while (field.find()) {
            if (!field.group().equals("\"rime_terms\"")) continue;
            Matcher start = array.matcher(json).region(field.end(), json.length());
            if (!start.lookingAt()) continue;
            int position = start.end();
            if (json.startsWith("]", position)) return 0;
            int count = 0;
            Matcher item = term.matcher(json);
            while (item.region(position, json.length()).lookingAt()) {
                count++;
                if (item.group(1).equals("]")) return count;
                position = item.end();
            }
            break;
        }
        throw new IOException("Invalid hub response");
    }
}
