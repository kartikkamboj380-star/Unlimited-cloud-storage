package app.skyvault.android.transfer;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.net.ConnectivityManager;
import android.net.NetworkCapabilities;
import android.os.Build;
import android.os.IBinder;
import android.util.Log;

import app.skyvault.android.App;
import app.skyvault.android.R;
import app.skyvault.android.model.DirectPlan;
import app.skyvault.android.net.CancelToken;
import app.skyvault.android.net.SkyVaultApi;
import app.skyvault.android.ui.DriveActivity;
import app.skyvault.android.util.Format;

import java.io.IOException;
import java.util.List;

/**
 * The service that moves the bytes.
 *
 * It is a **foreground** service: while a transfer runs the user sees a
 * notification with the progress, and the system does not kill the app in
 * the middle of a file.
 *
 * Only **one** transfer runs at a time. That is deliberate: it keeps the
 * memory of the app flat, it does not fight the radio of the phone for the
 * bandwidth and it is exactly what the server expects (the segments of an
 * upload have to arrive in order).
 */
public class TransferService extends Service {

    private static final String TAG = "SkyVault";
    private static final String CHANNEL = "transfers";
    private static final int NOTIFICATION_ID = 1;

    public static final String ACTION_ENQUEUE_UPLOAD = "app.skyvault.android.ENQUEUE_UPLOAD";
    public static final String ACTION_ENQUEUE_DOWNLOAD = "app.skyvault.android.ENQUEUE_DOWNLOAD";
    public static final String ACTION_PAUSE = "app.skyvault.android.PAUSE";
    public static final String ACTION_RESUME = "app.skyvault.android.RESUME";
    public static final String ACTION_CANCEL = "app.skyvault.android.CANCEL";
    public static final String ACTION_RECOVER = "app.skyvault.android.RECOVER";

    public static final String EXTRA_ID = "id";
    public static final String EXTRA_URI = "uri";
    public static final String EXTRA_NAME = "name";
    public static final String EXTRA_MIME = "mime";
    public static final String EXTRA_SIZE = "size";
    public static final String EXTRA_FILE_ID = "file_id";
    public static final String EXTRA_FOLDER_ID = "folder_id";

    private TransferStore store;
    private Thread worker;
    /** True when a transfer was waiting in the store when this service was born. */
    private boolean leftBehind;
    /** The switch of the transfer that runs right now. */
    private volatile CancelToken token;
    /** The time of the last progress, for the speed in the notification. */
    private long lastTick;
    private long lastBytes;

    @Override
    public void onCreate() {
        super.onCreate();
        store = new TransferStore(this);
        createChannel();
        // Nothing is in flight in a service that has just been created, so a
        // transfer that the store still calls "running" was cut short - by a
        // swipe away, by a phone that needed the memory, by a restart of the
        // device. It goes back into the queue and continues at the byte it
        // stopped at.
        //
        // This is done **here** and not in onStartCommand: while the service
        // lives, an item that is called "running" really is running, and
        // putting it back into the queue would move the same file to the
        // server twice.
        leftBehind = store.recoverInterrupted() > 0;
        if (leftBehind) {
            Log.i(TAG, "the transfers that were interrupted are continued");
        }
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        String action = intent == null ? null : intent.getAction();
        if (action == null) {
            // the system brought the service back on its own: there is no
            // order to carry out, only the queue that was left behind - the
            // transfers that the death of the process interrupted have
            // already been put back into it by onCreate
            if (leftBehind) {
                startForegroundSafely();
                ensureWorker();
                leftBehind = false;
            }
            return START_STICKY;
        }
        // the service is always in the foreground - the system may not kill
        // the app in the middle of a file
        startForeground(NOTIFICATION_ID, notification("SkyVault", "preparing", -1, -1));
        switch (action) {
            case ACTION_ENQUEUE_UPLOAD:
                enqueueUpload(intent);
                ensureWorker();
                break;
            case ACTION_ENQUEUE_DOWNLOAD:
                enqueueDownload(intent);
                ensureWorker();
                break;
            case ACTION_PAUSE:
                pause(intent.getStringExtra(EXTRA_ID));
                break;
            case ACTION_RESUME:
                resume(intent.getStringExtra(EXTRA_ID));
                break;
            case ACTION_CANCEL:
                cancel(intent.getStringExtra(EXTRA_ID));
                break;
            case ACTION_RECOVER:
                ensureWorker();
                break;
            default:
                break;
        }
        return START_STICKY;
    }

