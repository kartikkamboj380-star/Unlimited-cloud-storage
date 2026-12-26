package app.skyvault.android.model;

import app.skyvault.android.util.Json;

import java.util.Map;

/** The account of the user. */
public class UserInfo {

    public final String id;
    public final String email;
    public final String name;
    public final boolean admin;
    public final long usedBytes;
    public final Long maxUploadBytes;
    public final String provider;

    public UserInfo(Map<String, Object> json) {
        this.id = Json.string(json, "id", "");
        this.email = Json.string(json, "email", "");
        this.name = Json.string(json, "name", "");
        this.admin = Json.optBool(json, "is_admin", false);
        this.usedBytes = Json.optLong(json, "used_bytes", 0);
        long max = Json.optLong(json, "max_upload_bytes", -1);
        this.maxUploadBytes = max < 0 ? null : max;
        this.provider = Json.string(json, "provider", "password");
    }
}
