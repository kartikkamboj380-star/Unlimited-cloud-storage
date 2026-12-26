package app.skyvault.android.net;

import java.io.IOException;

/**
 * The switch of a running transfer.
 *
 * A transfer that runs in the background has to be able to stop *at once*
 * when the user pauses or cancels it - a transfer that only notices the
 * wish of the user when the next segment is done is not a pause.
 */
public class CancelToken {

    private volatile boolean cancelled;

    /** Stops the transfer as soon as it can. */
    public void cancel() {
        cancelled = true;
    }

    /** Lets the transfer run again. */
    public void reset() {
        cancelled = false;
    }

    /** True when the transfer has to stop. */
    public boolean isCancelled() {
        return cancelled;
    }

    /** Stops the transfer when it has to. */
    public void check() throws Cancelled {
        if (cancelled) {
            throw new Cancelled();
        }
    }

    /** Thrown when a transfer was stopped. */
    public static class Cancelled extends IOException {
        public Cancelled() {
            super("the transfer was cancelled");
        }
    }
}
