/**
 * Direct download: the device pulls the file straight out of its own private
 * Telegram channel.
 *
 * The application server only hands out catalogue data (which document lives
 * in which message of which channel). The bytes travel from the Telegram
 * cloud straight into the device, so the server transfers *nothing*.
 *
 * This is the download counterpart of `directUpload.ts`: the same session,
 * the same channel, the same MTProto transport - only the direction differs.
 *
 * The telegram library writes into the sink through its "writer target"
 * contract: `write(data)` for every chunk and `close()` when a *document* is
 * complete. The sinks below implement exactly that contract, keep the file
 * open across the documents and are finalised with `finish()`.
 */
import { api, ApiError } from "../api";
import { Sha256 } from "../sha256";
import { connectTelegram, directChannel } from "./session";

export interface DirectDownloadPart {
  index: number;
  message_id: number;
  size: number;
}

export interface DirectDownloadPlan {
  file_id: string;
  name: string;
  mime: string;
  size: number;
  sha256: string | null;
  chat_id: number;
  parts: DirectDownloadPart[];
}

/** Above this size the browser does not re-hash the bytes (too slow). */
export const VERIFY_LIMIT = 256 * 1024 * 1024;
/** Without a file system handle the bytes are kept in memory - cap it. */
export const MEMORY_LIMIT = 512 * 1024 * 1024;

/**
 * Ask the server for the download plan.
 *
 * `null` means "this file is not stored in your private channel" - the caller
 * then falls back to the relayed download.
 */
export async function fetchDirectPlan(fileId: string): Promise<DirectDownloadPlan | null> {
  try {
    return await api<DirectDownloadPlan>(`/uploads/direct/download/${fileId}`);
  } catch (error) {
    if (error instanceof ApiError && error.status === 409) return null;
    throw error;
  }
}

/**
 * A sink receives the bytes of the file in order.
 *
 * The telegram library writes every document of a file through its own
 * "writer target" and closes that target when the document is done - so
 * `close()` is called **once per document**, not once per file. The sink
 * therefore keeps the underlying resource open and is finalised with
 * `finish()` when the whole file is through.
 */
export interface Sink {
  write(data: Uint8Array): Promise<void>;
  /** The library finished one document. The file stays open. */
  close(): Promise<void>;
  /** The whole file is complete - now the resource may be closed. */
  finish(): Promise<void>;
  abort(): Promise<void>;
  /** How many bytes have been written so far. */
  readonly bytesWritten: number;
}

/** Base class that makes `close()`, `finish()` and `abort()` safe to repeat. */
abstract class BaseSink implements Sink {
  protected finished = false;
  protected aborted = false;
  protected written = 0;

  abstract write(data: Uint8Array): Promise<void>;

  get bytesWritten(): number {
    return this.written;
  }

  async close(): Promise<void> {
    /* one document is done - the file continues */
  }

  async finish(): Promise<void> {
    if (this.finished || this.aborted) return;
    this.finished = true;
  }

  async abort(): Promise<void> {
    if (this.aborted || this.finished) return;
    this.aborted = true;
  }
}

/** Streams the file into a file the user picks (Chrome / Edge desktop). */
class DiskSink extends BaseSink {
  constructor(private readonly writer: WritableStreamDefaultWriter) {
    super();
  }

  async write(data: Uint8Array): Promise<void> {
    await this.writer.write(data as unknown as BufferSource);
    this.written += data.length;
  }

  override async finish(): Promise<void> {
    if (this.finished || this.aborted) return;
    this.finished = true;
    await this.writer.close();
  }

  override async abort(): Promise<void> {
    if (this.aborted || this.finished) return;
    this.aborted = true;
    try {
      await this.writer.abort();
    } catch {
      /* the stream is already gone */
    }
  }
}

/** Fallback for browsers without the file system access API. */
class MemorySink extends BaseSink {
  readonly chunks: Uint8Array[] = [];

  override async write(data: Uint8Array): Promise<void> {
    this.chunks.push(data);
    this.written += data.length;
  }

  override async abort(): Promise<void> {
    if (this.aborted || this.finished) return;
    this.aborted = true;
    this.chunks.length = 0;
  }

  blob(): Blob {
    return new Blob(this.chunks as BlobPart[]);
  }
}

/** Hashes everything that flows through it (optional integrity check). */
class HashingSink extends BaseSink {
  private readonly hash = new Sha256();

  constructor(private readonly inner: Sink) {
    super();
  }

  override async write(data: Uint8Array): Promise<void> {
    this.hash.update(data);
    await this.inner.write(data);
    this.written += data.length;
  }

  override async finish(): Promise<void> {
    if (this.finished || this.aborted) return;
    this.finished = true;
    await this.inner.finish();
  }

  override async abort(): Promise<void> {
    if (this.aborted || this.finished) return;
    this.aborted = true;
    await this.inner.abort();
  }

  hex(): string {
    return this.hash.hex();
  }
}

function toNumber(value: unknown): number {
  if (typeof value === "number") return value;
  if (value && typeof (value as { toString?: () => string }).toString === "function") {
    const parsed = Number((value as { toString: () => string }).toString());
    return Number.isFinite(parsed) ? parsed : 0;
  }
  return 0;
}

/**
 * Hand the finished file to the browser.
 *
 * In a browser this triggers the normal download dialog; outside of a browser
 * (tests, scripts) the blob is simply returned to the caller.
 */
