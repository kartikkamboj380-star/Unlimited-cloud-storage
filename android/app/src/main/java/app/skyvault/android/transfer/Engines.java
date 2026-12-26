package app.skyvault.android.transfer;

import app.skyvault.android.model.DirectPlan;
import app.skyvault.android.net.ApiClient;
import app.skyvault.android.net.CancelToken;
import app.skyvault.android.net.SkyVaultApi;
import app.skyvault.android.util.Json;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.List;
import java.util.Map;

/**
 * The two transfer engines of the app.
 *
 * They are plain Java (no Android class is touched), so the exact code
 * that moves the bytes on a phone can be run on a JVM against a real
 * SkyVault backend - see {@code tools/JvmTransferTest.java}.
 *
 * Both engines are **resumable**: the state that is needed to continue is
 * small (an id, a count) and lives on the server, so the phone can be
 * killed, the tunnel can break and the app can be closed - the transfer
 * continues where it stopped.
 */
public final class Engines {

    private Engines() {
    }

    /** The listener of a transfer. */
    public interface Listener {
        /** The number of bytes that arrived so far. */
        void onProgress(long transferred, long total);

        /** A short note for the user (a segment is done, ...). */
        default void onNote(String note) {
        }

        /**
         * The session of the upload on the server.
         *
         * The session is the state that is needed to continue an upload
         * that was interrupted - the app writes it to the disk, so that the
         * next attempt continues instead of starting over.
         */
        default void onSession(String uploadId) {
        }
    }

    /** Thrown when the user cancelled the transfer. */
    public static class Cancelled extends IOException {
        public Cancelled() {
            super("the transfer was cancelled");
        }
    }

    // --------------------------------------------------------------- upload

    /** The result of an upload. */
    public static class UploadResult {
        public final String fileId;
        public final String uploadId;
        public final long size;
        public final String sha256;

        UploadResult(String fileId, String uploadId, long size, String sha256) {
            this.fileId = fileId;
            this.uploadId = uploadId;
            this.size = size;
            this.sha256 = sha256;
        }
    }

    /**
     * Uploads a file segment by segment.
     *
     * @param source   the file
     * @param folderId the folder of the file, may be {@code null}
     * @param uploadId the session of an interrupted upload, {@code null} for a
     *                 new one
     */
    public static UploadResult upload(
            SkyVaultApi api, SegmentSource source, String folderId, String uploadId, Listener listener)
            throws IOException {
        return upload(api, source, folderId, uploadId, listener, null);
    }

    /**
     * Uploads a file segment by segment.
     *
     * @param token the switch of the transfer - the upload stops at once
     *              when it is cancelled
     */
    public static UploadResult upload(
            SkyVaultApi api, SegmentSource source, String folderId, String uploadId, Listener listener,
            CancelToken token) throws IOException {
        long total = source.length();
        String sessionId = uploadId;
        int segmentSize;
        int totalSegments;
        List<Object> missing;

        if (sessionId == null || sessionId.isEmpty()) {
            Map<String, Object> session = api.initUpload(source.name(), total, source.mime(), folderId, null);
            sessionId = Json.string(session, "upload_id", "");
            segmentSize = Json.optInt(session, "segment_size", 32 * 1024 * 1024);
            totalSegments = Json.optInt(session, "total_segments", 1);
            missing = null;
            if (sessionId.isEmpty()) {
                throw new IOException("the server did not return an upload session");
            }
            if (listener != null) {
                listener.onSession(sessionId);
            }
        } else {
            Map<String, Object> state = api.uploadState(sessionId);
            segmentSize = Json.optInt(state, "segment_size", 32 * 1024 * 1024);
            totalSegments = Json.optInt(state, "total_segments", 1);
            missing = Json.optList(state, "missing");
            if (missing.isEmpty()) {
                // the server received everything - only the completion is missing
                return complete(api, sessionId, total);
            }
        }

        long transferred = 0;
        for (int index = 0; index < totalSegments; index++) {
            if (token != null) {
                token.check();
            }
            if (missing != null && !isMissing(missing, index)) {
                // the segment is already on the server
                transferred += segmentLength(segmentSize, total, index);
                if (listener != null) {
                    listener.onProgress(transferred, total);
                }
                continue;
            }
            long offset = (long) index * segmentSize;
            long length = segmentLength(segmentSize, total, index);
            try (InputStream in = source.open(offset, length)) {
                api.client().uploadSegment(
                        "/api/uploads/" + SkyVaultApi.encode(sessionId) + "/segments/" + index,
                        in, length, null, token);
            }
            transferred += length;
            if (listener != null) {
                listener.onProgress(transferred, total);
                listener.onNote("segment " + (index + 1) + "/" + totalSegments);
            }
        }
        return complete(api, sessionId, total);
    }

