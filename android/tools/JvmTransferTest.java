package app.skyvault.android.tools;

import app.skyvault.android.model.FileItem;
import app.skyvault.android.model.FolderItem;
import app.skyvault.android.model.ShareItem;
import app.skyvault.android.model.UserInfo;
import app.skyvault.android.net.ApiClient;
import app.skyvault.android.net.CancelToken;
import app.skyvault.android.net.SkyVaultApi;
import app.skyvault.android.transfer.DownloadTarget;
import app.skyvault.android.transfer.Engines;
import app.skyvault.android.transfer.SegmentSource;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.security.MessageDigest;
import java.util.List;
import java.util.Random;

/**
 * The proof that the transfer engines of the app work.
 *
 * The engines are plain Java - no Android class is touched - so the exact
 * code that moves the bytes on a phone can be run here against a **real**
 * SkyVault backend:
 *
 *   1. a file is uploaded
 *   2. an upload that is interrupted is continued with the session of the
 *      server (the bytes must be right at the end)
 *   3. a file is downloaded and the bytes are compared
 *   4. a download that is interrupted is continued with a range request
 *      (the bytes must be right at the end)
 *
 * Usage:
 *   java -cp <classes> app.skyvault.android.tools.JvmTransferTest http://127.0.0.1:8099
 */
public class JvmTransferTest {

    private static int failures = 0;

