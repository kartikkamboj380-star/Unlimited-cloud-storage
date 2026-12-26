package app.skyvault.android.transfer;

import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.media.MediaScannerConnection;
import android.net.Uri;
import android.os.Build;
import android.os.Environment;
import android.provider.MediaStore;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;

/**
 * The target of a download: a file in the **Downloads** folder of the
 * device.
 *
 * On Android 10 and newer the file is written through the media store, so
 * it is visible in every file manager and in the gallery of the phone - and
 * the app needs no permission for it (the scoped storage of Android 10
 * does the work). The entry stays *pending* while the download runs: a
 * file that is only half there is never shown to the user, and a download
 * that was interrupted can be continued at the byte it stopped.
 *
 * On the older systems the file goes into the public folder of the
 * downloads - there the app asks for the permission to write, and only for
 * the systems that need it.
 */
public class MediaStoreTarget implements DownloadTarget {

    private final ContentResolver resolver;
    private final Uri uri;
    private final File file;
    private final String name;
    private final String mime;
    private long offset;

    private MediaStoreTarget(ContentResolver resolver, Uri uri, File file,
                             String name, String mime, long offset) {
        this.resolver = resolver;
        this.uri = uri;
        this.file = file;
        this.name = name;
        this.mime = mime;
        this.offset = offset;
    }

    /** True when the system knows the media store. */
    public static boolean usesMediaStore() {
        return Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q;
    }

    /** Creates a new (pending) entry in the Downloads folder. */
    public static MediaStoreTarget create(Context context, String name, String mime, long size)
            throws IOException {
        if (usesMediaStore()) {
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
            return new MediaStoreTarget(resolver, uri, null, name, mime, 0);
        }
        File folder = Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS);
        if (!folder.exists() && !folder.mkdirs()) {
            throw new IOException("the Downloads folder of the phone could not be opened");
        }
        File target = uniqueFile(folder, name);
        return new MediaStoreTarget(context.getContentResolver(), null, target, name, mime, 0);
    }

    /** Reopens an entry that a previous attempt created. */
    public static MediaStoreTarget reopen(Context context, Uri uri, String name, String mime, long offset) {
        File file = null;
        if (uri != null && "file".equals(uri.getScheme())) {
            file = new File(uri.getPath());
        }
        MediaStoreTarget target = new MediaStoreTarget(context.getContentResolver(), uri, file,
                name, mime, offset);
        // the file may hold a few bytes more than the last progress - the
        // download continues exactly there, so that no byte is written twice
        long actual = target.actualOffset();
        if (actual > offset) {
            target.offset = actual;
        }
        return target;
    }

    /** The uri of the entry - {@code null} when the file is on the disk. */
    public Uri uri() {
        return uri;
    }

    /**
     * Where the file lives - the uri of the media store or the path of the
     * file on the disk.
     */
    public String location() {
        if (uri != null) {
            return uri.toString();
        }
        return Uri.fromFile(file).toString();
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
        if (file != null) {
            offset = at;
            return new java.io.BufferedOutputStream(new FileOutputStream(file, true), 64 * 1024);
        }
        OutputStream out = resolver.openOutputStream(uri, "wa");
        if (out == null) {
            throw new IOException("the file could not be opened for writing");
        }
        offset = at;
        return new java.io.BufferedOutputStream(out, 64 * 1024);
    }

    @Override
    public InputStream streamForRead() throws IOException {
        if (file != null) {
            return new FileInputStream(file);
        }
        InputStream in = resolver.openInputStream(uri);
        if (in == null) {
            throw new IOException("the file could not be opened for reading");
        }
        return in;
    }

    @Override
    public void commit(long totalBytes) {
        offset = totalBytes;
        if (file != null) {
            // the file manager has to learn about the new file
            MediaScannerConnection.scanFile(null, new String[]{file.getAbsolutePath()},
                    new String[]{mime}, null);
            return;
        }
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
        if (file != null) {
            file.delete();
            return;
        }
        resolver.delete(uri, null, null);
    }

    /** The real number of bytes of the entry on the device. */
    public long actualOffset() {
        if (file != null) {
            return file.length();
        }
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

    /** A name that is not used yet in the folder. */
    private static File uniqueFile(File folder, String name) {
        String wanted = name == null || name.trim().isEmpty() ? "download" : name.trim();
        File target = new File(folder, wanted);
        if (!target.exists()) {
            return target;
        }
        int dot = wanted.lastIndexOf('.');
        String stem = dot > 0 ? wanted.substring(0, dot) : wanted;
        String tail = dot > 0 ? wanted.substring(dot) : "";
        for (int index = 1; index < 1000; index++) {
            target = new File(folder, stem + " (" + index + ")" + tail);
            if (!target.exists()) {
                return target;
            }
        }
        return new File(folder, stem + " (new)" + tail);
    }

    /** The name of the file in the Downloads folder. */
    public static String defaultName(String name) {
        if (name == null || name.trim().isEmpty()) {
            return "download";
        }
        return Environment.DIRECTORY_DOWNLOADS.equals(name) ? "download" : name;
    }
}
