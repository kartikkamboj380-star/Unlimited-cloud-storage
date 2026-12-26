package app.skyvault.android.transfer;

import android.content.ContentResolver;
import android.database.Cursor;
import android.net.Uri;
import android.provider.OpenableColumns;

import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;

/**
 * A file of the device as the source of an upload.
 *
 * The file is opened through the storage access framework - the app never
 * asks for a permission to the whole storage, only for the file the user
 * picked.
 */
public class AndroidSegmentSource implements SegmentSource {

    private final ContentResolver resolver;
    private final Uri uri;
    private final String name;
    private final String mime;
    private final long length;

    public AndroidSegmentSource(ContentResolver resolver, Uri uri) throws IOException {
        this.resolver = resolver;
        this.uri = uri;
        String displayName = uri.getLastPathSegment();
        String type = resolver.getType(uri);
        long size = 0;
        try (Cursor cursor = resolver.query(uri, new String[]{OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE},
                null, null, null)) {
            if (cursor != null && cursor.moveToFirst()) {
                int nameColumn = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME);
                int sizeColumn = cursor.getColumnIndex(OpenableColumns.SIZE);
                if (nameColumn >= 0 && !cursor.isNull(nameColumn)) {
                    displayName = cursor.getString(nameColumn);
                }
                if (sizeColumn >= 0 && !cursor.isNull(sizeColumn)) {
                    size = cursor.getLong(sizeColumn);
                }
            }
        }
        this.name = displayName == null ? "file" : displayName;
        this.mime = type;
        this.length = size;
    }

    @Override
    public String name() {
        return name;
    }

    @Override
    public String mime() {
        return mime;
    }

    @Override
    public long length() {
        return length;
    }

    @Override
    public boolean isRepeatable() {
        return true;
    }

    @Override
    public InputStream open(long offset, long length) throws IOException {
        return new LimitedInputStream(openStream(offset), length);
    }

    /**
     * The bytes of the file, standing at `offset`.
     *
     * A file that is served by a descriptor can be jumped in: the second half
     * of a large upload that was interrupted is reached without reading the
     * first half again, which is what a resumed transfer is for.
     *
     * The descriptor is **not** closed here. The stream reads through it, so it
     * lives exactly as long as the stream does - a descriptor closed at the end
     * of the block that opened it leaves a stream that cannot be read from, and
     * an upload of that fails before a single byte has left the phone.
     */
    private InputStream openStream(long offset) throws IOException {
        android.os.ParcelFileDescriptor descriptor = null;
        try {
            descriptor = resolver.openFileDescriptor(uri, "r");
        } catch (IOException ignored) {
            descriptor = null;  // the provider gives streams, not files
        } catch (RuntimeException ignored) {
            descriptor = null;
        }
        if (descriptor != null) {
            try {
                if (descriptor.getStatSize() > 0) {
                    FileInputStream file = new FileInputStream(descriptor.getFileDescriptor());
                    if (offset > 0) {
                        jump(file, offset);
                    }
                    return new DescriptorInputStream(file, descriptor);
                }
            } catch (IOException | RuntimeException exc) {
                closeQuietly(descriptor);
                throw exc;
            }
            closeQuietly(descriptor);  // a size it will not admit to is not a file
            descriptor = null;
        }
        InputStream in = resolver.openInputStream(uri);
        if (in == null) {
            throw new IOException("the file could not be opened");
        }
        if (offset > 0) {
            try {
                skipFully(in, offset);
            } catch (IOException exc) {
                closeQuietly(in);
                throw exc;
            }
        }
        return in;
    }

    /** Puts the stream at `offset` without reading what came before it. */
    private static void jump(FileInputStream file, long offset) throws IOException {
        try {
            java.nio.channels.FileChannel channel = file.getChannel();
            if (channel != null && channel.isOpen()) {
                channel.position(offset);
                return;
            }
        } catch (IOException | RuntimeException ignored) {
            // not seekable after all - the long way round
        }
        skipFully(file, offset);
    }

    private static void closeQuietly(java.io.Closeable closeable) {
        if (closeable == null) {
            return;
        }
        try {
            closeable.close();
        } catch (IOException ignored) {
            // it is already gone
        }
    }

    /**
     * A stream of the file, with the descriptor that makes it possible.
     *
     * Both are closed by whoever closes the stream - which is the only way the
     * descriptor can outlive the block that opened it.
     */
    static final class DescriptorInputStream extends InputStream {
        private final FileInputStream stream;
        private final android.os.ParcelFileDescriptor descriptor;

        DescriptorInputStream(FileInputStream stream, android.os.ParcelFileDescriptor descriptor) {
            this.stream = stream;
            this.descriptor = descriptor;
        }

        @Override
        public int read() throws IOException {
            return stream.read();
        }

        @Override
        public int read(byte[] buffer, int offset, int length) throws IOException {
            return stream.read(buffer, offset, length);
        }

        @Override
        public long skip(long bytes) throws IOException {
            return stream.skip(bytes);
        }

        @Override
        public int available() throws IOException {
            return stream.available();
        }

        @Override
        public void close() {
            closeQuietly(stream);
            closeQuietly(descriptor);
        }
    }

    static void skipFully(InputStream in, long bytes) throws IOException {
        long remaining = bytes;
        while (remaining > 0) {
            long skipped = in.skip(remaining);
            if (skipped <= 0) {
                int read = in.read();
                if (read < 0) {
                    throw new IOException("the file ended before the offset");
                }
                skipped = 1;
            }
            remaining -= skipped;
        }
    }

    /** A stream that never returns more bytes than it was given. */
    static final class LimitedInputStream extends InputStream {
        private final InputStream inner;
        private long remaining;

        LimitedInputStream(InputStream inner, long limit) {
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
        public int available() throws IOException {
            return (int) Math.min(inner.available(), remaining);
        }

        @Override
        public void close() throws IOException {
            inner.close();
        }
    }

    /** A target that writes into a file of the device. */
    public static class FileTarget implements DownloadTarget {
        private final java.io.File file;
        private long offset;

        public FileTarget(java.io.File file, long offset) {
            this.file = file;
            this.offset = offset;
        }

        @Override
        public String name() {
            return file.getName();
        }

        @Override
        public long offset() {
            return offset;
        }

        @Override
        public OutputStream streamForAppend(long at) throws IOException {
            java.io.RandomAccessFile random = new java.io.RandomAccessFile(file, "rw");
            random.seek(at);
            offset = at;
            return new java.io.BufferedOutputStream(new java.io.FileOutputStream(random.getFD()), 64 * 1024) {
                @Override
                public void close() throws IOException {
                    super.close();
                    offset = random.length();
                    random.close();
                }
            };
        }

        @Override
        public java.io.InputStream streamForRead() throws IOException {
            return new java.io.FileInputStream(file);
        }

        @Override
        public void commit(long totalBytes) {
            offset = totalBytes;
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
