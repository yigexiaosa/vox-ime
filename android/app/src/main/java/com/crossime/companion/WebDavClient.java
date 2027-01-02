package com.crossime.companion;

import java.io.*;
import java.net.*;
import java.util.*;
import java.util.concurrent.*;
import javax.net.ssl.SSLParameters;
import javax.net.ssl.SSLSocket;
import javax.net.ssl.SSLSocketFactory;
import javax.xml.parsers.DocumentBuilderFactory;
import org.w3c.dom.Element;
import org.w3c.dom.NodeList;
import org.xml.sax.InputSource;
import static java.nio.charset.StandardCharsets.*;

final class WebDavClient {
    static final int MAX_BYTES = 32 * 1024 * 1024;
    private static final ScheduledExecutorService DEADLINES = Executors.newSingleThreadScheduledExecutor(r -> {
        Thread thread = new Thread(r, "dav-timeout");
        thread.setDaemon(true);
        return thread;
    });
    private final URI origin;
    private final String basePath;
    private final String auth;

    private static boolean isPrivateTunnelHost(String host) {
        if ("voice.hub.internal".equalsIgnoreCase(host) || "localhost".equalsIgnoreCase(host)
                || "127.0.0.1".equals(host)) return true;
        if (host == null) return false;
        String[] parts = host.split("\\.", -1);
        if (parts.length != 4) return false;
        for (String part : parts) {
            if (!part.matches("0|[1-9][0-9]{0,2}") || Integer.parseInt(part) > 255) return false;
        }
        int first = Integer.parseInt(parts[0]), second = Integer.parseInt(parts[1]);
        return first == 10 || (first == 172 && second >= 16 && second <= 31)
                || (first == 192 && second == 168) || (first == 100 && second >= 64 && second <= 127);
    }

    static URI validateOrigin(String address) {
        URI uri = URI.create(address);
        String host = uri.getHost();
        boolean tunnel = isPrivateTunnelHost(host);
        if (host == null || uri.getUserInfo() != null || uri.getQuery() != null || uri.getFragment() != null
                || uri.getPort() > 65535 || uri.getPort() == 0 || !uri.getRawPath().matches("/?")
                || !("https".equalsIgnoreCase(uri.getScheme()) || (tunnel && "http".equalsIgnoreCase(uri.getScheme())))) {
            throw new IllegalArgumentException("Invalid server origin");
        }
        return uri;
    }

    static URI validateHttpsOrigin(String address) {
        URI uri = validateOrigin(address);
        if (!"https".equalsIgnoreCase(uri.getScheme())) throw new IllegalArgumentException();
        return uri;
    }

    static URI validateServiceBase(String address) {
        URI uri = URI.create(address.trim());
        String host = uri.getHost();
        boolean tunnel = isPrivateTunnelHost(host);
        String rawPath = uri.getRawPath() == null ? "" : uri.getRawPath();
        if (host == null || uri.getUserInfo() != null || uri.getQuery() != null || uri.getFragment() != null
                || uri.getPort() > 65535 || uri.getPort() == 0
                || !rawPath.matches("(?:/[a-zA-Z0-9._-]+)*/?")
                || !("https".equalsIgnoreCase(uri.getScheme()) || (tunnel && "http".equalsIgnoreCase(uri.getScheme())))) {
            throw new IllegalArgumentException("Invalid service base URL");
        }
        return uri;
    }

    static WebDavClient bearerService(String address, String token) {
        URI uri = validateServiceBase(address);
        if (token != null && !token.isEmpty() && !token.matches("[!-~]+")) throw new IllegalArgumentException();
        String path = uri.getRawPath() == null ? "" : uri.getRawPath().replaceAll("/+$", "");
        String header = (token == null || token.isEmpty()) ? "" : "Bearer " + token;
        return new WebDavClient(uri, path, header);
    }

