package app.skyvault.android.util;

import java.util.Locale;

/** The formatting of sizes, speeds and dates. */
public final class Format {

    private Format() {
    }

    /** A size in bytes as a short string ("1.4 GB"). */
    public static String bytes(long value) {
        if (value < 0) {
            return "-";
        }
        if (value < 1024) {
            return value + " B";
        }
        String[] units = {"KB", "MB", "GB", "TB", "PB"};
        double size = value;
        int unit = -1;
        while (size >= 1024 && unit < units.length - 1) {
            size /= 1024;
            unit++;
        }
        return String.format(Locale.US, "%.1f %s", size, units[unit]);
    }

    /** A speed in bytes per second. */
    public static String speed(double bytesPerSecond) {
        if (bytesPerSecond <= 0) {
            return "-";
        }
        return bytes((long) bytesPerSecond) + "/s";
    }

    /** The remaining time of a transfer, or an empty string. */
    public static String eta(long transferred, long total) {
        if (total <= 0 || transferred <= 0) {
            return "";
        }
        long seconds = (long) ((total - transferred) / (transferred / (double) Math.max(1, elapsedSeconds(transferred))));
        if (seconds < 0) {
            return "";
        }
        if (seconds < 60) {
            return seconds + " s left";
        }
        if (seconds < 3600) {
            return (seconds / 60) + " min left";
        }
        return (seconds / 3600) + " h left";
    }

    private static long elapsedSeconds(long transferred) {
        // the caller only needs an order of magnitude - the service keeps the
        // real speed and updates the notification every second
        return Math.max(1, transferred / (256 * 1024));
    }

    /** The date of the API (ISO 8601) as a short string. */
    public static String date(String iso) {
        if (iso == null || iso.isEmpty()) {
            return "";
        }
        String value = iso;
        int dot = value.indexOf('.');
        if (dot > 0) {
            value = value.substring(0, dot);
        }
        int plus = value.indexOf('+');
        if (plus > 0) {
            value = value.substring(0, plus);
        }
        value = value.replace('T', ' ');
        return value.length() > 16 ? value.substring(0, 16) : value;
    }
}
