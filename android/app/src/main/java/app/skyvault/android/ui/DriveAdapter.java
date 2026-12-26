package app.skyvault.android.ui;

import android.content.Context;
import android.view.LayoutInflater;
import android.view.View;
import android.view.ViewGroup;
import android.widget.BaseAdapter;
import android.widget.ImageView;
import android.widget.TextView;

import app.skyvault.android.R;
import app.skyvault.android.util.Format;

import java.util.ArrayList;
import java.util.List;

/** The lines of the drive. */
public class DriveAdapter extends BaseAdapter {

    /** What happens when a line is touched. */
    public interface OnAction {
        void onOpen(Entry entry);

        void onMore(Entry entry, View anchor);
    }

    private final LayoutInflater inflater;
    private final List<Entry> entries = new ArrayList<>();
    private final OnAction action;

    public DriveAdapter(Context context, OnAction action) {
        this.inflater = LayoutInflater.from(context);
        this.action = action;
    }

    /** Puts a new list on the screen. */
    public void replace(List<Entry> fresh) {
        entries.clear();
        if (fresh != null) {
            entries.addAll(fresh);
        }
        notifyDataSetChanged();
    }

    @Override
    public int getCount() {
        return entries.size();
    }

    @Override
    public Entry getItem(int position) {
        return entries.get(position);
    }

    @Override
    public long getItemId(int position) {
        return position;
    }

    @Override
    public int getViewTypeCount() {
        return 2;
    }

    @Override
    public int getItemViewType(int position) {
        return entries.get(position).isFolder() ? 0 : 1;
    }

    @Override
    public View getView(int position, View convertView, ViewGroup parent) {
        Entry entry = entries.get(position);
        View view = convertView;
        if (view == null) {
            view = inflater.inflate(R.layout.item_file, parent, false);
        }
        ImageView icon = view.findViewById(R.id.icon);
        TextView name = view.findViewById(R.id.name);
        TextView meta = view.findViewById(R.id.meta);
        View more = view.findViewById(R.id.more);

        icon.setImageResource(Documents.icon(entry.kind()));
        name.setText(entry.name);
        if (entry.isFolder()) {
            meta.setText("Folder");
        } else {
            StringBuilder line = new StringBuilder();
            line.append(Format.bytes(entry.size));
            if (entry.starred) {
                line.append(" · ★");
            }
            if (!entry.createdAt.isEmpty()) {
                line.append(" · ").append(Format.date(entry.createdAt));
            }
            meta.setText(line.toString());
        }

        view.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                action.onOpen(entry);
            }
        });
        view.setOnLongClickListener(new View.OnLongClickListener() {
            @Override
            public boolean onLongClick(View v) {
                action.onMore(entry, v);
                return true;
            }
        });
        more.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                action.onMore(entry, v);
            }
        });
        return view;
    }
}