    static WebDavClient bearerHttps(String address, String token) {
        validateHttpsOrigin(address);
        return bearer(address, token);
    }

    static WebDavClient basic(String address, String user, String password) {
        if (user.isEmpty() || user.contains(":") || password.isEmpty()) throw new IllegalArgumentException();
        String encoded = Base64.getEncoder().encodeToString((user + ":" + password).getBytes(UTF_8));
        return new WebDavClient(validateOrigin(address), "", "Basic " + encoded);
    }

    static WebDavClient bearer(String address, String token) {
        if (!token.matches("[!-~]+")) throw new IllegalArgumentException();
        return new WebDavClient(validateOrigin(address), "", "Bearer " + token);
    }

    WebDavClient(URI origin, String auth) {
        this(origin, "", auth);
    }

    WebDavClient(URI origin, String basePath, String auth) {
        this.origin = origin;
        this.basePath = basePath == null ? "" : basePath.replaceAll("/+$", "");
        this.auth = auth;
    }

    private String resolvePath(String rawPath) {
        if (basePath.isEmpty()) return rawPath;
        if (rawPath.equals(basePath) || rawPath.startsWith(basePath + "/")) return rawPath;
        if (basePath.endsWith("/v1") && rawPath.startsWith("/v1/")) {
            return basePath + rawPath.substring(3);
        }
        return basePath + rawPath;
    }

    static final class HttpFailure extends IOException {
        final int status;
        HttpFailure(int status) { super("HTTP " + status); this.status = status; }
    }

    static final class Child {
        final String name;
        final boolean directory;
        Child(String name, boolean directory) { this.name = name; this.directory = directory; }
    }

    void mkdir(String path) throws IOException { request("MKCOL", path, null, 200, 201, 301, 405); }
    void put(String path, byte[] data) throws IOException { request("PUT", path, data, 200, 201, 204); }
    byte[] get(String path) throws IOException { return request("GET", path, null, 200); }
    String refresh() throws IOException {
        return new String(request("POST", "/v1/hotwords/refresh-rime", null, 200), UTF_8);
    }
    List<Child> children(String path) throws IOException {
        return parsePropfindChildren(new String(request("PROPFIND", path, null, 207), UTF_8), path);
    }
    long probe() throws IOException {
        long start = System.nanoTime();
        exchange("PROPFIND", "/", null, null, 4000, 6000, 8, false, 200, 204, 207);
        return Math.max(1L, (System.nanoTime() - start) / 1_000_000L);
    }

    static List<Child> parsePropfindChildren(String xml, String basePath) throws IOException {
        String base = basePath.endsWith("/") ? basePath : basePath + "/";
        Map<String, Child> children = new TreeMap<>();
        // Android's built-in parser does not support every Xerces feature flag.
        if (xml.contains("<!DOCTYPE") || xml.contains("<!ENTITY")) throw new IOException("Unsafe XML");
        try {
            DocumentBuilderFactory factory = DocumentBuilderFactory.newInstance();
            factory.setNamespaceAware(true);
            factory.setExpandEntityReferences(false);
            var builder = factory.newDocumentBuilder();
            builder.setEntityResolver((publicId, systemId) -> { throw new IOException("External reference"); });
            Element root = builder.parse(new InputSource(new StringReader(xml))).getDocumentElement();
            if (!"DAV:".equals(root.getNamespaceURI()) || !"multistatus".equals(root.getLocalName()))
                throw new IOException("Unexpected WebDAV response");
            NodeList responses = root.getElementsByTagNameNS("DAV:", "response");
            for (int i = 0; i < responses.getLength(); i++) {
                Element item = (Element) responses.item(i);
                var href = item.getElementsByTagNameNS("DAV:", "href").item(0);
                if (href == null) continue;
                String path = URI.create(href.getTextContent().trim().replace(" ", "%20")).getRawPath();
                if (path == null) continue;
                boolean directory = path.endsWith("/") || item.getElementsByTagNameNS("DAV:", "collection").getLength() > 0;
                if (path.endsWith("/")) path = path.substring(0, path.length() - 1);
                int split = path.lastIndexOf('/') + 1;
                if (!decode(path.substring(0, split)).equals(base)) continue;
                String name = decode(path.substring(split));
                if (directory ? SyncNames.isDevice(name) : SyncNames.isSnapshot(name))
                    children.put(name, new Child(name, directory));
            }
            return new ArrayList<>(children.values());
        } catch (Exception invalid) { throw new IOException("Invalid DAV XML"); }
    }

