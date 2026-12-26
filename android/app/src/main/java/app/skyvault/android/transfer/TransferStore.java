package app.skyvault.android.transfer;

import android.content.Context;
import android.content.SharedPreferences;
import android.os.Handler;
import android.os.Looper;

import app.skyvault.android.util.Json;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

/**
 * The state of the transfers.
 *
 * The state is small and it is written to the disk after every step, so a
 * transfer survives the death of the app: the next time the app is opened
 * the queue is there and the unfinished transfers continue.
 */
public class TransferStore {

    /** One transfer. */
    public static class Item {
        public String id = UUID.randomUUID().toString();
        /** "upload" or "download". */
        public String kind = "upload";
        public String name = "";
        public String mime = "";
        public long total;
        public long transferred;
        /** "queued", "running", "paused", "done" or "error". */
        public String status = "queued";
        public String message = "";
        /** The session of an upload on the server. */
        public String remoteId = "";
        /** The file that is downloaded. */
        public String fileId = "";
        /** The content uri of the file that is uploaded. */
        public String sourceUri = "";
        /** The content uri of the file that is written. */
        public String targetUri = "";
        /** How many bytes of the target are already there. */
        public long targetOffset;
        /** The name of the folder the file is uploaded into. */
        public String folderId = "";

        Map<String, Object> toJson() {
            Map<String, Object> json = new LinkedHashMap<>();
            json.put("id", id);
            json.put("kind", kind);
            json.put("name", name);
            json.put("mime", mime);
            json.put("total", total);
            json.put("transferred", transferred);
            json.put("status", status);
            json.put("message", message);
            json.put("remote_id", remoteId);
            json.put("file_id", fileId);
            json.put("source_uri", sourceUri);
            json.put("target_uri", targetUri);
            json.put("target_offset", targetOffset);
            json.put("folder_id", folderId);
            return json;
        }

        static Item fromJson(Map<String, Object> json) {
            Item item = new Item();
            item.id = Json.string(json, "id", item.id);
            item.kind = Json.string(json, "kind", "upload");
            item.name = Json.string(json, "name", "");
            item.mime = Json.string(json, "mime", "");
            item.total = Json.optLong(json, "total", 0);
            item.transferred = Json.optLong(json, "transferred", 0);
            item.status = Json.string(json, "status", "queued");
            item.message = Json.string(json, "message", "");
            item.remoteId = Json.string(json, "remote_id", "");
            item.fileId = Json.string(json, "file_id", "");
            item.sourceUri = Json.string(json, "source_uri", "");
            item.targetUri = Json.string(json, "target_uri", "");
            item.targetOffset = Json.optLong(json, "target_offset", 0);
            item.folderId = Json.string(json, "folder_id", "");
            return item;
        }
    }

    /** The listener of the changes of the queue. */
    public interface Listener {
        void onTransfersChanged(List<Item> items);
    }

    private static final String PREFS = "skyvault.transfers";
    private static final String KEY_ITEMS = "items";

    /**
     * The listeners live in the app, not in one store: the service writes
     * the state, the screens read it - and both have to see the change.
     */
    private static final List<Listener> LISTENERS = new ArrayList<>();
    private static final Handler MAIN = new Handler(Looper.getMainLooper());

    private final SharedPreferences prefs;

    public TransferStore(Context context) {
        this.prefs = context.getApplicationContext().getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    public void addListener(Listener listener) {
        synchronized (TransferStore.class) {
            LISTENERS.add(listener);
        }
        listener.onTransfersChanged(items());
    }

    public void removeListener(Listener listener) {
        synchronized (TransferStore.class) {
            LISTENERS.remove(listener);
        }
    }

    /** Every transfer, the newest first. */
    public synchronized List<Item> items() {
        List<Item> items = new ArrayList<>();
        String raw = prefs.getString(KEY_ITEMS, "[]");
        try {
            for (Object entry : Json.parse(raw) instanceof List
                    ? (List<?>) Json.parse(raw) : new ArrayList<>()) {
                if (entry instanceof Map) {
                    @SuppressWarnings("unchecked")
                    Map<String, Object> json = (Map<String, Object>) entry;
                    items.add(Item.fromJson(json));
                }
            }
        } catch (RuntimeException ignored) {
            // a broken state is not worth crashing the app for
        }
        return items;
    }

    public synchronized Item find(String id) {
        for (Item item : items()) {
            if (item.id.equals(id)) {
                return item;
            }
        }
        return null;
    }

    /** Stores a transfer and tells the listeners about it. */
    public synchronized void save(Item item) {
        List<Item> items = items();
        boolean replaced = false;
        for (int i = 0; i < items.size(); i++) {
            if (items.get(i).id.equals(item.id)) {
                items.set(i, item);
                replaced = true;
                break;
            }
        }
        if (!replaced) {
            items.add(0, item);
        }
        write(items);
    }

    public synchronized void remove(String id) {
        List<Item> items = items();
        for (int i = items.size() - 1; i >= 0; i--) {
            if (items.get(i).id.equals(id)) {
                items.remove(i);
            }
        }
        write(items);
    }

    /**
     * Puts back the transfers that a death of the process left half way.
     *
     * An item is written as "running" while the service moves its bytes. If
     * the system kills the app in the middle of a file - a swipe away, a
     * phone that runs out of memory, a restart - nothing is running any
     * more, but the store still says that something is. Those items go back
     * into the queue: the bytes that already arrived stay where they are
     * (the segments of an upload that the server has, the beginning of a
     * download in the file of the device), so the next attempt continues
     * instead of starting again.
     *
     * Only an item that really was in flight is touched: a transfer that the
     * user paused on purpose stays paused.
     */
    public synchronized int recoverInterrupted() {
        int recovered = 0;
        for (Item item : items()) {
            if ("running".equals(item.status)) {
                item.status = "queued";
                item.message = "";
                save(item);
                recovered++;
            }
        }
        return recovered;
    }

    /** True when a transfer is waiting to be moved (not paused on purpose). */
    public synchronized boolean hasWorkToResume() {
        for (Item item : items()) {
            if ("queued".equals(item.status) || "running".equals(item.status)) {
                return true;
            }
        }
        return false;
    }

    /** The transfers that still have work to do. */
    public synchronized List<Item> pending() {
        List<Item> pending = new ArrayList<>();
        for (Item item : items()) {
            if ("queued".equals(item.status) || "running".equals(item.status) || "paused".equals(item.status)) {
                pending.add(item);
            }
        }
        return pending;
    }

    private void write(List<Item> items) {
        List<Object> json = new ArrayList<>();
        for (Item item : items) {
            json.add(item.toJson());
        }
        prefs.edit().putString(KEY_ITEMS, Json.write(json)).apply();
        notifyChanged();
    }

    private void notifyChanged() {
        final List<Item> snapshot = items();
        MAIN.post(new Runnable() {
            @Override
            public void run() {
                List<Listener> copy;
                synchronized (TransferStore.class) {
                    copy = new ArrayList<>(LISTENERS);
                }
                for (Listener listener : copy) {
                    listener.onTransfersChanged(snapshot);
                }
            }
        });
    }
}