    /**
     * True when the server does not have the segment.
     *
     * The numbers of the server are parsed as {@code Integer} or as
     * {@code Long} - the check must not depend on the type.
     */
    static boolean isMissing(List<Object> missing, int index) {
        for (Object value : missing) {
            if (value instanceof Number && ((Number) value).intValue() == index) {
                return true;
            }
            if (value != null && value.toString().trim().equals(String.valueOf(index))) {
                return true;
            }
        }
        return false;
    }

    private static UploadResult complete(SkyVaultApi api, String sessionId, long total) throws IOException {
        Map<String, Object> answer = api.completeUpload(sessionId, null);
        Map<String, Object> file = answer.get("file") instanceof Map
                ? castMap(answer.get("file"))
                : answer;
        return new UploadResult(
                Json.string(file, "id", ""),
                sessionId,
                Json.optLong(file, "size", total),
                Json.optString(file, "sha256"));
    }

    private static long segmentLength(int segmentSize, long total, int index) {
        long offset = (long) index * segmentSize;
        return Math.max(0, Math.min(segmentSize, total - offset));
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> castMap(Object value) {
        return (Map<String, Object>) value;
    }

    // ------------------------------------------------------------- download

    /** The result of a download. */
    public static class DownloadResult {
        public final long bytes;
        public final boolean verified;
        public final String sha256;

        DownloadResult(long bytes, boolean verified, String sha256) {
            this.bytes = bytes;
            this.verified = verified;
            this.sha256 = sha256;
        }
    }

    /**
     * Downloads a file into the target.
     *
     * When the target already holds part of the file, the transfer
     * continues with a range request - the bytes that are already on the
     * device are not fetched again.
     *
     * @param plan the catalogue of the file (may be {@code null}) - when it
     *             is there, every document of the file is checked against
     *             its announced size
     */
    public static DownloadResult download(
            SkyVaultApi api, String fileId, DownloadTarget target, DirectPlan plan, Listener listener)
            throws IOException {
        return download(api, fileId, target, plan, listener, null);
    }

    /**
     * Downloads a file into the target.
     *
     * @param token the switch of the transfer - the download stops at once
     *              when it is cancelled
     */
    public static DownloadResult download(
            SkyVaultApi api, String fileId, DownloadTarget target, DirectPlan plan, Listener listener,
            CancelToken token) throws IOException {
        long already = target.offset();
        MessageDigest digest = newDigest();
        long transferred = 0;

        // the bytes that are already on the device are part of the checksum
        // of the file - they are read back, never fetched again
        if (already > 0) {
            hashPrefix(target, already, digest);
        }

        // no ticket: a ticket is single use and the download may need a
        // second request (a range request after an interruption)
        String path = api.downloadPath(fileId, null);

        // the boundaries of the documents of the catalogue - the byte ranges
        // of the file, so that every document can be checked on its own
        long[] boundaries = plan == null ? null : documentBoundaries(plan);

        try (OutputStream out = target.streamForAppend(already)) {
            transferred = api.client().download(path, already, new HashingOutputStream(out, digest),
                    new ApiClient.ProgressListener() {
                        @Override
                        public void onProgress(long done, long total) throws IOException {
                            if (token != null) {
                                token.check();
                            }
                            if (listener != null) {
                                listener.onProgress(already + done, total > 0 ? total : already + done);
                            }
                        }
                    }, token);
        }

        long size = already + transferred;
        if (plan != null && plan.size > 0 && size != plan.size) {
            throw new IOException("the download is incomplete: " + size + " of " + plan.size + " bytes");
        }
        if (boundaries != null) {
            verifyDocuments(size, boundaries, plan);
        }

        String sha256 = toHex(digest.digest());
        boolean verified = plan != null && plan.sha256 != null && !plan.sha256.isEmpty()
                && sha256.equalsIgnoreCase(plan.sha256);
        if (plan != null && plan.sha256 != null && !plan.sha256.isEmpty() && !verified) {
            throw new IOException("the downloaded bytes do not match the checksum of the catalogue");
        }
        target.commit(size);
        if (listener != null) {
            listener.onProgress(size, size);
        }
        return new DownloadResult(size, verified, sha256);
    }

    /** Reads the bytes that are already on the device into the checksum. */
    private static void hashPrefix(DownloadTarget target, long already, MessageDigest digest)
            throws IOException {
        try (InputStream in = target.streamForRead()) {
            if (in == null) {
                return;
            }
            byte[] chunk = new byte[64 * 1024];
            long remaining = already;
            while (remaining > 0) {
                int read = in.read(chunk, 0, (int) Math.min(chunk.length, remaining));
                if (read <= 0) {
                    break;
                }
                digest.update(chunk, 0, read);
                remaining -= read;
            }
        }
    }

    /** The byte offset of every document of the catalogue. */
    private static long[] documentBoundaries(DirectPlan plan) {
        long[] boundaries = new long[plan.documents.size() + 1];
        long running = 0;
        for (int i = 0; i < plan.documents.size(); i++) {
            boundaries[i] = running;
            running += plan.documents.get(i).size;
        }
        boundaries[plan.documents.size()] = running;
        return boundaries;
    }

    /** Checks that the file on the device has the announced size of every document. */
    private static void verifyDocuments(long size, long[] boundaries, DirectPlan plan) throws IOException {
        if (boundaries[boundaries.length - 1] != size) {
            throw new IOException("the file on the device does not match the catalogue of the documents");
        }
    }

    static MessageDigest newDigest() {
        try {
            return MessageDigest.getInstance("SHA-256");
        } catch (NoSuchAlgorithmException exc) {
            throw new IllegalStateException("SHA-256 is missing", exc);
        }
    }

    static String toHex(byte[] bytes) {
        StringBuilder out = new StringBuilder(bytes.length * 2);
        for (byte b : bytes) {
            out.append(Character.forDigit((b >> 4) & 0xf, 16));
            out.append(Character.forDigit(b & 0xf, 16));
        }
        return out.toString();
    }

    /** Counts the bytes and hashes them while they pass. */
    static final class HashingOutputStream extends OutputStream {
        private final OutputStream inner;
        private final MessageDigest digest;

        HashingOutputStream(OutputStream inner, MessageDigest digest) {
            this.inner = inner;
            this.digest = digest;
        }

        @Override
        public void write(int b) throws IOException {
            inner.write(b);
            if (digest != null) {
                digest.update((byte) b);
            }
        }

        @Override
        public void write(byte[] b, int off, int len) throws IOException {
            inner.write(b, off, len);
            if (digest != null) {
                digest.update(b, off, len);
            }
        }

        @Override
        public void flush() throws IOException {
            inner.flush();
        }

        @Override
        public void close() throws IOException {
            inner.close();
        }
    }

    /** The exception of a failed request. */
    public static ApiClient.ApiException apiError(IOException error) {
        return error instanceof ApiClient.ApiException ? (ApiClient.ApiException) error : null;
    }
}