    private static String decode(String part) throws IOException {
        return URLDecoder.decode(part.replace("+", "%2B"), "UTF-8");
    }

    static final class HttpResponse {
        final int status;
        final byte[] body;
        HttpResponse(int status, byte[] body) { this.status = status; this.body = body; }
    }

    private byte[] request(String method, String path, byte[] body, int... accepted) throws IOException {
        return exchange(method, path, "application/octet-stream", body, 15000, 30000, 45, true, accepted).body;
    }

    HttpResponse exchange(String method, String rawPath, String contentType, byte[] body,
                          int connectTimeoutMs, int readTimeoutMs, int deadlineSec, boolean encodePath) throws IOException {
        return exchange(method, rawPath, contentType, body, connectTimeoutMs, readTimeoutMs, deadlineSec, encodePath, 200);
    }

    private HttpResponse exchange(String method, String path, String contentType, byte[] body,
                                  int connectTimeoutMs, int readTimeoutMs, int deadlineSec, boolean encodePath,
                                  int... accepted) throws IOException {
        if (!encodePath) path = resolvePath(path);
        if (!method.matches("[A-Z]+") || !path.startsWith("/") || (!encodePath && !path.matches("/[a-zA-Z0-9/._-]*"))
                || (body != null && !contentType.matches("[ -~]+"))) throw new IOException("Invalid request");
        if (Thread.currentThread().isInterrupted()) throw new InterruptedIOException();
        if (body != null && body.length > MAX_BYTES) throw new IOException("Oversized upload");
        StringBuilder target = new StringBuilder();
        if (!encodePath) target.append(path);
        else for (String part : path.substring(1).split("/", -1)) {
            target.append('/').append(URLEncoder.encode(part, "UTF-8").replace("+", "%20"));
        }
        String header = method + " " + target + " HTTP/1.1\r\nHost: " + origin.getRawAuthority()
                + (auth == null || auth.isEmpty() ? "" : "\r\nAuthorization: " + auth)
                + "\r\nConnection: close\r\nAccept-Encoding: identity\r\n"
                + (method.equals("PROPFIND") ? "Depth: 1\r\n" : "")
                + (body != null ? "Content-Type: " + contentType + "\r\n" : "")
                + "Content-Length: " + (body == null ? 0 : body.length) + "\r\n\r\n";
        boolean tls = origin.getScheme().equalsIgnoreCase("https");
        int port = origin.getPort() == -1 ? (tls ? 443 : 80) : origin.getPort();
        try (Socket tcp = new Socket(Proxy.NO_PROXY)) {
            // SO_TIMEOUT only bounds reads, so also stop stalled uploads.
            ScheduledFuture<?> deadline = DEADLINES.schedule(() -> closeQuietly(tcp), deadlineSec, TimeUnit.SECONDS);
            try {
                tcp.connect(new InetSocketAddress(origin.getHost(), port), connectTimeoutMs);
                tcp.setSoTimeout(readTimeoutMs);
                Socket transport = tcp;
                if (tls) {
                    SSLSocketFactory ssl = (SSLSocketFactory) SSLSocketFactory.getDefault();
                    SSLSocket socket = (SSLSocket) ssl.createSocket(tcp, origin.getHost(), port, true);
                    SSLParameters params = socket.getSSLParameters();
                    params.setEndpointIdentificationAlgorithm("HTTPS");
                    socket.setSSLParameters(params);
                    socket.startHandshake();
                    transport = socket;
                }
                if (Thread.currentThread().isInterrupted()) throw new InterruptedIOException();
                OutputStream out = transport.getOutputStream();
                out.write(header.getBytes(US_ASCII));
                if (body != null) out.write(body);
                out.flush();
                return readHttpResponse(new BufferedInputStream(transport.getInputStream()), accepted);
            } finally { deadline.cancel(false); }
        }
    }

