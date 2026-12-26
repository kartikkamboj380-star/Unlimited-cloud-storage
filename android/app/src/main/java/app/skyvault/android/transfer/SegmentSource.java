package app.skyvault.android.transfer;

import java.io.IOException;
import java.io.InputStream;

/**
 * The source of an upload.
 *
 * The engine asks for a **fresh stream** for every segment, so a file that
 * is bigger than the memory of the phone is uploaded segment by segment
 * without ever being read into the RAM.
 */
public interface SegmentSource {

    /** The name of the file. */
    String name();

    /** The mime type of the file (may be {@code null}). */
    String mime();

    /** The size of the file in bytes. */
    long length();

    /**
     * Opens the file at {@code offset} for {@code length} bytes.
     *
     * The caller closes the stream. A source that cannot be read twice
     * (a pipe, for example) has to say so with {@link #isRepeatable()}.
     */
    InputStream open(long offset, long length) throws IOException;

    /** True when the source can be opened again (a file can, a pipe cannot). */
    boolean isRepeatable();
}
