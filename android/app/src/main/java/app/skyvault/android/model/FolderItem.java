package app.skyvault.android.model;

import app.skyvault.android.util.Json;

import java.util.Map;

/** A folder of the drive. */
public class FolderItem {

    public final String id;
    public final String name;
    public final String parentId;

    public FolderItem(Map<String, Object> json) {
        this.id = Json.string(json, "id", "");
        this.name = Json.string(json, "name", "folder");
        this.parentId = Json.optString(json, "parent_id");
    }
}