    /** Brings the notification up, without ever crashing the app. */
    private void startForegroundSafely() {
        try {
            startForeground(NOTIFICATION_ID, notification("SkyVault", "preparing", -1, -1));
        } catch (RuntimeException exc) {
            Log.w(TAG, "the notification of the transfers could not be shown", exc);
        }
    }

    // -------------------------------------------------------------- the queue

    private void enqueueUpload(Intent intent) {
        TransferStore.Item item = new TransferStore.Item();
        item.kind = "upload";
        item.sourceUri = intent.getStringExtra(EXTRA_URI);
        item.name = intent.getStringExtra(EXTRA_NAME);
        item.mime = intent.getStringExtra(EXTRA_MIME);
        item.total = intent.getLongExtra(EXTRA_SIZE, 0);
        item.folderId = intent.getStringExtra(EXTRA_FOLDER_ID);
        item.status = "queued";
        store.save(item);
    }

    private void enqueueDownload(Intent intent) {
        TransferStore.Item item = new TransferStore.Item();
        item.kind = "download";
        item.fileId = intent.getStringExtra(EXTRA_FILE_ID);
        item.name = intent.getStringExtra(EXTRA_NAME);
        item.mime = intent.getStringExtra(EXTRA_MIME);
        item.total = intent.getLongExtra(EXTRA_SIZE, 0);
        item.status = "queued";
        store.save(item);
    }

    /** Pauses a transfer - the running one stops at the next block. */
    private void pause(String id) {
        TransferStore.Item item = store.find(id);
        if (item == null) {
            return;
        }
        item.status = "paused";
        item.message = "paused";
        store.save(item);
        CancelToken running = token;
        if (running != null) {
            running.cancel();
        }
    }

    /** Continues a transfer. */
    private void resume(String id) {
        TransferStore.Item item = store.find(id);
        if (item == null) {
            return;
        }
        item.status = "queued";
        item.message = "";
        store.save(item);
        ensureWorker();
    }

    /** Cancels a transfer - the partial file is thrown away. */
    private void cancel(String id) {
        TransferStore.Item item = store.find(id);
        if (item == null) {
            return;
        }
        CancelToken running = token;
        if (running != null) {
            running.cancel();
        }
        try {
            if (!item.remoteId.isEmpty()) {
                ((App) getApplication()).api().abortUpload(item.remoteId);
            }
        } catch (IOException ignored) {
            // the session is gone anyway
        }
        if (!item.targetUri.isEmpty()) {
            try {
                android.net.Uri target = android.net.Uri.parse(item.targetUri);
                if ("file".equals(target.getScheme())) {
                    java.io.File file = new java.io.File(target.getPath());
                    if (file.exists() && !file.delete()) {
                        file.deleteOnExit();
                    }
                } else {
                    getContentResolver().delete(target, null, null);
                }
            } catch (RuntimeException ignored) {
                // the file is already gone
            }
        }
        item.status = "error";
        item.message = "cancelled";
        store.save(item);
    }

    private synchronized void ensureWorker() {
        if (worker != null && worker.isAlive()) {
            return;
        }
        worker = new Thread(this::loop, "skyvault-transfers");
        worker.start();
    }

    /** The loop of the service - one transfer after the other. */
    private void loop() {
        while (true) {
            TransferStore.Item next = null;
            for (TransferStore.Item item : store.pending()) {
                if ("queued".equals(item.status)) {
                    next = item;
                    break;
                }
            }
            if (next == null) {
                break;
            }
            if (!networkIsAllowed()) {
                updateNotification("SkyVault", "waiting for an unmetered network", -1, -1);
                sleep(15_000);
                continue;
            }
            CancelToken current = new CancelToken();
            token = current;
            lastTick = System.currentTimeMillis();
            lastBytes = 0;
            try {
                if ("upload".equals(next.kind)) {
                    runUpload(next, current);
                } else {
                    runDownload(next, current);
                }
            } catch (CancelToken.Cancelled exc) {
                next.status = "paused";
                next.message = "paused";
                store.save(next);
            } catch (Engines.Cancelled exc) {
                next.status = "paused";
                next.message = "paused";
                store.save(next);
            } catch (IOException exc) {
                Log.w(TAG, "the transfer failed: " + exc.getMessage(), exc);
                next.status = "error";
                next.message = exc.getClass() == java.io.IOException.class || exc.getMessage() == null
                        ? (exc.getMessage() == null ? "the transfer failed" : exc.getMessage())
                        : exc.getClass().getSimpleName() + ": " + exc.getMessage();
                store.save(next);
            } catch (RuntimeException exc) {
                Log.w(TAG, "the transfer failed", exc);
                next.status = "error";
                next.message = exc.getMessage() == null && exc.getClass() != null
                        ? "the transfer failed: " + exc.getClass().getSimpleName()
                        : exc.getClass().getSimpleName() + ": " + exc.getMessage();
                store.save(next);
            } finally {
                token = null;
            }
        }
        stopForeground(true);
        stopSelf();
    }

