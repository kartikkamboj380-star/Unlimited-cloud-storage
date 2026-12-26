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
        if (offset <= 0) {
            // Nothing has to be jumped to, so nothing has to be owned: the
            // stream of the provider is given to us with its descriptor
            // attached to it, and the framework closes that descriptor exactly
            // once, when the stream is closed. The app only takes the
            // descriptor into its own hands where it needs to seek.
            InputStream in = resolver.openInputStream(uri);
            if (in == null) {
                throw new IOException("the file could not be opened");
            }
            return in;
        }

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
                    jump(file, offset);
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
     * The stream and the descriptor stand on **one** file descriptor: a
     * {@code FileInputStream} made from a descriptor does not duplicate it, it
     * uses the very number. So exactly one of the two may close it - and it has
     * to be the descriptor, which is the object that owns it. Closing both is
     * not a harmless double close: the number is handed back to the operating
     * system by the first close, and anything that opens a file or a socket
     * between the two closes has *that* one closed instead - which shows up
     * somewhere else entirely, as "read failed: EBADF" on a network connection
     * that had nothing to do with the file.
     */
    static final class DescriptorInputStream extends InputStream {
        private final FileInputStream stream;
        private final android.os.ParcelFileDescriptor descriptor;
        private boolean closed;

        DescriptorInputStream(FileInputStream stream, android.os.ParcelFileDescriptor descriptor) {
            this.stream = stream;
            this.descriptor = descriptor;
        }

        @Override
        public int read() throws IOException {
            requireOpen();
            return stream.read();
        }

        @Override
        public int read(byte[] buffer, int offset, int length) throws IOException {
            requireOpen();
            return stream.read(buffer, offset, length);
        }

        @Override
        public long skip(long bytes) throws IOException {
            requireOpen();
            return stream.skip(bytes);
        }

        @Override
        public int available() throws IOException {
            requireOpen();
            return stream.available();
        }

        private void requireOpen() throws IOException {
            if (closed) {
                throw new IOException("the file is closed");
            }
        }

        @Override
        public void close() {
            if (closed) {
                return;
            }
            closed = true;
            // the stream is deliberately not closed - it would close the same
            // descriptor a second time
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
            final java.io.RandomAccessFile random = new java.io.RandomAccessFile(file, "rw");
            random.seek(at);
            offset = at;
            // One descriptor, and one close of it. The stream made from the
            // descriptor of a RandomAccessFile stands on the same number, so
            // closing the stream and then the file returns that number twice -
            // and whatever opened a socket in between loses the socket instead
            // of a file that is already gone. The bytes are flushed first: that
            // is the only thing the stream has to do before it is finished with.
            return new java.io.BufferedOutputStream(new java.io.FileOutputStream(random.getFD()), 64 * 1024) {
                @Override
                public void close() throws IOException {
                    flush();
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
