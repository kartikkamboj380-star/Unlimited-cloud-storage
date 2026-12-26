package app.skyvault.android.net;

import app.skyvault.android.model.DirectPlan;
import app.skyvault.android.model.FileItem;
import app.skyvault.android.model.FolderItem;
import app.skyvault.android.model.ShareItem;
import app.skyvault.android.model.UserInfo;
import app.skyvault.android.util.Json;

import java.io.IOException;
import java.net.URLEncoder;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * The typed access to the SkyVault API.
 *
 * Everything the phone needs is here - the same endpoints the web app
 * uses, with the same semantics.
 */
public class SkyVaultApi {

    private final ApiClient client;

    public SkyVaultApi(ApiClient client) {
        this.client = client;
    }

    public ApiClient client() {
        return client;
    }

    // ------------------------------------------------------------------ auth

    /** Signs in and returns the token of the account. */
    public String login(String email, String password) throws IOException {
        Map<String, Object> body = Json.object();
        body.put("email", email);
        body.put("password", password);
        Map<String, Object> answer = client.post("/api/auth/login", body);
        return Json.string(answer, "token", "");
    }

    /** Creates an account and returns its token. */
    public String register(String email, String password, String name) throws IOException {
        Map<String, Object> body = Json.object();
        body.put("email", email);
        body.put("password", password);
        body.put("name", name == null ? "" : name);
        Map<String, Object> answer = client.post("/api/auth/register", body);
        return Json.string(answer, "token", "");
    }

    /** The account of the token. */
    public UserInfo me() throws IOException {
        return new UserInfo(client.get("/api/auth/me"));
    }

    /** The numbers of the account. */
    public static class Usage {
        public final long usedBytes;
        public final long fileCount;
        public final long trashCount;
        public final long shareCount;

        Usage(long usedBytes, long fileCount, long trashCount, long shareCount) {
            this.usedBytes = usedBytes;
            this.fileCount = fileCount;
            this.trashCount = trashCount;
            this.shareCount = shareCount;
        }
    }

    /** The numbers of the account. */
    public Usage usage() throws IOException {
        Map<String, Object> answer = client.get("/api/auth/me/usage");
        return new Usage(
                Json.optLong(answer, "used_bytes", 0),
                Json.optLong(answer, "file_count", 0),
                Json.optLong(answer, "trash_count", 0),
                Json.optLong(answer, "share_count", 0));
    }

    // ----------------------------------------------------------------- drive

    /** The files of a folder (or of the root). */
    public List<FileItem> files(String folderId, String search, int limit) throws IOException {
        // the root of the drive is the folder "root" - without the parameter
        // the server would answer with the files of every folder
        String folder = folderId == null || folderId.isEmpty() ? "root" : folderId;
        StringBuilder path = new StringBuilder("/api/files?pageSize=")
                .append(Math.min(100, Math.max(1, limit)))
                .append("&folderId=").append(encode(folder));
        if (search != null && !search.isEmpty()) {
            path.append("&search=").append(encode(search));
        }
        Map<String, Object> answer = client.get(path.toString());
        List<FileItem> files = new ArrayList<>();
        for (Map<String, Object> item : Json.optObjectList(answer, "items")) {
            files.add(new FileItem(item));
        }
        return files;
    }

    /** The folders of a folder (or of the root). */
    public List<FolderItem> folders(String parentId) throws IOException {
        String path = parentId == null || parentId.isEmpty()
                ? "/api/folders"
                : "/api/folders?parent_id=" + encode(parentId);
        List<FolderItem> folders = new ArrayList<>();
        for (Object item : client.getList(path)) {
            if (item instanceof Map) {
                @SuppressWarnings("unchecked")
                Map<String, Object> json = (Map<String, Object>) item;
                folders.add(new FolderItem(json));
            }
        }
        return folders;
    }

    /** Creates a folder. */
    public FolderItem createFolder(String name, String parentId) throws IOException {
        Map<String, Object> body = Json.object();
        body.put("name", name);
        if (parentId != null && !parentId.isEmpty()) {
            body.put("parent_id", parentId);
        }
        return new FolderItem(client.post("/api/folders", body));
    }

    /** Moves a file into a folder. */
    public void moveFile(String fileId, String folderId) throws IOException {
        Map<String, Object> body = Json.object();
        body.put("folder_id", folderId);
        client.patch("/api/files/" + encode(fileId), body);
    }

    /** Renames a folder. */
    public void renameFolder(String folderId, String name) throws IOException {
        Map<String, Object> body = Json.object();
        body.put("name", name);
        client.patch("/api/folders/" + encode(folderId), body);
    }

    /** Deletes a folder - the files inside it go to the trash. */
    public void deleteFolder(String folderId) throws IOException {
        client.delete("/api/folders/" + encode(folderId));
    }

    /** Renames a file. */
    public void renameFile(String fileId, String name) throws IOException {
        Map<String, Object> body = Json.object();
        body.put("name", name);
        client.patch("/api/files/" + encode(fileId), body);
    }