    public static void main(String[] args) throws Exception {
        String server = args.length > 0 ? args[0] : "http://127.0.0.1:8099";
        String email = "jvm-test-" + System.currentTimeMillis() + "@example.com";
        String password = "secret1234";

        ApiClient client = new ApiClient(server, null);
        SkyVaultApi api = new SkyVaultApi(client);
        String token = api.register(email, password, "JVM test");
        client.setToken(token);
        System.out.println("== signed up as " + email);

        // ---------------------------------------------------------- the upload
        byte[] payload = new byte[5 * 1024 * 1024 + 4321];
        new Random(42).nextBytes(payload);
        File source = File.createTempFile("skyvault-upload", ".bin");
        try (OutputStream out = new FileOutputStream(source)) {
            out.write(payload);
        }
        System.out.println("== the file has " + payload.length + " bytes");

        Engines.UploadResult uploaded = Engines.upload(api, new FileSource(source), "", null,
                new Engines.Listener() {
                    @Override
                    public void onProgress(long transferred, long total) {
                        System.out.println("   " + transferred + " / " + total);
                    }
                });
        System.out.println("== uploaded as " + uploaded.fileId + " (" + uploaded.size + " bytes)");
        check("the size of the uploaded file", uploaded.size == payload.length);

        List<FileItem> files = api.files("", null, 10);
        boolean found = false;
        for (FileItem file : files) {
            if (file.id.equals(uploaded.fileId)) {
                found = true;
            }
        }
        check("the file is in the drive", found);

        // ------------------------------------------- the interrupted upload
        final String[] session = new String[1];
        final CancelToken cancel = new CancelToken();
        Engines.Listener listener = new Engines.Listener() {
            @Override
            public void onProgress(long transferred, long total) {
            }

            @Override
            public void onSession(String uploadId) {
                session[0] = uploadId;
            }
        };
        // the upload is stopped in the middle of the first segment: the
        // source cancels the transfer after a megabyte
        SegmentSource stopping = new StoppingSource(new FileSource(source), cancel, 1024 * 1024);
        try {
            Engines.upload(api, stopping, "", null, listener, cancel);
            check("the upload was interrupted", false);
        } catch (CancelToken.Cancelled exc) {
            System.out.println("== the upload was interrupted on purpose");
        }
        check("the session of the upload is known", session[0] != null && !session[0].isEmpty());

        Engines.UploadResult resumed = Engines.upload(api, new FileSource(source), "", session[0],
                new Engines.Listener() {
                    @Override
                    public void onProgress(long transferred, long total) {
                        System.out.println("   " + transferred + " / " + total);
                    }
                });
        System.out.println("== the upload was continued as " + resumed.fileId
                + " (" + resumed.size + " bytes)");
        check("the continued upload has the right size", resumed.size == payload.length);

        // the bytes of the continued upload have to be right as well
        File continuedFile = File.createTempFile("skyvault-continued", ".bin");
        if (!continuedFile.delete()) {
            System.out.println("   (the file could not be removed)");
        }
        Engines.download(api, resumed.fileId, new FileTarget(continuedFile), null,
                new Engines.Listener() {
                    @Override
                    public void onProgress(long transferred, long total) {
                    }
                });
        check("the bytes of the continued upload are the same", sameFile(continuedFile, payload));

        // -------------------------------------------------------- the download
        File target = File.createTempFile("skyvault-download", ".bin");
        if (!target.delete()) {
            System.out.println("   (the file could not be removed)");
        }
        FileTarget fileTarget = new FileTarget(target);
        Engines.DownloadResult downloaded = Engines.download(api, uploaded.fileId, fileTarget,
                null, new Engines.Listener() {
                    @Override
                    public void onProgress(long transferred, long total) {
                    }
                });
        System.out.println("== downloaded " + downloaded.bytes + " bytes");
        check("the download has the right size", downloaded.bytes == payload.length);
        check("the bytes are the same", sameFile(target, payload));

        // ------------------------------------------- the interrupted download
        File partial = File.createTempFile("skyvault-partial", ".bin");
        if (!partial.delete()) {
            System.out.println("   (the file could not be removed)");
        }
        final long[] limit = {1024 * 1024};
        FileTarget partialTarget = new FileTarget(partial);
        try {
            Engines.download(api, uploaded.fileId, partialTarget, null, new Engines.Listener() {
                @Override
                public void onProgress(long transferred, long total) {
                    if (transferred > limit[0]) {
                        throw new RuntimeException("stop");
                    }
                }
            });
            check("the download was interrupted", false);
        } catch (RuntimeException exc) {
            System.out.println("== the download was interrupted on purpose ("
                    + partial.length() + " bytes are there)");
        }
        check("the partial file has bytes", partial.length() > 0);

        Engines.DownloadResult continued = Engines.download(api, uploaded.fileId,
                new FileTarget(partial), null, new Engines.Listener() {
                    @Override
                    public void onProgress(long transferred, long total) {
                    }
                });
        System.out.println("== the download was continued: " + continued.bytes + " bytes");
        check("the continued download has the right size", continued.bytes == payload.length);
        check("the continued bytes are the same", sameFile(partial, payload));

        source.delete();
        target.delete();
        partial.delete();

        // ------------------------------------------------- the drive itself
        //
        // The screens of the app only ask these methods, so what is proven
        // here is the whole contract of the app with the server: the folders,
        // the search, the renaming, the star, the links and the trash - with
        // the names of the parameters that the server really expects.
        String fileName = "";
        for (FileItem item : api.files("", null, 100)) {
            if (item.id.equals(uploaded.fileId)) {
                fileName = item.name;
            }
        }
        check("the file has a name on the server", fileName != null && !fileName.isEmpty());

        UserInfo account = api.me();
        check("the token belongs to the account", email.equals(account.email));
        SkyVaultApi.Usage usage = api.usage();
        check("the account reports the bytes it uses", usage.usedBytes >= payload.length);
        check("the account reports the files it has", usage.fileCount >= 1);

        String folder = api.createFolder("SkyVault Test", null).id;
        check("a folder can be made", folder != null && !folder.isEmpty());
        boolean folderSeen = false;
        for (FolderItem item : api.folders(null)) {
            if ("SkyVault Test".equals(item.name)) {
                folderSeen = true;
            }
        }
        check("the folder is in the list of the folders", folderSeen);

        api.moveFile(uploaded.fileId, folder);
        boolean movedIn = false;
        for (FileItem item : api.files(folder, null, 100)) {
            if (item.id.equals(uploaded.fileId)) {
                movedIn = true;
            }
        }
        check("the file is in the folder it was moved to", movedIn);
        boolean outOfTheRoot = true;
        for (FileItem item : api.files("root", null, 100)) {
            if (item.id.equals(uploaded.fileId)) {
                outOfTheRoot = false;
            }
        }
        check("the file is no longer in the root of the drive", outOfTheRoot);

        api.renameFile(uploaded.fileId, "renamed-by-the-app.bin");
        boolean renamed = false;
        for (FileItem item : api.files(folder, null, 100)) {
            if (item.id.equals(uploaded.fileId) && "renamed-by-the-app.bin".equals(item.name)) {
                renamed = true;
            }
        }
        check("the file carries the new name", renamed);

        api.starFile(uploaded.fileId, true);
        boolean starred = false;
        for (FileItem item : api.files(folder, null, 100)) {
            if (item.id.equals(uploaded.fileId)) {
                starred = item.starred;
            }
        }
        check("the file is starred", starred);

        // the search is asked **in the folder** - the method turns an empty
        // folder into the root of the drive, and the file is not there any
        // more since it was moved
        boolean foundBySearch = false;
        for (FileItem item : api.files(folder, "renamed-by-the-app", 100)) {
            if (item.id.equals(uploaded.fileId)) {
                foundBySearch = true;
            }
        }
        check("the search finds the file", foundBySearch);
        int hidden = 0;
        for (FileItem item : api.files(folder, "qqzzxx-nothing-at-all", 100)) {
            hidden++;
        }
        check("the search hides what is not there", hidden == 0);

        String ticket = api.downloadTicket(uploaded.fileId);
        check("a ticket for the download is given", ticket != null && !ticket.isEmpty());
        check("the path of the download is built", api.downloadPath(uploaded.fileId, ticket)
                .contains("/api/files/" + SkyVaultApi.encode(uploaded.fileId) + "/download"));

        ShareItem share =
                api.createShare(uploaded.fileId, 7, null, 5);
        check("a public link is made", share != null && share.token != null
                && !share.token.isEmpty());
        boolean shareSeen = false;
        for (ShareItem item : api.shares()) {
            if (item.id.equals(share.id)) {
                shareSeen = true;
            }
        }
        check("the link is in the list of the links", shareSeen);
        check("a new link carries its token", share.token != null && !share.token.isEmpty());
        api.revokeShare(share.id);
        // the server keeps the row of a revoked link (the audit of the account
        // has to say what was handed out), so what is checked is the flag and
        // not the absence of the line
        boolean revokedSeen = false;
        for (ShareItem item : api.shares()) {
            if (item.id.equals(share.id) && item.revoked) {
                revokedSeen = true;
            }
        }
        check("the link is marked as revoked", revokedSeen);
        SkyVaultApi.Usage afterRevoke = api.usage();
        check("a revoked link is no longer counted", afterRevoke.shareCount == 0);

        api.trashFile(uploaded.fileId);
        boolean inTheDrive = true;
        for (FileItem item : api.files(folder, null, 100)) {
            if (item.id.equals(uploaded.fileId)) {
                inTheDrive = false;
            }
        }
        check("a file of the trash is not in the drive", inTheDrive);
        api.deleteFile(uploaded.fileId);
        api.deleteFolder(folder);
        boolean folderGone = true;
        for (FolderItem item : api.folders(null)) {
            if (folder.equals(item.id)) {
                folderGone = false;
            }
        }
        check("the folder is removed", folderGone);

        System.out.println();
        if (failures > 0) {
            System.out.println(failures + " CHECK(S) FAILED");
            System.exit(1);
        }
        System.out.println("ALL CHECKS PASSED");
    }

