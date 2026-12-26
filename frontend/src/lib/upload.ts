/**
 * Resumable upload engine.
 *
 * The browser slices the file into segments and sends them one by one. Every
 * segment is verified by the server (sha256), can be retried independently
 * and - most importantly - an interrupted upload continues exactly where it
 * stopped instead of starting over.
 */
import { getToken } from "./api";

export interface UploadInit {
  upload_id: string;
  file_id: string;
  segment_size: number;
  chunk_size: number;
  total_segments: number;
  total_chunks: number;
  received: number[];
}

export interface UploadState {
  upload_id: string;
  file_id: string;
  status: string;
  size: number;
  segment_size: number;
  chunk_size: number;
  total_segments: number;
  total_chunks: number;
  received: number[];
  missing: number[];
}

export interface UploadResult {
  fileId: string;
  uploadId: string;
  name: string;
  size: number;
  resumed: boolean;
}

export interface UploadOptions {
  file: File;
  folderId?: string | null;
  sha256?: string | null;
  uploadId?: string | null;
  onProgress?: (loaded: number, total: number) => void;
  onStatus?: (status: string) => void;
  signal?: AbortSignal;
  retries?: number;
}

const RETRY_DELAYS = [800, 2000, 5000, 12000];

export class UploadError extends Error {
  status: number;
  payload: Record<string, unknown>;
  constructor(message: string, status = 0, payload: Record<string, unknown> = {}) {
    super(message);
    this.status = status;
    this.payload = payload;
  }
}

async function apiCall<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = { ...((init.headers as Record<string, string>) || {}) };
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  const resp = await fetch(`/api${path}`, { ...init, headers });
  let body: unknown = undefined;
  const text = await resp.text();
  if (text) {
    try {
      body = JSON.parse(text);
    } catch {
      body = { detail: text.slice(0, 200) };
    }
  }
  if (!resp.ok) {
    const detail =
      body && typeof body === "object" && "detail" in body
        ? String((body as Record<string, unknown>).detail)
        : `Request failed (${resp.status})`;
    const payload = body && typeof body === "object" ? (body as Record<string, unknown>) : {};
    throw new UploadError(detail, resp.status, payload);
  }
  return body as T;
}

/** PUT one segment with progress reporting and retries. */
function putSegment(
  url: string,
  blob: Blob,
  headers: Record<string, string>,
  onProgress: (loaded: number) => void,
  signal: AbortSignal | undefined
): Promise<void> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("PUT", url);
    for (const [key, value] of Object.entries(headers)) xhr.setRequestHeader(key, value);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress(e.loaded);
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve();
        return;
      }
      let detail = `Upload failed (${xhr.status})`;
      try {
        const parsed = JSON.parse(xhr.responseText);
        if (parsed?.detail) detail = String(parsed.detail);
      } catch {
        /* keep default */
      }
      reject(new UploadError(detail, xhr.status));
    };
    xhr.onerror = () => reject(new UploadError("Network error while uploading"));
    xhr.onabort = () => reject(new UploadError("Upload cancelled", 0));
    signal?.addEventListener("abort", () => xhr.abort(), { once: true });
    xhr.send(blob);
  });
}

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

export async function uploadFile(options: UploadOptions): Promise<UploadResult> {
  const { file } = options;
  const retries = options.retries ?? 4;
  const signal = options.signal;

  let init: UploadInit;
  let resumed = false;
  if (options.uploadId) {
    const state = await apiCall<UploadState>(`/uploads/${options.uploadId}`);
    init = {
      upload_id: state.upload_id,
      file_id: state.file_id,
      segment_size: state.segment_size,
      chunk_size: state.chunk_size,
      total_segments: state.total_segments,
      total_chunks: state.total_chunks,
      received: state.received,
    };
    resumed = true;
  } else {
    init = await apiCall<UploadInit>("/uploads", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: file.name,
        size: file.size,
        mime: file.type || undefined,
        folder_id: options.folderId ?? undefined,
        sha256: options.sha256 ?? undefined,
      }),
    });
  }

  const segmentSize = init.segment_size;
  const total = file.size;
  const done = new Set(init.received);
  let loaded = [...done].reduce((acc, index) => {
    const start = index * segmentSize;
    return acc + Math.max(0, Math.min(segmentSize, total - start));
  }, 0);
  options.onProgress?.(loaded, total);

  for (let index = 0; index < init.total_segments; index += 1) {
    if (done.has(index)) continue;
    if (signal?.aborted) throw new UploadError("Upload cancelled", 0);
    const start = index * segmentSize;
    const end = Math.min(start + segmentSize, total);
    const blob = file.slice(start, end);
    options.onStatus?.(`segment ${index + 1}/${init.total_segments}`);

    let attempt = 0;
    for (;;) {
      try {
        await putSegment(
          `/api/uploads/${init.upload_id}/segments/${index}`,
          blob,
          { "Content-Type": "application/octet-stream" },
          (bytes) => options.onProgress?.(loaded + bytes, total),
          signal
        );
        break;
      } catch (err) {
        const error = err as UploadError;
        if (error.status === 409) {
          // the server needs a different segment order (or the chunk was
          // reset): re-read the state and continue with what is missing
          const state = await apiCall<UploadState>(`/uploads/${init.upload_id}`);
          const missing = new Set(state.missing);
          done.clear();
          state.received.forEach((i) => done.add(i));
          loaded = [...done].reduce((acc, i) => {
            const s = i * segmentSize;
            return acc + Math.max(0, Math.min(segmentSize, total - s));
          }, 0);
          options.onProgress?.(loaded, total);
          if (missing.has(index)) {
            attempt += 1;
            if (attempt > retries) throw error;
            await sleep(RETRY_DELAYS[Math.min(attempt - 1, RETRY_DELAYS.length - 1)]);
            continue;
          }
          break;
        }
        if (error.status >= 400 && error.status < 500 && error.status !== 429) throw error;
        attempt += 1;
        if (attempt > retries) throw error;
        await sleep(RETRY_DELAYS[Math.min(attempt - 1, RETRY_DELAYS.length - 1)]);
      }
    }
    loaded += blob.size;
    done.add(index);
    options.onProgress?.(loaded, total);
  }

  options.onStatus?.("verifying");
  const complete = await apiCall<{ file: { id: string; name: string; size: number } }>(
    `/uploads/${init.upload_id}/complete`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sha256: options.sha256 ?? undefined }),
    }
  );
  return {
    fileId: complete.file.id,
    uploadId: init.upload_id,
    name: complete.file.name,
    size: complete.file.size,
    resumed,
  };
}

export async function abortUpload(uploadId: string): Promise<void> {
  try {
    await apiCall(`/uploads/${uploadId}`, { method: "DELETE" });
  } catch {
    /* the session expires on its own */
  }
}

export async function listActiveUploads(): Promise<UploadState[]> {
  try {
    return await apiCall<UploadState[]>("/uploads");
  } catch {
    return [];
  }
}
