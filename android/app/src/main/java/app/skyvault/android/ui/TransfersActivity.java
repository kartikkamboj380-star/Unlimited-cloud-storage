package app.skyvault.android.ui;

import android.app.Activity;
import android.os.Bundle;
import android.view.LayoutInflater;
import android.view.View;
import android.view.ViewGroup;
import android.widget.BaseAdapter;
import android.widget.ListView;
import android.widget.ProgressBar;
import android.widget.TextView;

import app.skyvault.android.R;
import app.skyvault.android.transfer.TransferService;
import app.skyvault.android.transfer.TransferStore;
import app.skyvault.android.util.Format;

import java.util.ArrayList;
import java.util.List;

/**
 * The list of the transfers.
 *
 * Every transfer can be paused, continued and cancelled - and the state is
 * on the disk, so the list is still there when the app is opened again.
 */
public class TransfersActivity extends Activity implements TransferStore.Listener {

    private ListView list;
    private TransferAdapter adapter;
    private TransferStore store;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_transfers);

        list = findViewById(R.id.list);
        adapter = new TransferAdapter();
        list.setAdapter(adapter);
        findViewById(R.id.back).setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View view) {
                finish();
            }
        });

        store = new TransferStore(this);
        store.addListener(this);
    }

    @Override
    protected void onDestroy() {
        if (store != null) {
            store.removeListener(this);
        }
        super.onDestroy();
    }

    @Override
    public void onTransfersChanged(List<TransferStore.Item> items) {
        adapter.replace(items);
    }

    /** The lines of the list of transfers. */
    private class TransferAdapter extends BaseAdapter {

        private final List<TransferStore.Item> items = new ArrayList<>();

        void replace(List<TransferStore.Item> fresh) {
            items.clear();
            if (fresh != null) {
                items.addAll(fresh);
            }
            notifyDataSetChanged();
        }

        @Override
        public int getCount() {
            return items.size();
        }

        @Override
        public TransferStore.Item getItem(int position) {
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
                view = LayoutInflater.from(TransfersActivity.this)
                        .inflate(R.layout.item_transfer, parent, false);
            }
            TransferStore.Item item = items.get(position);
            TextView name = view.findViewById(R.id.name);
            TextView meta = view.findViewById(R.id.meta);
            TextView state = view.findViewById(R.id.state);
            TextView action = view.findViewById(R.id.action);
            ProgressBar bar = view.findViewById(R.id.bar);

            name.setText(item.name);
            StringBuilder line = new StringBuilder();
            line.append("upload".equals(item.kind) ? "Upload" : "Download");
            line.append(" · ").append(Format.bytes(item.transferred));
            if (item.total > 0) {
                line.append(" of ").append(Format.bytes(item.total));
            }
            meta.setText(line.toString());

            String label = item.status;
            if (item.message != null && !item.message.isEmpty() && "running".equals(item.status)) {
                label = item.message;
            }
            state.setText(label);
            bar.setProgress(item.total > 0
                    ? (int) Math.min(100, item.transferred * 100 / item.total) : 0);

            if ("paused".equals(item.status) || "error".equals(item.status)) {
                action.setText("Continue");
                action.setOnClickListener(new View.OnClickListener() {
                    @Override
                    public void onClick(View view) {
                        TransferService.resumeTransfer(TransfersActivity.this, item.id);
                    }
                });
            } else if ("done".equals(item.status)) {
                action.setText("Remove");
                action.setOnClickListener(new View.OnClickListener() {
                    @Override
                    public void onClick(View view) {
                        store.remove(item.id);
                        adapter.replace(store.items());
                    }
                });
            } else {
                action.setText("Pause");
                action.setOnClickListener(new View.OnClickListener() {
                    @Override
                    public void onClick(View view) {
                        TransferService.pauseTransfer(TransfersActivity.this, item.id);
                    }
                });
            }
            return view;
        }
    }
}