    private static void check(String what, boolean ok) {
        System.out.println((ok ? "   ok   " : "   FAIL ") + what);
        if (!ok) {
            failures++;
        }
    }

    private static boolean sameFile(File file, byte[] expected) throws Exception {
        if (!file.exists()) {
            return false;
        }
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        byte[] buffer = new byte[64 * 1024];
        try (InputStream in = new FileInputStream(file)) {
            int read;
            while ((read = in.read(buffer)) > 0) {
                digest.update(buffer, 0, read);
            }
        }
        MessageDigest other = MessageDigest.getInstance("SHA-256");
        other.update(expected);
        return MessageDigest.isEqual(digest.digest(), other.digest());
    }

    /** A file of the disk as the source of an upload. */
    static class FileSource implements SegmentSource {
        private final File file;

        FileSource(File file) {
            this.file = file;
        }

        @Override
        public String name() {
            return file.getName();
        }

        @Override
        public String mime() {
            return "application/octet-stream";
        }

        @Override
        public long length() {
            return file.length();
        }

        @Override
        public boolean isRepeatable() {
            return true;
        }

        @Override
        public InputStream open(long offset, long length) throws IOException {
            InputStream in = new FileInputStream(file);
            long skipped = 0;
            while (skipped < offset) {
                long step = in.skip(offset - skipped);
                if (step <= 0) {
                    if (in.read() < 0) {
                        throw new IOException("the file ended before the offset");
                    }
                    step = 1;
                }
                skipped += step;
            }
            return new Limited(in, length);
        }

