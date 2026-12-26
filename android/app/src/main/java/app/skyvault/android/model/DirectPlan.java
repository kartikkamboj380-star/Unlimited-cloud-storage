package app.skyvault.android.model;

import app.skyvault.android.util.Json;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/**
 * The catalogue of a file that lives in the private Telegram channel of the
 * account.
 *
 * The plan contains **no** file bytes - only the message ids of the
 * documents, their sizes and the checksum of the file. It is the same
 * catalogue that the web app uses for its direct download, so the phone
 * verifies its download against exactly the same numbers.
 */
public class DirectPlan {

    /** One document of the file. */
    public static class Document {
        public final int index;
        public final int messageId;
        public final long size;

        Document(int index, int messageId, long size) {
            this.index = index;
            this.messageId = messageId;
            this.size = size;
        }
    }

    public final String fileId;
    public final String name;
    public final String mime;
    public final long size;
    public final String sha256;
    public final long chatId;
    public final List<Document> documents = new ArrayList<>();

    public DirectPlan(Map<String, Object> json) {
        this.fileId = Json.string(json, "file_id", "");
        this.name = Json.string(json, "name", "");
        this.mime = Json.string(json, "mime", "application/octet-stream");
        this.size = Json.optLong(json, "size", 0);
        this.sha256 = Json.optString(json, "sha256");
        this.chatId = Json.optLong(json, "chat_id", 0);
        for (Map<String, Object> part : Json.optObjectList(json, "parts")) {
            documents.add(new Document(
                    Json.optInt(part, "index", 0),
                    (int) Json.optLong(part, "message_id", 0),
                    Json.optLong(part, "size", 0)));
        }
    }

    /** The byte offset of a document inside the file. */
    public long offsetOf(int index) {
        long offset = 0;
        for (Document document : documents) {
            if (document.index == index) {
                return offset;
            }
            offset += document.size;
        }
        return offset;
    }
}