    private static void closeQuietly(Socket socket) {
        try { socket.close(); } catch (IOException ignored) {}
    }

    static byte[] readResponse(InputStream in, int... accepted) throws IOException {
        return readHttpResponse(in, accepted).body;
    }

    private static HttpResponse readHttpResponse(InputStream in, int... accepted) throws IOException {
        String[] statusLine = line(in).split(" ", 3);
        if (statusLine.length < 2 || !statusLine[1].matches("[0-9]{3}")) throw new IOException("Bad status");
        int status = Integer.parseInt(statusLine[1]);
        boolean ok = false;
        for (int expected : accepted) if (status == expected) ok = true;
        if (!ok) throw new HttpFailure(status);
        Map<String,String> headers = new TreeMap<>(String.CASE_INSENSITIVE_ORDER);
        for (int count = 0; ; count++) {
            String header = line(in);
            if (header.isEmpty()) break;
            int colon = header.indexOf(':');
            if (count > 128 || colon < 1) throw new IOException("Bad headers");
            headers.put(header.substring(0, colon), header.substring(colon + 1).trim());
        }
        if (status == 204) return new HttpResponse(status, new byte[0]);
        if (headers.containsKey("Transfer-Encoding")) {
            if (!"chunked".equalsIgnoreCase(headers.get("Transfer-Encoding"))) throw new IOException("Encoding");
            ByteArrayOutputStream result = new ByteArrayOutputStream();
            while (true) {
                int length = length(line(in).split(";", 2)[0].trim(), 16);
                if (length == 0) return new HttpResponse(status, result.toByteArray());
                copy(in, result, length);
                if (!line(in).isEmpty()) throw new IOException("Chunk framing");
            }
        }
        ByteArrayOutputStream result = new ByteArrayOutputStream();
        copy(in, result, headers.containsKey("Content-Length") ? length(headers.get("Content-Length"), 10) : -1);
        return new HttpResponse(status, result.toByteArray());
    }

    private static int length(String value, int radix) throws IOException {
        try {
            int n = Integer.parseInt(value, radix);
            if (n >= 0 && n <= MAX_BYTES) return n;
        } catch (NumberFormatException ignored) {}
        throw new IOException("Invalid body length");
    }

    static byte[] readBounded(InputStream input) throws IOException {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        copy(input, out, -1);
        return out.toByteArray();
    }

    private static void copy(InputStream in, ByteArrayOutputStream out, int remaining) throws IOException {
        byte[] buffer = new byte[8192];
        while (remaining != 0) {
            if (Thread.currentThread().isInterrupted()) throw new InterruptedIOException();
            int n = in.read(buffer, 0, remaining < 0 ? buffer.length : Math.min(remaining, buffer.length));
            if (n < 0) {
                if (remaining > 0) throw new EOFException();
                return;
            }
            if (out.size() + n > MAX_BYTES) throw new IOException("Response too large");
            out.write(buffer, 0, n);
            if (remaining > 0) remaining -= n;
        }
    }

    private static String line(InputStream input) throws IOException {
        StringBuilder s = new StringBuilder();
        while (s.length() < 8192) {
            int b = input.read();
            if (b == -1) throw new EOFException();
            if (b == '\n') return s.toString();
            if (b != '\r') s.append((char)b);
        }
        throw new IOException("HTTP line too long");
    }
}
