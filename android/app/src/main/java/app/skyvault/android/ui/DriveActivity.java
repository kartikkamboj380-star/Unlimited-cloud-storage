package app.skyvault.android.ui;

import android.app.Activity;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.view.View;
import android.widget.EditText;
import android.widget.ImageButton;
import android.widget.ImageView;
import android.widget.ListView;
import android.widget.ProgressBar;
import android.widget.TextView;

import app.skyvault.android.App;
import app.skyvault.android.R;
import app.skyvault.android.model.FileItem;
import app.skyvault.android.model.FolderItem;
import app.skyvault.android.model.ShareItem;
import app.skyvault.android.net.SkyVaultApi;
import app.skyvault.android.transfer.TransferService;
import app.skyvault.android.transfer.TransferStore;
import app.skyvault.android.util.Format;

import java.util.ArrayList;
import java.util.List;

/**
 * The drive of the account.
 *
 * The screen shows the folders and the files of one folder, lets the user
 * upload a file of the device, download a file into the phone and share a
 * file with a public link.
 */
public class DriveActivity extends Activity implements DriveAdapter.OnAction, TransferStore.Listener {

    private static final int REQUEST_PICK = 41;
    private static final int REQUEST_NOTIFICATION = 42;

    private ListView list;
    private DriveAdapter adapter;
    private TextView title;
    private TextView subtitle;
    private TextView emptyText;
    private View empty;
    private View banner;
    private ProgressBar transferProgress;
    private TextView transferText;
    private ImageButton back;
    private ImageView fab;