    /** Stars or unstars a file. */
    public void starFile(String fileId, boolean starred) throws IOException {
        Map<String, Object> body = Json.object();
        body.put("starred", starred);
        client.patch("/api/files/" + encode(fileId), body);
    }

    /** Moves a file to the trash. */
    public void trashFile(String fileId) throws IOException {
        client.post("/api/files/" + encode(fileId) + "/trash", Json.object());
    }

    /** Deletes a file for good. */
    public void deleteFile(String fileId) throws IOException {
        client.delete("/api/files/" + encode(fileId));
    }

    // --------------------------------------------------------------- uploads

    /** Starts a resumable upload and returns its session. */
    public Map<String, Object> initUpload(String name, long size, String mime, String folderId, String sha256)
            throws IOException {
        Map<String, Object> body = Json.object();
        body.put("name", name);
        body.put("size", size);
        if (mime != null) {
            body.put("mime", mime);
        }
        if (folderId != null && !folderId.isEmpty()) {
            body.put("folder_id", folderId);
        }
        if (sha256 != null && !sha256.isEmpty()) {
            body.put("sha256", sha256);
        }
        return client.post("/api/uploads", body);
    }

    /** The state of an upload session - which segments are still missing. */
    public Map<String, Object> uploadState(String uploadId) throws IOException {
        return client.get("/api/uploads/" + encode(uploadId));
    }

    /** Finishes an upload and returns the file. */
    public Map<String, Object> completeUpload(String uploadId, String sha256) throws IOException {
        Map<String, Object> body = Json.object();
        if (sha256 != null && !sha256.isEmpty()) {
            body.put("sha256", sha256);
        }
        return client.post("/api/uploads/" + encode(uploadId) + "/complete", body);
    }

    /** Throws an upload session away. */
    public void abortUpload(String uploadId) throws IOException {
        client.delete("/api/uploads/" + encode(uploadId));
    }

    // ------------------------------------------------------------- downloads

    /** A single use ticket for the native download of a file. */
    public String downloadTicket(String fileId) throws IOException {
        Map<String, Object> answer = client.post("/api/files/" + encode(fileId) + "/download-ticket", Json.object());
        return Json.string(answer, "ticket", "");
    }

    /**
     * The path of the download of a file.
     *
     * The phone downloads with its bearer token and **without** a ticket: a
     * ticket is single use, and a download that was interrupted has to be
     * continued with a second request.
     */
    public String downloadPath(String fileId, String ticket) {
        String path = "/api/files/" + encode(fileId) + "/download";
        if (ticket == null || ticket.isEmpty()) {
            return path;
        }
        return path + "?ticket=" + encode(ticket);
    }

    // ---------------------------------------------------------------- shares

    /** Creates a public link. */
    public ShareItem createShare(String fileId, Integer expiresDays, String password, Integer maxDownloads)
            throws IOException {
        Map<String, Object> body = Json.object();
        body.put("file_id", fileId);
        if (expiresDays != null) {
            body.put("expires_days", expiresDays);
        }
        if (password != null && !password.isEmpty()) {
            body.put("password", password);
        }
        if (maxDownloads != null) {
            body.put("max_downloads", maxDownloads);
        }
        return new ShareItem(client.post("/api/shares", body));
    }

    /** The public links of the account. */
    public List<ShareItem> shares() throws IOException {
        List<ShareItem> shares = new ArrayList<>();
        for (Object item : client.getList("/api/shares")) {
            if (item instanceof Map) {
                @SuppressWarnings("unchecked")
                Map<String, Object> json = (Map<String, Object>) item;
                shares.add(new ShareItem(json));
            }
        }
        return shares;
    }

    /** Revokes a public link. */
    public void revokeShare(String shareId) throws IOException {
        client.delete("/api/shares/" + encode(shareId));
    }

    // ----------------------------------------------------------- direct mode

    /**
     * The catalogue of a file in the private Telegram channel of the
     * account - or {@code null} when the file does not live there.
     */
    public DirectPlan directPlan(String fileId) throws IOException {
        try {
            return new DirectPlan(client.get("/api/uploads/direct/download/" + encode(fileId)));
        } catch (ApiClient.ApiException exc) {
            if (exc.status() == 409) {
                return null;
            }
            throw exc;
        }
    }

    /** The private Telegram channel of the account - {@code null} when there is none. */
    public Map<String, Object> directChannel() throws IOException {
        try {
            return client.get("/api/uploads/direct/channel");
        } catch (ApiClient.ApiException exc) {
            if (exc.status() == 404 || exc.status() == 409 || exc.status() == 501) {
                return null;
            }
            throw exc;
        }
    }

    // ----------------------------------------------------------------- misc

    public static String encode(String value) {
        try {
            return URLEncoder.encode(value == null ? "" : value, "UTF-8");
        } catch (IOException exc) {
            return value == null ? "" : value;
        }
    }

    /** The headers for a request. */
    public static Map<String, String> noHeaders() {
        return new LinkedHashMap<>();
    }
}
