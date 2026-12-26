package app.skyvault.android.ui;

import app.skyvault.android.model.FileItem;
import app.skyvault.android.model.FolderItem;

/**
 * One line of the drive - a folder or a file.
 *
 * The list of the drive mixes two kinds of things, so the screen works
 * with one simple row instead of two.
 */
public class Entry {

    public static final int FOLDER = 0;
    public static final int FILE = 1;

    public final int type;
    public final String id;
    public final String name;

    public String mime = "";
    public long size;
    public boolean starred;
    public String createdAt = "";
    public String sha256 = "";
    public int parts = 1;
    public String folderId = "";
    public String status = "";

    private Entry(int type, String id, String name) {
        this.type = type;
        this.id = id == null ? "" : id;
        this.name = name == null ? "" : name;
    }

    public static Entry folder(FolderItem folder) {
        Entry entry = new Entry(FOLDER, folder.id, folder.name);
        entry.folderId = folder.parentId == null ? "" : folder.parentId;
        return entry;
    }

    public static Entry file(FileItem file) {
        Entry entry = new Entry(FILE, file.id, file.name);
        entry.mime = file.mime;
        entry.size = file.size;
        entry.starred = file.starred;
        entry.createdAt = file.createdAt;
        entry.sha256 = file.sha256 == null ? "" : file.sha256;
        entry.parts = file.parts;
        entry.folderId = file.folderId == null ? "" : file.folderId;
        entry.status = file.status;
        return entry;
    }

    public boolean isFolder() {
        return type == FOLDER;
    }

    /** The kind of the file - used for the icon of the row. */
    public String kind() {
        if (isFolder()) {
            return "folder";
        }
        String type = mime == null ? "" : mime.toLowerCase();
        if (type.startsWith("image/")) {
            return "image";
        }
        if (type.startsWith("video/")) {
            return "video";
        }
        if (type.startsWith("audio/")) {
            return "audio";
        }
        if (type.equals("application/pdf")) {
            return "pdf";
        }
        if (type.startsWith("text/") || type.contains("json") || type.contains("xml")
                || type.contains("javascript") || type.contains("zip") || type.contains("compressed")) {
            return "text";
        }
        return "file";
    }
}