    /** The way from the root to the folder that is on the screen. */
    private final List<Entry> history = new ArrayList<>();
    private String search = "";
    private boolean loading;
    /** How many transfers are done - the drive is read again when it grows. */
    private int finishedTransfers;
    private TransferStore store;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_drive);

        App app = (App) getApplication();
        if (!app.signedIn()) {
            startActivity(new Intent(this, LoginActivity.class));
            finish();
            return;
        }

        list = findViewById(R.id.list);
        title = findViewById(R.id.title);
        subtitle = findViewById(R.id.subtitle);
        empty = findViewById(R.id.empty);
        emptyText = findViewById(R.id.emptyText);
        banner = findViewById(R.id.transferBanner);
        transferProgress = findViewById(R.id.transferProgress);
        transferText = findViewById(R.id.transferText);
        back = findViewById(R.id.back);
        fab = findViewById(R.id.fab);

        adapter = new DriveAdapter(this, this);
        list.setAdapter(adapter);
        list.setEmptyView(empty);

        back.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View view) {
                goUp();
            }
        });
        findViewById(R.id.refresh).setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View view) {
                load();
            }
        });
        findViewById(R.id.search).setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View view) {
                askForSearch();
            }
        });
        findViewById(R.id.overflow).setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View view) {
                showMenu();
            }
        });
        fab.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View view) {
                pickFiles();
            }
        });

        findViewById(R.id.navFiles).setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View view) {
                // the drive is already on the screen
            }
        });
        findViewById(R.id.navShares).setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View view) {
                startActivity(new Intent(DriveActivity.this, SharesActivity.class));
            }
        });
        findViewById(R.id.navSettings).setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View view) {
                startActivity(new Intent(DriveActivity.this, SettingsActivity.class));
            }
        });

        banner.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View view) {
                startActivity(new Intent(DriveActivity.this, TransfersActivity.class));
            }
        });

        store = new TransferStore(this);
        store.addListener(this);
    }

    @Override
    protected void onResume() {
        super.onResume();
        load();
        askForNotificationPermission();
        // a transfer that the death of the app interrupted is continued as
        // soon as the user comes back - the screen is in the foreground, which
        // is the moment the system allows a service for the network to start
        if (store != null) {
            TransferService.resumeInterrupted(this);
        }
    }

    @Override
    protected void onDestroy() {
        if (store != null) {
            store.removeListener(this);
        }
        super.onDestroy();
    }

    // ------------------------------------------------------------------ load

    /** Reads the folder that is on the screen. */
    private void load() {
        if (loading) {
            return;
        }
        loading = true;
        final App app = (App) getApplication();
        final SkyVaultApi api = app.api();
        final String folderId = currentFolderId();
        final String query = search;

        Ui.run(new Ui.Task() {
            @Override
            public Object run() throws Exception {
                List<Entry> rows = new ArrayList<>();
                for (FolderItem folder : api.folders(folderId)) {
                    String parent = folder.parentId == null ? "" : folder.parentId;
                    if (parent.equals(folderId)) {
                        rows.add(Entry.folder(folder));
                    }
                }
                for (FileItem file : api.files(folderId, query, 200)) {
                    rows.add(Entry.file(file));
                }
                return rows;
            }
        }, new Ui.Done() {
            @Override
            @SuppressWarnings("unchecked")
            public void done(Exception failure, Object value) {
                loading = false;
                if (failure != null) {
                    Ui.error(DriveActivity.this, failure);
                    return;
                }
                adapter.replace(value instanceof List ? (List<Entry>) value : new ArrayList<Entry>());
                updateHeader();
            }
        });
    }

    private String currentFolderId() {
        if (history.isEmpty()) {
            return "";
        }
        return history.get(history.size() - 1).id;
    }

    private void updateHeader() {
        Entry folder = history.isEmpty() ? null : history.get(history.size() - 1);
        title.setText(folder == null ? getString(R.string.app_name) : folder.name);
        StringBuilder line = new StringBuilder();
        if (!search.isEmpty()) {
            line.append("“").append(search).append("”");
        } else {
            line.append(folder == null ? "Your files" : "Folder");
        }
        line.append(" · ").append(adapter.getCount()).append(" items");
        subtitle.setText(line.toString());
        back.setVisibility(history.isEmpty() ? View.GONE : View.VISIBLE);
        emptyText.setText(R.string.empty_folder);
    }

    // ------------------------------------------------------------ navigation

    private void open(Entry entry) {
        if (entry.isFolder()) {
            history.add(entry);
            search = "";
            load();
            return;
        }
        showFileActions(entry);
    }

    private void goUp() {
        if (history.isEmpty()) {
            finish();
            return;
        }
        history.remove(history.size() - 1);
        search = "";
        load();
    }

    @Override
    public void onBackPressed() {
        if (!history.isEmpty()) {
            goUp();
            return;
        }
        super.onBackPressed();
    }

    // ----------------------------------------------------------------- menu

    private void showMenu() {
        String[] items = {"New folder", "Refresh", "Search", "Transfers", "Settings", "Sign out"};
        Ui.choose(this, "SkyVault", items, null, new Ui.OnChoice() {
            @Override
            public void pick(int which) {
                switch (which) {
                    case 0:
                        newFolder();
                        break;
                    case 1:
                        load();
                        break;
                    case 2:
                        askForSearch();
                        break;
                    case 3:
                        startActivity(new Intent(DriveActivity.this, TransfersActivity.class));
                        break;
                    case 4:
                        startActivity(new Intent(DriveActivity.this, SettingsActivity.class));
                        break;
                    default:
                        signOut();
                        break;
                }
            }
        });
    }

    private void newFolder() {
        Ui.prompt(this, getString(R.string.create), "The name of the folder", "",
                new Ui.OnText() {
                    @Override
                    public void text(String value) {
                        final String name = value.trim();
                        if (name.isEmpty()) {
                            return;
                        }
                        final App app = (App) getApplication();
                        Ui.work(new Ui.Work() {
                            @Override
                            public void run() throws Exception {
                                app.api().createFolder(name, currentFolderId());
                            }
                        }, reload());
                    }
                });
    }

    private void signOut() {
        Ui.confirm(this, getString(R.string.sign_out),
                "The account will be removed from this phone.",
                getString(R.string.sign_out), new Runnable() {
                    @Override
                    public void run() {
                        App app = (App) getApplication();
                        app.store().clearToken();
                        app.client().setToken(null);
                        Intent intent = new Intent(DriveActivity.this, LoginActivity.class);
                        intent.setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TASK);
                        startActivity(intent);
                        finish();
                    }
                });
    }

    private void askForSearch() {
        Ui.prompt(this, getString(R.string.search_hint), "What are you looking for?", search,
                new Ui.OnText() {
                    @Override
                    public void text(String value) {
                        search = value.trim();
                        load();
                    }
                });
    }

    // ---------------------------------------------------------------- upload

    private void pickFiles() {
        Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        intent.addCategory(Intent.CATEGORY_OPENABLE);
        intent.setType("*/*");
        intent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
        // the right to read the file is asked for as one that **lasts**: an
        // upload of a big file takes minutes, and the phone may kill the app
        // in the middle of it. Without a persistable right the file cannot be
        // read any more after the restart and the transfer can never be
        // finished.
        intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        intent.addFlags(Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION);
        try {
            startActivityForResult(intent, REQUEST_PICK);
        } catch (RuntimeException exc) {
            Ui.error(this, exc);
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode != REQUEST_PICK || resultCode != RESULT_OK || data == null) {
            return;
        }
        List<Uri> uris = new ArrayList<>();
        if (data.getClipData() != null) {
            android.content.ClipData clip = data.getClipData();
            for (int i = 0; i < clip.getItemCount(); i++) {
                uris.add(clip.getItemAt(i).getUri());
            }
        } else if (data.getData() != null) {
            uris.add(data.getData());
        }
        if (uris.isEmpty()) {
            return;
        }
        int queued = 0;
        for (Uri uri : uris) {
            keepReading(uri);
            String name = Documents.name(getContentResolver(), uri, "file");
            String mime = Documents.mime(getContentResolver(), uri, "application/octet-stream");
            long size = Documents.size(getContentResolver(), uri);
            if (size < 0) {
                size = 0;
            }
            TransferService.enqueueUpload(this, uri.toString(), name, mime, size, currentFolderId());
            queued++;
        }
        Ui.toast(this, queued == 1
                ? getString(R.string.upload_queued)
                : queued + " " + getString(R.string.upload_queued).toLowerCase());
    }

    /**
     * Keeps the right to read a file of the device after this screen is gone.
     *
     * The picker hands the right over for the moment only. A transfer that is
     * interrupted - by the system, by the user, by a phone that is switched
     * off - is continued later, and by then a right that is not persistable
     * has long expired: reading the file answers with a security exception and
     * the file never arrives. Asking the system to keep the right is what makes
     * a resumed upload possible at all.
     */
    private void keepReading(Uri uri) {
        try {
            getContentResolver().takePersistableUriPermission(uri,
                    Intent.FLAG_GRANT_READ_URI_PERMISSION);
        } catch (RuntimeException ignored) {
            // the provider of the file does not hand out a right that lasts -
            // the upload still works while the app stays open
        }
    }

    private void askForNotificationPermission() {
        if (android.os.Build.VERSION.SDK_INT < 33) {
            return;
        }
        String permission = "android.permission.POST_NOTIFICATIONS";
        if (checkSelfPermission(permission) != android.content.pm.PackageManager.PERMISSION_GRANTED) {
            try {
                requestPermissions(new String[]{permission}, REQUEST_NOTIFICATION);
            } catch (RuntimeException ignored) {
                // the permission is not needed on this device
            }
        }
    }

    // ------------------------------------------------------------ the actions

    @Override
    public void onOpen(Entry entry) {
        open(entry);
    }

    @Override
    public void onMore(Entry entry, View anchor) {
        if (entry.isFolder()) {
            String[] items = {"Open", "Rename", "Delete the folder"};
            Ui.choose(this, entry.name, items, null, new Ui.OnChoice() {
                @Override
                public void pick(int which) {
                    switch (which) {
                        case 0:
                            open(entry);
                            break;
                        case 1:
                            renameFolder(entry);
                            break;
                        default:
                            deleteFolder(entry);
                            break;
                    }
                }
            });
            return;
        }
        showFileActions(entry);
    }

    private void showFileActions(Entry entry) {
        String[] items = {
                "Download",
                "Share link",
                "Details",
                "Rename",
                entry.starred ? "Remove the star" : "Star",
                "Move to the trash",
                "Delete for good",
        };
        Ui.choose(this, entry.name, items, null, new Ui.OnChoice() {
            @Override
            public void pick(int which) {
                switch (which) {
                    case 0:
                        download(entry);
                        break;
                    case 1:
                        createShare(entry);
                        break;
                    case 2:
                        showDetails(entry);
                        break;
                    case 3:
                        renameFile(entry);
                        break;
                    case 4:
                        star(entry, !entry.starred);
                        break;
                    case 5:
                        trash(entry);
                        break;
                    default:
                        deleteFile(entry);
                        break;
                }
            }
        });
    }

    private void download(Entry entry) {
        TransferService.enqueueDownload(this, entry.id, entry.name, entry.mime, entry.size);
        Ui.toast(this, getString(R.string.download_queued));
    }

    private void showDetails(Entry entry) {
        StringBuilder text = new StringBuilder();
        text.append("Name: ").append(entry.name).append('\n');
        text.append("Size: ").append(Format.bytes(entry.size)).append('\n');
        text.append("Type: ").append(entry.mime).append('\n');
        text.append("Parts: ").append(entry.parts).append('\n');
        if (!entry.createdAt.isEmpty()) {
            text.append("Created: ").append(Format.date(entry.createdAt)).append('\n');
        }
        if (!entry.sha256.isEmpty()) {
            text.append("SHA-256: ").append(entry.sha256).append('\n');
        }
        text.append("Id: ").append(entry.id);
        Ui.message(this, "Details", text.toString());
    }

    private void renameFile(Entry entry) {
        Ui.prompt(this, getString(R.string.rename), "The new name", entry.name, new Ui.OnText() {
            @Override
            public void text(String value) {
                final String name = value.trim();
                if (name.isEmpty()) {
                    return;
                }
                final App app = (App) getApplication();
                Ui.work(new Ui.Work() {
                    @Override
                    public void run() throws Exception {
                        app.api().renameFile(entry.id, name);
                    }
                }, reload());
            }
        });
    }

    private void renameFolder(Entry entry) {
        Ui.prompt(this, getString(R.string.rename), "The new name", entry.name, new Ui.OnText() {
            @Override
            public void text(String value) {
                final String name = value.trim();
                if (name.isEmpty()) {
                    return;
                }
                final App app = (App) getApplication();
                Ui.work(new Ui.Work() {
                    @Override
                    public void run() throws Exception {
                        app.api().renameFolder(entry.id, name);
                    }
                }, reload());
            }
        });
    }

    private void star(final Entry entry, final boolean starred) {
        final App app = (App) getApplication();
        Ui.work(new Ui.Work() {
            @Override
            public void run() throws Exception {
                app.api().starFile(entry.id, starred);
            }
        }, reload());
    }

    private void trash(final Entry entry) {
        final App app = (App) getApplication();
        Ui.work(new Ui.Work() {
            @Override
            public void run() throws Exception {
                app.api().trashFile(entry.id);
            }
        }, new Ui.Done() {
            @Override
            public void done(Exception failure, Object value) {
                if (failure != null) {
                    Ui.error(DriveActivity.this, failure);
                    return;
                }
                Ui.toast(DriveActivity.this, "The file is in the trash");
                load();
            }
        });
    }

    private void deleteFile(final Entry entry) {
        Ui.confirm(this, getString(R.string.delete),
                "“" + entry.name + "” will be gone for good.",
                getString(R.string.delete), new Runnable() {
                    @Override
                    public void run() {
                        final App app = (App) getApplication();
                        Ui.work(new Ui.Work() {
                            @Override
                            public void run() throws Exception {
                                app.api().deleteFile(entry.id);
                            }
                        }, reload());
                    }
                });
    }

    private void deleteFolder(final Entry entry) {
        Ui.confirm(this, getString(R.string.delete),
                "The folder “" + entry.name + "” will be deleted. "
                        + "The files inside it go to the trash.",
                getString(R.string.delete), new Runnable() {
                    @Override
                    public void run() {
                        final App app = (App) getApplication();
                        Ui.work(new Ui.Work() {
                            @Override
                            public void run() throws Exception {
                                app.api().deleteFolder(entry.id);
                            }
                        }, reload());
                    }
                });
    }

    /** The answer of a change: when it worked, the drive is read again. */
    private Ui.Done reload() {
        return new Ui.Done() {
            @Override
            public void done(Exception failure, Object value) {
                if (failure != null) {
                    Ui.error(DriveActivity.this, failure);
                    return;
                }
                load();
            }
        };
    }

    private void createShare(Entry entry) {
        View view = getLayoutInflater().inflate(R.layout.dialog_share, null);
        EditText expires = view.findViewById(R.id.expires);
        EditText password = view.findViewById(R.id.password);
        EditText downloads = view.findViewById(R.id.downloads);

        new android.app.AlertDialog.Builder(this)
                .setTitle(getString(R.string.share))
                .setView(view)
                .setNegativeButton(android.R.string.cancel, null)
                .setPositiveButton(getString(R.string.create),
                        new android.content.DialogInterface.OnClickListener() {
                            @Override
                            public void onClick(android.content.DialogInterface dialog, int which) {
                                int days = number(expires.getText().toString());
                                int max = number(downloads.getText().toString());
                                String secret = password.getText().toString().trim();
                                final App app = (App) getApplication();
                                Ui.run(new Ui.Task() {
                                    @Override
                                    public Object run() throws Exception {
                                        return app.api().createShare(entry.id,
                                                days > 0 ? days : null,
                                                secret.isEmpty() ? null : secret,
                                                max > 0 ? max : null);
                                    }
                                }, new Ui.Done() {
                                    @Override
                                    public void done(Exception failure, Object value) {
                                        if (failure != null) {
                                            Ui.error(DriveActivity.this, failure);
                                            return;
                                        }
                                        showShareLink((ShareItem) value);
                                    }
                                });
                            }
                        })
                .show();
    }

    private int number(String text) {
        try {
            return text.trim().isEmpty() ? 0 : Integer.parseInt(text.trim());
        } catch (NumberFormatException exc) {
            return 0;
        }
    }

    private void showShareLink(ShareItem share) {
        String link = ((App) getApplication()).store().server() + "/s/" + share.token;
        Documents.copy(this, "SkyVault", link);
        Ui.message(this, getString(R.string.link_created),
                link + "\n\nThe link is in the clipboard.");
    }

    // ------------------------------------------------------------- transfers

    @Override
    public void onTransfersChanged(List<TransferStore.Item> items) {
        if (items == null || items.isEmpty()) {
            banner.setVisibility(View.GONE);
            finishedTransfers = 0;
            return;
        }
        // a finished upload brings a new file into the drive
        int finished = 0;
        boolean uploaded = false;
        for (TransferStore.Item item : items) {
            if ("done".equals(item.status)) {
                finished++;
                if ("upload".equals(item.kind)) {
                    uploaded = true;
                }
            }
        }
        if (uploaded && finished != finishedTransfers) {
            load();
        }
        finishedTransfers = finished;
        TransferStore.Item current = null;
        for (TransferStore.Item item : items) {
            if ("running".equals(item.status)) {
                current = item;
                break;
            }
        }
        if (current == null) {
            current = items.get(0);
        }
        banner.setVisibility(View.VISIBLE);
        int percent = current.total > 0
                ? (int) Math.min(100, current.transferred * 100 / current.total) : 0;
        transferProgress.setProgress(percent);
        String state = "queued".equals(current.status) ? "waiting" : current.status;
        String line = current.name + " · " + state + " · " + percent + "%";
        if ("error".equals(current.status) && current.message != null
                && !current.message.isEmpty() && !"error".equals(current.message)) {
            // the reason belongs on the screen: a bar that only says "error"
            // leaves the person using the app with nothing to act on
            line = current.name + " · " + state + ": " + current.message;
        }
        transferText.setText(line);
    }
}
