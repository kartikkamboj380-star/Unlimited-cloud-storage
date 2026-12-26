package app.skyvault.android.transfer;

import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.net.Uri;
import android.os.Environment;
import android.provider.MediaStore;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;

/**
 * The target of a download: a file in the **Downloads** folder of the
 * device.
 *
 * The file is written through the media store, so it is visible in every
 * file manager and in the gallery of the phone - and the app needs no
 * permission for it (the scoped storage of Android 10 and newer does the
 * work).
 *
 * The entry stays *pending* while the download runs: a file that is only
 * half there is never shown to the user, and a download that was
 * interrupted can be continued at the byte it stopped.
 */
public class MediaStoreTarget implements DownloadTarget {

    private final ContentResolver resolver;
    private final Uri uri;
    private final String name;
    private final String mime;
    private long offset;

    private MediaStoreTarget(ContentResolver resolver, Uri uri, String name, String mime, long offset) {
        this.resolver = resolver;
        this.uri = uri;
        this.name = name;
        this.mime = mime;
        this.offset = offset;
    }

    /** Creates a new (pending) entry in the Downloads folder. */
    public static MediaStoreTarget create(Context context, String name, String mime, long size) throws IOException {
        ContentResolver resolver = context.getContentResolver();
        ContentValues values = new ContentValues();
        values.put(MediaStore.Downloads.DISPLAY_NAME, name);
        values.put(MediaStore.Downloads.MIME_TYPE, mime == null || mime.isEmpty()
                ? "application/octet-stream" : mime);
        values.put(MediaStore.Downloads.SIZE, size);
        values.put(MediaStore.Downloads.IS_PENDING, 1);
        Uri uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values);
        if (uri == null) {
            throw new IOException("the Downloads folder could not be opened");
        }
        return new MediaStoreTarget(resolver, uri, name, mime, 0);
    }

    /** Reopens an entry that a previous attempt created. */
    public static MediaStoreTarget reopen(Context context, Uri uri, String name, String mime, long offset) {
        MediaStoreTarget target = new MediaStoreTarget(context.getContentResolver(), uri, name, mime, offset);
        // the file may hold a few bytes more than the last progress - the
        // download continues exactly there, so that no byte is written twice
        long actual = target.actualOffset();
        if (actual > offset) {
            target.offset = actual;
        }
        return target;
    }

    /** The real number of bytes of the entry on the device. */
    public long actualOffset() {
        try (android.os.ParcelFileDescriptor descriptor = resolver.openFileDescriptor(uri, "r")) {
            if (descriptor != null) {
                long size = descriptor.getStatSize();
                if (size > 0) {
                    return size;
                }
            }
        } catch (IOException ignored) {
            // the size is unknown - the stored offset is used
        } catch (RuntimeException ignored) {
            // the provider does not answer - the stored offset is used
        }
        return offset;
    }

    public Uri uri() {
        return uri;
    }

    @Override
    public String name() {
        return name;
    }

    @Override
    public long offset() {
        return offset;
    }

    @Override
    public OutputStream streamForAppend(long at) throws IOException {
        OutputStream out = resolver.openOutputStream(uri, "wa");
        if (out == null) {
            throw new IOException("the file could not be opened for writing");
        }
        offset = at;
        return new java.io.BufferedOutputStream(out, 64 * 1024);
    }

    @Override
    public InputStream streamForRead() throws IOException {
        InputStream in = resolver.openInputStream(uri);
        if (in == null) {
            throw new IOException("the file could not be opened for reading");
        }
        return in;
    }

    @Override
    public void commit(long totalBytes) {
        offset = totalBytes;
        ContentValues values = new ContentValues();
        values.put(MediaStore.Downloads.IS_PENDING, 0);
        values.put(MediaStore.Downloads.SIZE, totalBytes);
        resolver.update(uri, values, null, null);
    }

    @Override
    public void pause() {
        // the entry stays pending - the next attempt continues here
    }

    @Override
    public void abort() {
        resolver.delete(uri, null, null);
    }

    /** The name of the file in the Downloads folder. */
    public static String defaultName(String name) {
        if (name == null || name.trim().isEmpty()) {
            return "download";
        }
        return Environment.DIRECTORY_DOWNLOADS.equals(name) ? "download" : name;
    }
}