function saveToBrowser(blob: Blob, name: string): void {
  const doc = (globalThis as unknown as { document?: Document }).document;
  if (!doc || typeof URL.createObjectURL !== "function") return;
  const url = URL.createObjectURL(blob);
  const anchor = doc.createElement("a");
  anchor.href = url;
  anchor.download = name;
  doc.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

export interface DirectDownloadOptions {
  /** Called with the number of bytes that arrived so far. */
  onProgress?: (loaded: number, total: number) => void;
  /** Aborts the transfer. */
  signal?: AbortSignal;
}

export interface DirectDownloadResult {
  size: number;
  /** How many bytes really arrived. */
  bytesWritten: number;
  /** True when the bytes were checked against the sha256 of the catalogue. */
  verified: boolean;
  sha256: string | null;
  /** How the file was stored on the device. */
  mode: "disk" | "memory";
}

/**
 * The progress callback of the telegram library.
 *
 * Setting `isCanceled` makes the library abort the transfer - that is the
 * documented way to stop a download.
 */
export type ProgressCallback = ((current: unknown, total?: unknown) => void) & {
  isCanceled?: boolean;
};

/** The part of the telegram client that this module needs. */
export interface DownloadClient {  getMessages(
    entity: unknown,
    params: { ids: number[] }
  ): Promise<unknown>;
  downloadMedia(
    message: unknown,
    params: {
      outputFile: unknown;
      progressCallback?: (current: unknown, total?: unknown) => void;
      signal?: AbortSignal;
    }
  ): Promise<unknown>;
}

/**
 * Pull every part of a file out of the channel and write it into the sink.
 *
 * This is the part that actually moves the bytes. The browser and the
 * end-to-end proof in `scripts/verify_direct_download.ts` both use it, so the
 * tested code is the shipped code.
 */
export async function downloadParts(
  client: DownloadClient,
  entity: unknown,
  plan: DirectDownloadPlan,
  sink: Sink,
  options: DirectDownloadOptions = {}
): Promise<void> {
  const ids = plan.parts.map((part) => part.message_id);
  const messages = (await client.getMessages(entity, { ids })) as unknown as Array<
    { id: number } | undefined
  >;
  const byId = new Map<number, unknown>();
  for (const message of messages ?? []) {
    if (!message || typeof message.id !== "number") continue;
    byId.set(message.id, message);
  }

  let loaded = 0;
  try {
    for (const part of plan.parts) {
      if (options.signal?.aborted) throw new Error("download cancelled");
      const message = byId.get(part.message_id);
      if (!message) {
        throw new Error(`document ${part.message_id} is missing in the private channel`);
      }
      const before = loaded;
      // the telegram library aborts the transfer when `isCanceled` is set
      const progressCallback: ProgressCallback = (current: unknown) => {
        if (options.signal?.aborted) progressCallback.isCanceled = true;
        loaded = before + toNumber(current);
        options.onProgress?.(loaded, plan.size);
      };
      await client.downloadMedia(message, {
        outputFile: sink,
        progressCallback,
        signal: options.signal,
      });
      loaded = before + part.size;
      options.onProgress?.(loaded, plan.size);
    }
    // the library closed its target after every document - the file itself
    // is only finished now
    await sink.finish();
    const expected = plan.parts.reduce((sum, part) => sum + part.size, 0);
    if (expected && sink.bytesWritten !== expected) {
      throw new Error(
        `the download was incomplete: ${sink.bytesWritten} of ${expected} bytes arrived`
      );
    }
  } catch (error) {
    await sink.abort().catch(() => undefined);
    throw error;
  }
}

/**
 * Download a file without the server in the data path.
 *
 * Returns `null` when the file is not stored in the private channel of the
 * account (then the caller uses the relayed download).
 */
export async function downloadDirectFile(
  fileId: string,
  options: DirectDownloadOptions = {}
): Promise<DirectDownloadResult | null> {
  const plan = await fetchDirectPlan(fileId);
  if (!plan) return null;

  const client = (await connectTelegram()) as unknown as DownloadClient;
  let sink: Sink | null = null;
  try {
    const channel = await directChannel();
    const entity = await (client as unknown as { getEntity: (p: unknown) => Promise<unknown> })
      .getEntity(channel.invite_link || String(plan.chat_id));

    const picker = (globalThis as unknown as {
      showSaveFilePicker?: (options: { suggestedName: string }) => Promise<{
        createWritable: () => Promise<WritableStreamDefaultWriter>;
      }>;
    }).showSaveFilePicker;

    let mode: "disk" | "memory" = "memory";
    let raw: Sink;
    if (picker) {
      const handle = await picker({ suggestedName: plan.name });
      raw = new DiskSink(await handle.createWritable());
      mode = "disk";
    } else if (plan.size <= MEMORY_LIMIT) {
      raw = new MemorySink();
    } else {
      throw new Error(
        "this browser cannot stream this file to disk - use the server download"
      );
    }
    const verify = plan.size <= VERIFY_LIMIT && Boolean(plan.sha256);
    const hasher = verify ? new HashingSink(raw) : null;
    sink = hasher ?? raw;

    await downloadParts(client, entity, plan, sink, options);
    sink = null;

    const sha256 = hasher ? hasher.hex() : null;
    if (raw instanceof MemorySink) {
      saveToBrowser(raw.blob(), plan.name);
    }
    if (sha256 && plan.sha256 && sha256 !== plan.sha256) {
      throw new Error("the downloaded bytes do not match the checksum of the catalogue");
    }
    const verified = Boolean(sha256 && plan.sha256 && sha256 === plan.sha256);
    return { size: plan.size, bytesWritten: raw.bytesWritten, verified, sha256, mode };
  } catch (error) {
    if (sink) await sink.abort().catch(() => undefined);
    throw error;
  } finally {
    try {
      await (
        client as unknown as { disconnect: () => Promise<void> }
      ).disconnect();
    } catch {
      /* the connection is closed anyway */
    }
  }
}
