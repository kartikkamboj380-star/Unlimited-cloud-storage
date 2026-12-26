package app.skyvault.android.ui;

import android.app.Activity;
import android.content.ContentResolver;
import android.content.Context;
import android.database.Cursor;
import android.net.Uri;
import android.provider.OpenableColumns;

import app.skyvault.android.R;

/**
 * The papers of a file of the device.
 *
 * The app asks the system for the name, the size and the type of a file
 * that the user picked - it never asks for a permission on the storage and
 * it never walks the file system itself.
 */
public final class Documents {

    private Documents() {
    }

    /** The name of a file of the device. */
    public static String name(ContentResolver resolver, Uri uri, String fallback) {
        String name = query(resolver, uri, OpenableColumns.DISPLAY_NAME);
        return name == null || name.isEmpty() ? fallback : name;
    }

    /** The size of a file of the device (-1 when the system does not know it). */
    public static long size(ContentResolver resolver, Uri uri) {
        String value = query(resolver, uri, OpenableColumns.SIZE);
        if (value == null) {
            return -1;
        }
        try {
            return Long.parseLong(value);
        } catch (NumberFormatException exc) {
            return -1;
        }
    }

    /** The type of a file of the device. */
    public static String mime(ContentResolver resolver, Uri uri, String fallback) {
        String type = resolver.getType(uri);
        return type == null || type.isEmpty() ? fallback : type;
    }

    private static String query(ContentResolver resolver, Uri uri, String column) {
        Cursor cursor = null;
        try {
            cursor = resolver.query(uri, new String[]{column}, null, null, null);
            if (cursor != null && cursor.moveToFirst()) {
                int index = cursor.getColumnIndex(column);
                if (index >= 0 && !cursor.isNull(index)) {
                    return cursor.getString(index);
                }
            }
        } catch (RuntimeException ignored) {
            // the provider does not answer - the fallback is used
        } finally {
            if (cursor != null) {
                cursor.close();
            }
        }
        return null;
    }

    /** Copies a text into the clipboard of the phone. */
    public static void copy(Context context, String label, String text) {
        android.content.ClipboardManager clipboard =
                (android.content.ClipboardManager) context.getSystemService(Context.CLIPBOARD_SERVICE);
        if (clipboard == null) {
            return;
        }
        clipboard.setPrimaryClip(android.content.ClipData.newPlainText(label, text));
    }

    /** The icon of a file, by its type. */
    public static int icon(String kind) {
        if (kind == null) {
            return R.drawable.ic_file;
        }
        switch (kind) {
            case "image":
                return R.drawable.ic_image;
            case "video":
                return R.drawable.ic_video;
            case "audio":
                return R.drawable.ic_audio;
            case "pdf":
                return R.drawable.ic_pdf;
            case "text":
                return R.drawable.ic_text;
            case "folder":
                return R.drawable.ic_folder;
            default:
                return R.drawable.ic_file;
        }
    }

    /** True when the activity is not on the screen any more. */
    public static boolean gone(Activity activity) {
        return activity == null || activity.isFinishing();
    }
}