        /** A stream that never returns more bytes than it was given. */
        static final class Limited extends InputStream {
            private final InputStream inner;
            private long remaining;

            Limited(InputStream inner, long limit) {
                this.inner = inner;
                this.remaining = limit;
            }

            @Override
            public int read() throws IOException {
                if (remaining <= 0) {
                    return -1;
                }
                int value = inner.read();
                if (value >= 0) {
                    remaining--;
                }
                return value;
            }

            @Override
            public int read(byte[] buffer, int offset, int length) throws IOException {
                if (remaining <= 0) {
                    return -1;
                }
                int wanted = (int) Math.min(length, remaining);
                int read = inner.read(buffer, offset, wanted);
                if (read > 0) {
                    remaining -= read;
                }
                return read;
            }

            @Override
            public void close() throws IOException {
                inner.close();
            }
        }
    }

    /** A source that stops the transfer after a number of bytes. */
    static class StoppingSource implements SegmentSource {
        private final SegmentSource inner;
        private final CancelToken token;
        private final long limit;

        StoppingSource(SegmentSource inner, CancelToken token, long limit) {
            this.inner = inner;
            this.token = token;
            this.limit = limit;
        }

        @Override
        public String name() {
            return inner.name();
        }

        @Override
        public String mime() {
            return inner.mime();
        }

        @Override
        public long length() {
            return inner.length();
        }

        @Override
        public boolean isRepeatable() {
            return inner.isRepeatable();
        }

        @Override
        public InputStream open(long offset, long length) throws IOException {
            return new Counting(inner.open(offset, length));
        }

        /** A stream that stops the transfer after a megabyte. */
        final class Counting extends InputStream {
            private final InputStream inner;
            private long read;

            Counting(InputStream inner) {
                this.inner = inner;
            }

            @Override
            public int read() throws IOException {
                int value = inner.read();
                if (value >= 0 && ++read >= limit) {
                    token.cancel();
                }
                return value;
            }

            @Override
            public int read(byte[] buffer, int offset, int length) throws IOException {
                int count = inner.read(buffer, offset, length);
                if (count > 0 && (read += count) >= limit) {
                    token.cancel();
                }
                return count;
            }

            @Override
            public void close() throws IOException {
                inner.close();
            }
        }
    }

    /** A file of the disk as the target of a download. */
    static class FileTarget implements DownloadTarget {
        private final File file;

        FileTarget(File file) {
            this.file = file;
        }

        @Override
        public String name() {
            return file.getName();
        }

        @Override
        public long offset() {
            return file.exists() ? file.length() : 0;
        }

        @Override
        public OutputStream streamForAppend(long offset) throws IOException {
            return new FileOutputStream(file, true);
        }

        @Override
        public InputStream streamForRead() throws IOException {
            return new FileInputStream(file);
        }

        @Override
        public void commit(long totalBytes) {
        }

        @Override
        public void pause() {
        }

        @Override
        public void abort() {
            file.delete();
        }
    }
}
