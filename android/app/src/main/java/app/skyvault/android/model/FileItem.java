package app.skyvault.android.model;

import app.skyvault.android.util.Json;

import java.util.Map;

/** A file of the drive. */
public class FileItem {

    public final String id;
    public final String name;
    public final String mime;
    public final long size;
    public final String status;
    public final String folderId;
    public final boolean starred;
    public final String sha256;
    public final int parts;
    public final String createdAt;

    public FileItem(Map<String, Object> json) {
        this.id = Json.string(json, "id", "");
        this.name = Json.string(json, "name", "file");
        this.mime = Json.string(json, "mime", "application/octet-stream");
        this.size = Json.optLong(json, "size", 0);
        this.status = Json.string(json, "status", "ready");
        this.folderId = Json.optString(json, "folder_id");
        this.starred = Json.optBool(json, "starred", false);
        this.sha256 = Json.optString(json, "sha256");
        this.parts = Json.optInt(json, "parts", 1);
        this.createdAt = Json.optString(json, "created_at");
    }

    /** The kind of the file - used for the icon of the row. */
    public String kind() {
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
