package app.skyvault.android.net;

import app.skyvault.android.util.Json;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.ProtocolException;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * The client of the SkyVault API.
 *
 * It speaks to the **same** backend as the web app - nothing of the server
 * is re-implemented for the phone. The class has no Android dependency at
 * all, so the exact code that moves the bytes on the device can also be run
 * on a plain JVM against a real backend (see {@code tools/}).
 *
 * Two things matter for a phone:
 *
 * * **Nothing is buffered.** The download writes every block straight into
 *   the file, the upload streams every segment into the socket - the memory
 *   of the app stays flat, no matter how big the file is.
 * * **Every request can be interrupted.** The sockets are short lived and
 *   the transfer engines keep their state, so a call that dies in the
 *   tunnel is continued where it stopped.
 */
public class ApiClient {

    /** The exception of a failed request. */
    public static class ApiException extends IOException {
        private final int status;
        private final String body;

        public ApiException(int status, String message, String body) {
            super(message);
            this.status = status;
            this.body = body;
        }

        public int status() {
            return status;
        }

        public String body() {
            return body;
        }

        /** The message of the server, if it sent one. */
        public String detail() {
            if (body == null || body.isEmpty()) {
                return getMessage();
            }
            try {
                Map<String, Object> parsed = Json.parseObject(body);
                String detail = Json.optString(parsed, "detail");
                if (detail != null && !detail.isEmpty()) {
                    return detail;
                }
            } catch (RuntimeException ignored) {
                // the body is not JSON - the raw text is the best we have
            }
            return getMessage();
        }
    }

    /** The listener of a streamed download. */
    public interface ProgressListener {
        /**
         * Called after every block of the file.
         *
         * The listener may throw - that stops the download at once.
         */
        void onProgress(long transferred, long total) throws IOException;
    }

    private final String baseUrl;
    private String token;

    public ApiClient(String baseUrl, String token) {
        this.baseUrl = stripTrailingSlash(baseUrl);
        this.token = token;
    }

    public String baseUrl() {
        return baseUrl;
    }

    public void setToken(String token) {
        this.token = token;
    }

    public boolean hasToken() {
        return token != null && !token.isEmpty();
    }

    private static String stripTrailingSlash(String url) {
        String value = url == null ? "" : url.trim();
        while (value.endsWith("/")) {
            value = value.substring(0, value.length() - 1);
        }
        return value;
    }

    // ---------------------------------------------------------------- basics

    public Map<String, Object> get(String path) throws IOException {
        return request("GET", path, null, null, 0);
    }

    public Map<String, Object> post(String path, Map<String, Object> body) throws IOException {
        return request("POST", path, body, null, 0);
    }

    public Map<String, Object> put(String path, Map<String, Object> body) throws IOException {
        return request("PUT", path, body, null, 0);
    }

    public Map<String, Object> patch(String path, Map<String, Object> body) throws IOException {
        return request("PATCH", path, body, null, 0);
    }

    /** A request whose answer is a JSON array (the folders and the shares). */
    public List<Object> getList(String path) throws IOException {
        HttpURLConnection connection = open("GET", path);
        try {
            int status = connection.getResponseCode();
            String text = readAll(status >= 400 ? connection.getErrorStream() : connection.getInputStream());
            if (status >= 400) {
                throw new ApiException(status, "the server answered " + status, text);
            }
            Object parsed = Json.parse(text);
            if (!(parsed instanceof List)) {
                throw new ApiException(status, "the server did not answer with a list", text);
            }
            @SuppressWarnings("unchecked")
            List<Object> list = (List<Object>) parsed;
            return list;
        } finally {
            connection.disconnect();
        }
    }

    public void delete(String path) throws IOException {
        request("DELETE", path, null, null, 0);
    }

