package app.skyvault.android.ui;

import android.app.Activity;
import android.os.Bundle;
import android.view.LayoutInflater;
import android.view.View;
import android.view.ViewGroup;
import android.widget.ImageButton;
import android.widget.ListView;
import android.widget.TextView;

import app.skyvault.android.App;
import app.skyvault.android.R;
import app.skyvault.android.model.ShareItem;
import app.skyvault.android.util.Format;

import java.util.ArrayList;
import java.util.List;

/**
 * The public links of the account.
 *
 * A link is a way to give a file to somebody else - the file itself stays
 * in the drive of the account.
 */
public class SharesActivity extends Activity {

    private ListView list;
    private View empty;
    private ShareAdapter adapter;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_shares);

        list = findViewById(R.id.list);
        empty = findViewById(R.id.empty);
        adapter = new ShareAdapter();
        list.setAdapter(adapter);
        list.setEmptyView(empty);

        findViewById(R.id.back).setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View view) {
                finish();
            }
        });
        findViewById(R.id.refresh).setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View view) {
                load();
            }
        });
    }

    @Override
    protected void onResume() {
        super.onResume();
        load();
    }

    private void load() {
        final App app = (App) getApplication();
        Ui.run(new Ui.Task() {
            @Override
            public Object run() throws Exception {
                return app.api().shares();
            }
        }, new Ui.Done() {
            @Override
            public void done(Exception failure, Object value) {
                if (failure != null) {
                    Ui.error(SharesActivity.this, failure);
                    return;
                }
                List<ShareItem> shares = new ArrayList<>();
                if (value instanceof List) {
                    for (Object item : (List<?>) value) {
                        if (item instanceof ShareItem) {
                            shares.add((ShareItem) item);
                        }
                    }
                }
                adapter.replace(shares);
            }
        });
    }

    /** The lines of the list of links. */
    private class ShareAdapter extends android.widget.BaseAdapter {

        private final List<ShareItem> items = new ArrayList<>();

        void replace(List<ShareItem> fresh) {
            items.clear();
            items.addAll(fresh);
            notifyDataSetChanged();
        }

        @Override
        public int getCount() {
            return items.size();
        }

        @Override
        public ShareItem getItem(int position) {
            return items.get(position);
        }

        @Override
        public long getItemId(int position) {
            return position;
        }

        @Override
        public View getView(int position, View convertView, ViewGroup parent) {
            View view = convertView;
            if (view == null) {
                view = LayoutInflater.from(SharesActivity.this)
                        .inflate(R.layout.item_share, parent, false);
            }
            final ShareItem share = items.get(position);
            TextView name = view.findViewById(R.id.name);
            TextView meta = view.findViewById(R.id.meta);
            ImageButton more = view.findViewById(R.id.more);

            name.setText(share.fileName == null || share.fileName.isEmpty()
                    ? "A shared file" : share.fileName);
            StringBuilder line = new StringBuilder();
            line.append(share.downloads).append(" downloads");
            if (share.maxDownloads != null) {
                line.append(" of ").append(share.maxDownloads);
            }
            if (share.hasPassword) {
                line.append(" · with a password");
            }
            if (!share.expiresAt.isEmpty()) {
                line.append(" · until ").append(Format.date(share.expiresAt));
            }
            if (share.revoked) {
                line.append(" · revoked");
            }
            meta.setText(line.toString());

            view.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    showActions(share);
                }
            });
            more.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    showActions(share);
                }
            });
            return view;
        }
    }

    private void showActions(final ShareItem share) {
        String link = ((App) getApplication()).store().server() + "/s/" + share.token;
        final boolean known = share.token != null && !share.token.isEmpty();
        String[] items = known
                ? new String[]{"Copy the link", "Revoke the link"}
                : new String[]{"The link is not shown again", "Revoke the link"};
        Ui.choose(this, share.fileName, items, null, new Ui.OnChoice() {
            @Override
            public void pick(int which) {
                if (which == 0) {
                    if (!known) {
                        Ui.message(SharesActivity.this, getString(R.string.shares),
                                "The server shows the link only once - when it is created. "
                                        + "Create a new link to get it back.");
                        return;
                    }
                    Documents.copy(SharesActivity.this, "SkyVault", link);
                    Ui.toast(SharesActivity.this, "The link is in the clipboard");
                    return;
                }
                Ui.confirm(SharesActivity.this, getString(R.string.delete),
                        "The link will not work any more.",
                        "Revoke", new Runnable() {
                            @Override
                            public void run() {
                                final App app = (App) getApplication();
                                Ui.work(new Ui.Work() {
                                    @Override
                                    public void run() throws Exception {
                                        app.api().revokeShare(share.id);
                                    }
                                }, new Ui.Done() {
                                    @Override
                                    public void done(Exception failure, Object value) {
                                        if (failure != null) {
                                            Ui.error(SharesActivity.this, failure);
                                            return;
                                        }
                                        load();
                                    }
                                });
                            }
                        });
            }
        });
    }
}
