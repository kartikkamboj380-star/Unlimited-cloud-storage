/**
 * The direct upload flow: the device posts the documents into the private
 * Telegram channel of the account and the server only registers them.
 */
import { api } from "../api";
import { uploadDirect } from "./directUpload";
import { connectTelegram, directChannel } from "./session";

export interface DirectPrepare {
  file_id: string;
  chat_id: number;
  part_size: number;
  total_parts: number;
  parts: { index: number; offset: number; length: number; caption: string }[];
  sha256?: string | null;
}

export interface DirectUploadOptions {
  file: File;
  folderId?: string;
  sha256?: string;
  onProgress?: (loaded: number, total: number) => void;
  signal?: AbortSignal;
}

/**
 * Upload a file straight into Telegram and register it in the catalogue.
 *
 * The bytes travel from the device to Telegram; the server only sees the
 * metadata of the finished documents.
 */
export async function uploadDirectFile(
  options: DirectUploadOptions
): Promise<{ fileId: string; uploadId: string; name: string; size: number; resumed: boolean }> {
  const { file, folderId, sha256, onProgress, signal } = options;
  const prepare = await api<DirectPrepare>("/uploads/direct/prepare", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      name: file.name,
      size: file.size,
      mime: file.type || undefined,
      folder_id: folderId,
      sha256,
    }),
  });

  const channel = await directChannel();
  const client = await connectTelegram();
  const uploaded: { index: number; message_id: number; size: number }[] = [];
  let done = 0;
  try {
    for (const part of prepare.parts) {
      if (signal?.aborted) throw new Error("upload cancelled");
      const blob = file.slice(part.offset, part.offset + part.length);
      const result = await uploadDirect(client as never, {
        file: blob,
        name: file.name,
        caption: part.caption,
        target: {
          chatId: channel.chat_id,
          inviteLink: channel.invite_link || undefined,
        },
        onProgress: (loaded) => {
          done += loaded;
          onProgress?.(done, file.size);
        },
        signal,
      });
      uploaded.push({ index: part.index, message_id: result.messageId, size: result.size });
    }
  } finally {
    try {
      await client.disconnect();
    } catch {
      /* the connection is closed anyway */
    }
  }

  const committed = await api<{ file: { id: string; name: string; size: number } }>(
    "/uploads/direct/commit",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        file_id: prepare.file_id,
        parts: uploaded,
        sha256: sha256 ?? null,
      }),
    }
  );
  return {
    fileId: committed.file.id,
    uploadId: "",
    resumed: false,
    name: committed.file.name,
    size: committed.file.size,
  };
}