    private void runUpload(TransferStore.Item item, CancelToken current) throws IOException {
        App app = (App) getApplication();
        SkyVaultApi api = app.api();
        AndroidSegmentSource source = new AndroidSegmentSource(getContentResolver(),
                android.net.Uri.parse(item.sourceUri));
        item.total = source.length();
        item.status = "running";
        store.save(item);

        Engines.Listener listener = new Engines.Listener() {
            @Override
            public void onProgress(long transferred, long total) {
                item.transferred = transferred;
                item.total = total;
                store.save(item);
                showProgress(item.name, transferred, total);
            }

            @Override
            public void onNote(String note) {
                item.message = note;
                store.save(item);
            }

            @Override
            public void onSession(String uploadId) {
                // the session is the state of the upload - it has to survive
                // an interruption, so that the next attempt continues
                item.remoteId = uploadId;
                store.save(item);
            }
        };

        Engines.UploadResult result = Engines.upload(api, source, item.folderId, item.remoteId,
                listener, current);
        item.remoteId = result.uploadId;
        item.fileId = result.fileId;
        item.status = "done";
        item.message = "uploaded";
        item.transferred = result.size;
        store.save(item);
        updateNotification(item.name, "uploaded", result.size, result.size);
    }

    private void runDownload(TransferStore.Item item, CancelToken current) throws IOException {
        App app = (App) getApplication();
        SkyVaultApi api = app.api();
        item.status = "running";
        store.save(item);

        MediaStoreTarget target;
        if (item.targetUri.isEmpty()) {
            target = MediaStoreTarget.create(this, item.name, item.mime, item.total);
            item.targetUri = target.location();
            item.targetOffset = 0;
            store.save(item);
        } else {
            target = MediaStoreTarget.reopen(this, android.net.Uri.parse(item.targetUri),
                    item.name, item.mime, item.targetOffset);
            item.targetOffset = target.offset();
            store.save(item);
        }

        // the catalogue of the direct mode - when the file lives in the
        // private channel of the account, every document is checked against
        // its announced size
        DirectPlan plan = null;
        try {
            plan = api.directPlan(item.fileId);
        } catch (IOException ignored) {
            // the file is not in the private channel - the relay is used
        }

        Engines.Listener listener = new Engines.Listener() {
            @Override
            public void onProgress(long transferred, long total) {
                item.transferred = transferred;
                item.total = total;
                item.targetOffset = transferred;
                store.save(item);
                showProgress(item.name, transferred, total);
            }
        };

        Engines.DownloadResult result = Engines.download(api, item.fileId, target, plan, listener, current);
        item.status = "done";
        item.message = result.verified ? "downloaded (verified)" : "downloaded";
        item.transferred = result.bytes;
        item.targetOffset = result.bytes;
        store.save(item);
        updateNotification(item.name, item.message, result.bytes, result.bytes);
    }

    // -------------------------------------------------------------- the network