    /**
     * Puts the method on the request, whatever the HTTP library of the system
     * happens to know.
     *
     * The `HttpURLConnection` of Java carries a **fixed list** of methods and
     * answers with "Invalid HTTP method: PATCH" for anything outside it. The
     * phone usually gets through with PATCH, because the HTTP library of
     * Android knows it - but a plain Java does not, and a rename, a move, a
     * star or a profile change would then die with an exception that has
     * nothing to do with the account or with the server. Where the method is
     * refused the request goes out as POST with the method it meant in
     * `X-HTTP-Method-Override`, and the server turns it back into what was
     * asked for.
     */
    static void setMethod(HttpURLConnection connection, String method) throws IOException {
        try {
            connection.setRequestMethod(method);
        } catch (ProtocolException refused) {
            connection.setRequestMethod("POST");
            connection.setRequestProperty("X-HTTP-Method-Override", method);
        }
    }

    private HttpURLConnection open(String method, String path) throws IOException {
        URL url = new URL(baseUrl + path);
        HttpURLConnection connection = (HttpURLConnection) url.openConnection();
        setMethod(connection, method);
        connection.setConnectTimeout(20_000);
        connection.setReadTimeout(60_000);
        connection.setUseCaches(false);
        connection.setInstanceFollowRedirects(true);
        if (token != null && !token.isEmpty()) {
            connection.setRequestProperty("Authorization", "Bearer " + token);
        }
        connection.setRequestProperty("Accept", "application/json");
        connection.setRequestProperty("User-Agent", "SkyVault-Android/1.1.0");
        return connection;
    }

    private Map<String, Object> request(
            String method, String path, Map<String, Object> body, Map<String, String> headers, int retries)
            throws IOException {
        HttpURLConnection connection = open(method, path);
        try {
            if (headers != null) {
                for (Map.Entry<String, String> header : headers.entrySet()) {
                    connection.setRequestProperty(header.getKey(), header.getValue());
                }
            }
            if (body != null) {
                byte[] payload = Json.write(body).getBytes(StandardCharsets.UTF_8);
                connection.setDoOutput(true);
                connection.setRequestProperty("Content-Type", "application/json");
                connection.setFixedLengthStreamingMode(payload.length);
                try (OutputStream out = connection.getOutputStream()) {
                    out.write(payload);
                }
            }
            int status = connection.getResponseCode();
            String text = readAll(status >= 400 ? connection.getErrorStream() : connection.getInputStream());
            if (status >= 400) {
                // a flaky connection is worth one more try - the request is idempotent
                if (status >= 500 && retries < 2) {
                    sleep(400L * (retries + 1));
                    return request(method, path, body, headers, retries + 1);
                }
                throw new ApiException(status, "the server answered " + status, text);
            }
            if (text.isEmpty()) {
                return Json.object();
            }
            return Json.parseObject(text);
        } finally {
            connection.disconnect();
        }
    }

    private static void sleep(long millis) {
        try {
            Thread.sleep(millis);
        } catch (InterruptedException exc) {
            Thread.currentThread().interrupt();
        }
    }

    static String readAll(InputStream in) throws IOException {
        if (in == null) {
            return "";
        }
        try (InputStream stream = in) {
            ByteArrayOutputStream buffer = new ByteArrayOutputStream();
            byte[] chunk = new byte[8192];
            int read;
            while ((read = stream.read(chunk)) > 0) {
                buffer.write(chunk, 0, read);
            }
            return buffer.toString(StandardCharsets.UTF_8.name());
        }
    }

    // -------------------------------------------------------------- transfer

    /**
     * Downloads a file into a stream.
     *
     * @param path       the path of the file (with the ticket as a query)
     * @param rangeStart the first byte to read, {@code 0} for the whole file
     * @param output     where the bytes go
     * @param listener   notified about the progress, may be {@code null}
     */
    public long download(
            String path, long rangeStart, OutputStream output, ProgressListener listener) throws IOException {
        return download(path, rangeStart, output, listener, null);
    }

