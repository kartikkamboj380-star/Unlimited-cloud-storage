package app.skyvault.android.transfer;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;

/**
 * The target of a download.
 *
 * The target knows how many bytes are already on the device, so that an
 * interrupted download continues where it stopped instead of starting over.
 */
public interface DownloadTarget {

    /** The name of the file on the device. */
    String name();

    /** How many bytes are already there. */
    long offset() throws IOException;

    /** Opens the stream that appends at {@code offset}. */
    OutputStream streamForAppend(long offset) throws IOException;

    /**
     * Opens the bytes that are already there.
     *
     * The engine reads them back when a download is continued, so that the
     * checksum of the **whole** file can be checked even when the file was
     * downloaded in two pieces.
     */
    InputStream streamForRead() throws IOException;

    /** The file is complete - write the metadata (size, mime, name). */
    void commit(long totalBytes) throws IOException;

    /** The download failed - keep what is there for the next attempt. */
    void pause();

    /** The download was cancelled - throw the partial file away. */
    void abort();
}
