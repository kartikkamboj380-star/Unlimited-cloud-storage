package app.skyvault.android.model;

import app.skyvault.android.util.Json;

import java.util.Map;

/** A public link of a file. */
public class ShareItem {

    public final String id;
    public final String fileId;
    public final String fileName;
    /** The raw token - the server only returns it when the link is created. */
    public final String token;
    public final boolean hasPassword;
    public final Integer maxDownloads;
    public final int downloads;
    public final boolean revoked;
    public final String expiresAt;

    public ShareItem(Map<String, Object> json) {
        this.id = Json.string(json, "id", "");
        this.fileId = Json.string(json, "file_id", "");
        this.fileName = Json.string(json, "file_name", "");
        this.token = Json.optString(json, "token");
        this.hasPassword = Json.optBool(json, "has_password", false);
        long max = Json.optLong(json, "max_downloads", -1);
        this.maxDownloads = max < 0 ? null : (int) max;
        this.downloads = Json.optInt(json, "downloads", 0);
        this.revoked = Json.optBool(json, "revoked", false);
        this.expiresAt = Json.optString(json, "expires_at");
    }
}