    /**
     * Downloads a file into a stream.
     *
     * @param token the switch of the transfer - the download stops at once
     *              when it is cancelled
     */
    public long download(
            String path, long rangeStart, OutputStream output, ProgressListener listener,
            CancelToken token) throws IOException {
        HttpURLConnection connection = open("GET", path);
        try {
            if (rangeStart > 0) {
                connection.setRequestProperty("Range", "bytes=" + rangeStart + "-");
            }
            int status = connection.getResponseCode();
            if (status >= 400) {
                throw new ApiException(status, "the download failed (" + status + ")",
                        readAll(connection.getErrorStream()));
            }
            long total = contentLength(connection);
            long transferred = 0;
            try (InputStream in = connection.getInputStream()) {
                byte[] chunk = new byte[64 * 1024];
                int read;
                while ((read = in.read(chunk)) > 0) {
                    if (token != null) {
                        token.check();
                    }
                    output.write(chunk, 0, read);
                    transferred += read;
                    if (listener != null) {
                        listener.onProgress(transferred, total);
                    }
                }
                output.flush();
            }
            return transferred;
        } finally {
            connection.disconnect();
        }
    }

    /**
     * Uploads one segment of a file.
     *
     * @param path   the path of the segment
     * @param source the bytes of the segment
     * @param length the number of bytes of the segment
     * @param sha256 the checksum of the segment, may be {@code null}
     */
    public Map<String, Object> uploadSegment(
            String path, InputStream source, long length, String sha256) throws IOException {
        return uploadSegment(path, source, length, sha256, null);
    }

    /**
     * Uploads one segment of a file.
     *
     * @param token the switch of the transfer - the upload stops at once
     *              when it is cancelled
     */
    public Map<String, Object> uploadSegment(
            String path, InputStream source, long length, String sha256, CancelToken token)
            throws IOException {
        HttpURLConnection connection = open("PUT", path);
        try {
            connection.setDoOutput(true);
            connection.setRequestProperty("Content-Type", "application/octet-stream");
            connection.setFixedLengthStreamingMode((int) Math.min(length, Integer.MAX_VALUE));
            if (sha256 != null && !sha256.isEmpty()) {
                connection.setRequestProperty("X-Content-SHA256", sha256);
            }
            try (OutputStream out = connection.getOutputStream()) {
                byte[] chunk = new byte[64 * 1024];
                long remaining = length;
                while (remaining > 0) {
                    if (token != null) {
                        token.check();
                    }
                    int wanted = (int) Math.min(chunk.length, remaining);
                    int read = source.read(chunk, 0, wanted);
                    if (read <= 0) {
                        break;
                    }
                    out.write(chunk, 0, read);
                    remaining -= read;
                }
                out.flush();
            }
            int status = connection.getResponseCode();
            String text = readAll(status >= 400 ? connection.getErrorStream() : connection.getInputStream());
            if (status >= 400) {
                throw new ApiException(status, "the upload failed (" + status + ")", text);
            }
            return text.isEmpty() ? Json.object() : Json.parseObject(text);
        } finally {
            connection.disconnect();
        }
    }

    private static long contentLength(HttpURLConnection connection) {
        String header = connection.getHeaderField("Content-Length");
        if (header != null) {
            try {
                return Long.parseLong(header.trim());
            } catch (NumberFormatException ignored) {
                // the length is unknown - the progress is then only relative
            }
        }
        return -1;
    }

    /** The query parameters of a path, as the backend expects them. */
    public static Map<String, String> query(Map<String, String> parameters) {
        return parameters == null ? new LinkedHashMap<>() : parameters;
    }

    /** The names of the headers that are used for the downloads. */
    public static Map<String, String> headers(String name, String value) {
        Map<String, String> headers = new LinkedHashMap<>();
        if (name != null) {
            headers.put(name, value);
        }
        return headers;
    }

    /** A list that is never {@code null}. */
    public static List<String> emptyIfNull(List<String> list) {
        return list == null ? new ArrayList<>() : list;
    }
}
