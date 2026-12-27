package com.crossime.companion;

import com.sun.net.httpserver.HttpServer;
import java.io.*;
import java.net.*;
import java.util.*;
import static java.nio.charset.StandardCharsets.UTF_8;

public final class RimeSyncEngineTest {
    static void check(boolean value) { if (!value) throw new AssertionError(); }
    static byte[] bytes(String text) { return text.getBytes(UTF_8); }

    private static void names() {
        for (String name : new String[]{"lock", "LOCK", "con .txt", "NUL", "Lpt1", "a..b", "../x", "x.userdb", "a.USERDB.TXT", "a/", "a\\b", "x ", "a.", "", " x", ".", "a:b", "COM¹"})
            check(!SyncNames.isDevice(name));
        for (String name : new String[]{"android_phone", "PC + 电脑", "x.y", "AUX2"}) check(SyncNames.isDevice(name));
        check(SyncNames.isSnapshot("雾凇+词库.userdb.txt"));
        for (String name : new String[]{".userdb.txt", "LOCK", "a.userdb", "PRN.userdb.txt", "a.userdb.txt/", "a.userdb.txt.tmp"}) check(!SyncNames.isSnapshot(name));
        for (String url : new String[]{"http://example.com", "http://voice.hub.internal.evil", "http://x@voice.hub.internal", "https://test.org/path"}) {
            try { WebDavClient.validateOrigin(url); throw new AssertionError(); } catch (IllegalArgumentException expected) {}
        }
        WebDavClient.validateOrigin("http://voice.hub.internal:8767");
        WebDavClient.validateOrigin("https://example.com");
        for (String host : List.of("192.168.1.10", "10.0.0.2", "172.16.0.2", "100.64.1.2", "127.0.0.1", "localhost")) {
            WebDavClient.validateOrigin("http://" + host + ":8767");
        }
        for (String host : List.of("100.63.0.1", "100.128.0.1", "172.32.0.1", "8.8.8.8", "example.com",
                "10.1.2.3.example.com", "10.1.2.256", "010.0.0.1")) {
            try { WebDavClient.validateOrigin("http://" + host + ":8767"); throw new AssertionError(); }
            catch (IllegalArgumentException expected) {}
        }
    }

    static String listing(String... paths) {
        StringBuilder xml = new StringBuilder("<d:multistatus xmlns:d='DAV:'>");
        for (String path : paths) {
            xml.append("<d:response><d:href>").append(path).append("</d:href>");
            if (path.endsWith("/pc")) xml.append("<d:propstat><d:prop><d:resourcetype><d:collection/></d:resourcetype></d:prop></d:propstat>");
            xml.append("</d:response>");
        }
        return xml.append("</d:multistatus>").toString();
    }

    private static void protocol() throws Exception {
        var children = WebDavClient.parsePropfindChildren(listing("/rime/", "/rime/pc", "/rime/pc", "/rime/pc/a.userdb.txt", "/rime/LOCK/", "/rime/%2E%2E/", "/rime/%2Fx/", "/rime/a.userdb/", "/other/a/", "https://host/rime/a%20+b/"), "/rime");
        check(children.size() == 2 && children.get(0).name.equals("a +b") && children.get(1).directory);
        var snapshots = WebDavClient.parsePropfindChildren(listing("/rime/a%20+b/%E8%AF%8D.userdb.txt", "/rime/a%20+b/installation.yaml"), "/rime/a +b/");
        check(snapshots.size() == 1 && snapshots.get(0).name.equals("词.userdb.txt"));
        try { WebDavClient.parsePropfindChildren("<!DOCTYPE x><x/>", "/"); throw new AssertionError(); } catch (IOException expected) {}
        String status = "HTTP/1.1 200 OK\r\n";
        for (String response : new String[]{"Content-Length: 3\r\n\r\nabc", "Transfer-Encoding: chunked\r\n\r\n2;x=1\r\nab\r\n1\r\nc\r\n0\r\n\r\n", "\r\nabc"})
            check(Arrays.equals(WebDavClient.readResponse(new ByteArrayInputStream(bytes(status + response)), 200), bytes("abc")));
        try { WebDavClient.readResponse(new ByteArrayInputStream(bytes(status + "Content-Length: 4\r\n\r\nabc")), 200); throw new AssertionError(); } catch (EOFException expected) {}
        check(RimeSyncEngine.countTerms("{\"rime_terms\": []}") == 0);
        check(RimeSyncEngine.countTerms("{\"manual_terms\":[\"rime_terms\"],\"rime_terms\":[\"a,b\",\"a\\\"b\",\"[]\"]}") == 3);
    }