    /** True when a transfer may run right now. */
    private boolean networkIsAllowed() {
        App app = (App) getApplication();
        if (!app.store().wifiOnly()) {
            return true;
        }
        ConnectivityManager manager = (ConnectivityManager) getSystemService(Context.CONNECTIVITY_SERVICE);
        if (manager == null) {
            return true;
        }
        NetworkCapabilities capabilities = manager.getNetworkCapabilities(manager.getActiveNetwork());
        return capabilities != null && capabilities.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_METERED);
    }

    // --------------------------------------------------------- the notification

    private void createChannel() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) {
            return;
        }
        NotificationManager manager = getSystemService(NotificationManager.class);
        if (manager == null || manager.getNotificationChannel(CHANNEL) != null) {
            return;
        }
        NotificationChannel channel = new NotificationChannel(CHANNEL, "Transfers", NotificationManager.IMPORTANCE_LOW);
        channel.setDescription("The uploads and downloads of SkyVault");
        channel.setShowBadge(false);
        manager.createNotificationChannel(channel);
    }

    /** The notification with the progress of the running transfer. */
    private void showProgress(String title, long transferred, long total) {
        long now = System.currentTimeMillis();
        double speed = 0;
        long seconds = (now - lastTick) / 1000;
        if (seconds > 0 && transferred > lastBytes) {
            speed = (transferred - lastBytes) / (double) seconds;
            lastBytes = transferred;
            lastTick = now;
        }
        StringBuilder text = new StringBuilder();
        text.append(Format.bytes(transferred));
        if (total > 0) {
            text.append(" / ").append(Format.bytes(total));
        }
        if (speed > 0) {
            text.append(" · ").append(Format.speed(speed));
        }
        updateNotification(title, text.toString(), transferred, total);
    }

    private void updateNotification(String title, String text, long transferred, long total) {
        NotificationManager manager = getSystemService(NotificationManager.class);
        if (manager == null) {
            return;
        }
        manager.notify(NOTIFICATION_ID, notification(title, text, transferred, total));
    }

    private Notification notification(String title, String text, long transferred, long total) {
        Notification.Builder builder = Build.VERSION.SDK_INT >= Build.VERSION_CODES.O
                ? new Notification.Builder(this, CHANNEL)
                : new Notification.Builder(this);
        builder.setSmallIcon(R.drawable.ic_stat_skyvault)
                .setContentTitle(title)
                .setContentText(text)
                .setOngoing(true)
                .setOnlyAlertOnce(true);
        if (transferred >= 0 && total > 0) {
            builder.setProgress(100, (int) Math.min(100, transferred * 100 / total), false);
        } else {
            builder.setProgress(0, 0, true);
        }
        Intent open = new Intent(this, DriveActivity.class);
        open.setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        int flags = PendingIntent.FLAG_UPDATE_CURRENT;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
            flags |= PendingIntent.FLAG_IMMUTABLE;
        }
        builder.setContentIntent(PendingIntent.getActivity(this, 0, open, flags));
        return builder.build();
    }

    private static void sleep(long millis) {
        try {
            Thread.sleep(millis);
        } catch (InterruptedException exc) {
            Thread.currentThread().interrupt();
        }
    }

    // ------------------------------------------------------------ the helpers

    /** Starts the service the right way for the system of the phone. */
    private static void start(Context context, Intent intent) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            context.startForegroundService(intent);
        } else {
            context.startService(intent);
        }
    }

    /**
     * Continues the transfers that an interruption left behind.
     *
     * The screen calls this when it opens, and only when the store really has
     * something to do: a phone may not start a service that moves the bytes
     * from nowhere, and an app that is in the foreground may. When there is
     * nothing waiting the service stops itself again at once.
     */
    public static void resumeInterrupted(Context context) {
        TransferStore store = new TransferStore(context);
        if (!store.hasWorkToResume()) {
            return;
        }
        Intent intent = new Intent(context, TransferService.class);
        intent.setAction(ACTION_RECOVER);
        start(context, intent);
    }

    /** Enqueues an upload of a file of the device. */
    public static void enqueueUpload(Context context, String uri, String name, String mime, long size, String folderId) {
        Intent intent = new Intent(context, TransferService.class);
        intent.setAction(ACTION_ENQUEUE_UPLOAD);
        intent.putExtra(EXTRA_URI, uri);
        intent.putExtra(EXTRA_NAME, name);
        intent.putExtra(EXTRA_MIME, mime);
        intent.putExtra(EXTRA_SIZE, size);
        intent.putExtra(EXTRA_FOLDER_ID, folderId);
        start(context, intent);
    }

    /** Enqueues a download of a file of the drive. */
    public static void enqueueDownload(Context context, String fileId, String name, String mime, long size) {
        Intent intent = new Intent(context, TransferService.class);
        intent.setAction(ACTION_ENQUEUE_DOWNLOAD);
        intent.putExtra(EXTRA_FILE_ID, fileId);
        intent.putExtra(EXTRA_NAME, name);
        intent.putExtra(EXTRA_MIME, mime);
        intent.putExtra(EXTRA_SIZE, size);
        start(context, intent);
    }

    /** Pauses a transfer. */
    public static void pauseTransfer(Context context, String id) {
        Intent intent = new Intent(context, TransferService.class);
        intent.setAction(ACTION_PAUSE);
        intent.putExtra(EXTRA_ID, id);
        start(context, intent);
    }

    /** Continues a transfer. */
    public static void resumeTransfer(Context context, String id) {
        Intent intent = new Intent(context, TransferService.class);
        intent.setAction(ACTION_RESUME);
        intent.putExtra(EXTRA_ID, id);
        start(context, intent);
    }

    /** Cancels a transfer. */
    public static void cancelTransfer(Context context, String id) {
        Intent intent = new Intent(context, TransferService.class);
        intent.setAction(ACTION_CANCEL);
        intent.putExtra(EXTRA_ID, id);
        start(context, intent);
    }
}