    static class MemoryStorage implements SyncStorage {
        final Map<String,byte[]> downloaded = new HashMap<>();
        public Map<String,byte[]> readDeviceSnapshots(String device) {
            check(device.equals("android_phone"));
            return Map.of("phone.userdb.txt",bytes("local"),"LOCK",bytes("skip"),"default.yaml",bytes("ignore"));
        }
        public boolean writePeerSnapshotIfChanged(String peer, String name, byte[] data) {
            check(peer.equals("pc_windows") && name.equals("词 + a.userdb.txt"));
            return !Arrays.equals(data,downloaded.put(peer + "/" + name,data));
        }
    }

    static void exchange(WebDavClient dav, WebDavClient hub) throws Exception {
        dav.mkdir("/rime/");
        dav.mkdir("/rime/pc_windows/");
        dav.put("/rime/pc_windows/词 + a.userdb.txt",bytes("desktop"));
        dav.put("/rime/pc_windows/LOCK",bytes("skip"));
        MemoryStorage storage = new MemoryStorage();
        var engine = new RimeSyncEngine(dav, hub, storage);
        var first = engine.sync("android_phone");
        check(first.uploaded.size()==1 && first.downloaded.size()==1 && first.unchanged==0);
        check(first.hotwordCount == (hub == null ? -1 : 2) && first.timestamp > 0);
        check(Arrays.equals(dav.get("/rime/android_phone/phone.userdb.txt"),bytes("local")));
        check(Arrays.equals(storage.downloaded.get("pc_windows/词 + a.userdb.txt"),bytes("desktop")));
        var second = engine.sync("android_phone");
        check(second.downloaded.isEmpty() && second.unchanged == 1);
        try { engine.sync("../"); throw new AssertionError(); } catch (IllegalArgumentException expected) {}
    }

    private static void simulate() throws Exception {
        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        Map<String,byte[]> files = new HashMap<>();
        server.createContext("/", request -> {
            try {
                String method = request.getRequestMethod(), path = request.getRequestURI().getPath();
                String auth = request.getRequestHeaders().getFirst("Authorization");
                byte[] data = new byte[0];
                int code = 200;
                if (method.equals("POST")) {
                    check(auth.equals("Bearer test") && path.equals("/v1/hotwords/refresh-rime"));
                    data = bytes("{\"rime_terms\":[\"first\",\"second\"]}");
                } else {
                    check(auth.equals("Basic dTpw"));
                    switch (method) {
                        case "MKCOL": code = 405; break;
                        case "PUT": files.put(path,request.getRequestBody().readAllBytes()); code = 201; break;
                        case "GET": data = files.get(path); break;
                        case "PROPFIND":
                            check("1".equals(request.getRequestHeaders().getFirst("Depth")));
                            code = 207;
                            data = bytes(path.equals("/rime/") ? listing("/rime/pc_windows/", "/rime/android_phone/")
                                    : listing("/rime/pc_windows/LOCK", "/rime/pc_windows/%E8%AF%8D%20%2B%20a.userdb.txt"));
                            break;
                        default: throw new AssertionError();
                    }
                }
                request.sendResponseHeaders(code, 0);
                request.getResponseBody().write(data);
            } finally { request.close(); }
        });
        server.start();
        try {
            URI uri = URI.create("http://127.0.0.1:" + server.getAddress().getPort());
            exchange(new WebDavClient(uri,"Basic dTpw"), new WebDavClient(uri,"Bearer test"));
            check(files.size()==3);
        } finally { server.stop(0); }
    }

    public static void main(String[] args) throws Exception {
        if (args.length == 0) {
            names(); protocol(); simulate();
            System.out.println("PASS names, origins, XML, HTTP framing, refresh, two-way sync, idempotence");
        } else {
            URI origin = URI.create("http://127.0.0.1:" + Integer.parseInt(args[0]));
            try { new WebDavClient(origin, "Basic dTpiYWQ=").mkdir("/rime/"); throw new AssertionError(); }
            catch (WebDavClient.HttpFailure auth) { check(auth.status == 401); }
            exchange(new WebDavClient(origin, "Basic dTpw"), null);
            System.out.println("PASS WsgiDAV authentication, MKCOL, PUT, PROPFIND, GET and repeat sync");
        }
    }
}
