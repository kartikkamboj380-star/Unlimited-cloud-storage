/**
 * Resumable direct downloads.
 *
 * A direct download is a sequence of documents that are pulled out of the
 * private Telegram channel of the user. The transfer can be interrupted -
 * the network drops, the browser is closed, the laptop runs out of power -
 * and everything that was already received must not be thrown away.
 *
 * Two pieces make that work:
 *
 * 1. **A staging area on the device.** The bytes are written into the origin
 *    private file system (OPFS) at the offset their document has in the
 *    file. OPFS is part of the browser's storage: it survives a reload and a
 *    restart of the browser, and it is not backed by the RAM of the tab.
 * 2. **A small progress record.** Which documents are already on the device
 *    is written into `localStorage` after every document. The record also
 *    carries a fingerprint of the plan, so a file that changed in the
 *    meantime is never resumed with stale bytes.
 *
 * If the browser has no OPFS (or the user denies the storage), the download
 * falls back to the in-memory / file-picker sinks of `directDownload.ts` -
 * those work, they just cannot be resumed.
 */
import type { DirectDownloadPart, DirectDownloadPlan, Sink } from "./directDownload";

/** The state of an interrupted direct download. */
export interface DownloadProgress {
  fileId: string;
  /** Identifies the plan - a changed plan invalidates the progress. */
  fingerprint: string;
  name: string;
  size: number;
  sha256: string | null;
  /** The message ids of the documents that are already on the device. */
  completedParts: number[];
  /** How many bytes are on the device. */
  bytesWritten: number;
  updatedAt: number;
}

/** Where the progress of the downloads is kept. */
export interface ProgressStore {
  load(fileId: string): DownloadProgress | null;
  save(progress: DownloadProgress): void;
  clear(fileId: string): void;
}

const KEY_PREFIX = "skyvault.direct-download.";

/** The progress of the downloads in the `localStorage` of the browser. */
export class LocalStorageProgressStore implements ProgressStore {
  constructor(private readonly storage: Storage | null = safeLocalStorage()) {}

  load(fileId: string): DownloadProgress | null {
    if (!this.storage) return null;
    try {
      const raw = this.storage.getItem(KEY_PREFIX + fileId);
      if (!raw) return null;
      const parsed = JSON.parse(raw) as DownloadProgress;
      if (!parsed || parsed.fileId !== fileId) return null;
      return parsed;
    } catch {
      return null;
    }
  }

  save(progress: DownloadProgress): void {
    if (!this.storage) return;
    try {
      this.storage.setItem(KEY_PREFIX + progress.fileId, JSON.stringify(progress));
    } catch {
      /* the storage is full or blocked - the download still works */
    }
  }

  clear(fileId: string): void {
    if (!this.storage) return;
    try {
      this.storage.removeItem(KEY_PREFIX + fileId);
    } catch {
      /* nothing to do */
    }
  }
}

/** The progress of the downloads in the RAM - used when storage is blocked. */
export class MemoryProgressStore implements ProgressStore {
  private readonly entries = new Map<string, DownloadProgress>();

  load(fileId: string): DownloadProgress | null {
    return this.entries.get(fileId) ?? null;
  }

  save(progress: DownloadProgress): void {
    this.entries.set(progress.fileId, progress);
  }

  clear(fileId: string): void {
    this.entries.delete(fileId);
  }
}

function safeLocalStorage(): Storage | null {
  try {
    const storage = globalThis.localStorage;
    if (!storage) return null;
    // a browser in a private mode can throw on the first write
    const probe = `${KEY_PREFIX}probe`;
    storage.setItem(probe, "1");
    storage.removeItem(probe);
    return storage;
  } catch {
    return null;
  }
}

/**
 * The fingerprint of a plan.
 *
 * Two plans with the same fingerprint describe the same bytes in the same
 * order - only then may a download be resumed.
 */
export function planFingerprint(plan: DirectDownloadPlan): string {
  const parts = plan.parts
    .map((part) => `${part.message_id}:${part.size}`)
    .sort()
    .join(",");
  return `${plan.file_id}|${plan.size}|${plan.sha256 ?? ""}|${parts}`;
}

/** A writer into the staging area. */
export interface StagedWriter {
  write(offset: number, data: Uint8Array): Promise<void>;
  close(): Promise<void>;
  abort(): Promise<void>;
}

/** The staging area of the device. */
export interface StagedStore {
  open(): Promise<StagedWriter>;
  /** How many bytes are stored. */
  size(): Promise<number>;
  /** The whole file - used for the checksum. */
  read(): Promise<Uint8Array>;
  /** The finished file, ready to be handed to the user. */
  file(name: string): Promise<Blob>;
  /** Remove the temporary data. */
  clear(): Promise<void>;
}

const STAGE_DIR = "skyvault-direct";

/**
 * The staging area in the origin private file system of the browser.
 *
 * OPFS is disk backed, survives a reload of the page and does not eat the
 * memory of the tab - which is exactly what a multi gigabyte download
 * needs.
 */
export class OpfsStagedStore implements StagedStore {
  constructor(
    private readonly dir: FileSystemDirectoryHandle,
    private readonly name: string
  ) {}

  static async create(name: string): Promise<OpfsStagedStore | null> {
    const storage = (globalThis.navigator as Navigator | undefined)?.storage;
    if (!storage || typeof storage.getDirectory !== "function") return null;
    try {
      const root = await storage.getDirectory();
      const dir = await root.getDirectoryHandle(STAGE_DIR, { create: true });
      return new OpfsStagedStore(dir, name);
    } catch {
      return null;
    }
  }

  private async fileHandle(create = false): Promise<FileSystemFileHandle> {
    return this.dir.getFileHandle(this.name, { create });
  }

  async open(): Promise<StagedWriter> {
    const handle = await this.fileHandle(true);
    const writable = await handle.createWritable({ keepExistingData: true });
    return {
      write: async (offset: number, data: Uint8Array) => {
        // the DOM types want a buffer over a plain ArrayBuffer
        const bytes = new Uint8Array(data.length);
        bytes.set(data);
        await writable.write({ type: "write", position: offset, data: bytes });
      },
      close: async () => {
        await writable.close();
      },
      abort: async () => {
        try {
          await writable.abort();
        } catch {
          /* the stream is already gone */
        }
      },
    };
  }

  async size(): Promise<number> {
    try {
      const handle = await this.fileHandle(false);
      const file = await handle.getFile();
      return file.size;
    } catch {
      return 0;
    }
  }

  async read(): Promise<Uint8Array> {
    const handle = await this.fileHandle(false);
    const file = await handle.getFile();
    return new Uint8Array(await file.arrayBuffer());
  }

  async file(name: string): Promise<Blob> {
    const handle = await this.fileHandle(false);
    const file = await handle.getFile();
    // the name of the file is what the browser shows in the download list
    return new Blob([file], { type: file.type || "application/octet-stream" });
  }

  async clear(): Promise<void> {
    try {
      await this.dir.removeEntry(this.name);
    } catch {
      /* nothing stored */
    }
  }
}

/**
 * A sink that writes the documents into the staging area.
 *
 * The telegram library writes every document through `write()` and closes
 * the target when the *document* is done - so the sink can flush the
 * staging area at exactly the right moment: one document at a time.
 */
export class StagedSink implements Sink {
  private readonly offsets: number[];
  private writer: StagedWriter | null = null;
  private partIndex: number;
  private offset: number;
  private finished = false;
  private aborted = false;
  private written: number;

  constructor(
    private readonly store: StagedStore,
    /** Every part of the plan - the skipped ones keep their space. */
    private readonly parts: DirectDownloadPart[],
    /** The index of the first part that still has to be downloaded. */
    startIndex: number,
    /** How many bytes are already on the device. */
    alreadyWritten = 0
  ) {
    this.offsets = [];
    let running = 0;
    for (const part of parts) {
      this.offsets.push(running);
      running += part.size;
    }
    this.partIndex = startIndex;
    this.offset = this.offsets[startIndex] ?? running;
    this.written = alreadyWritten;
  }

  get bytesWritten(): number {
    return this.written;
  }

  async write(data: Uint8Array): Promise<void> {
    if (this.aborted) throw new Error("the download was aborted");
    if (!this.writer) this.writer = await this.store.open();
    await this.writer.write(this.offset, data);
    this.offset += data.length;
    this.written += data.length;
  }

  /** The library finished one document - flush the staging area. */
  async close(): Promise<void> {
    if (this.writer) {
      const writer = this.writer;
      this.writer = null;
      await writer.close();
    }
    this.partIndex += 1;
    this.offset = this.offsets[this.partIndex] ?? this.offset;
  }

  async finish(): Promise<void> {
    if (this.finished || this.aborted) return;
    this.finished = true;
    if (this.writer) {
      const writer = this.writer;
      this.writer = null;
      await writer.close();
    }
  }

  async abort(): Promise<void> {
    if (this.aborted || this.finished) return;
    this.aborted = true;
    if (this.writer) {
      const writer = this.writer;
      this.writer = null;
      await writer.abort().catch(() => undefined);
    }
  }
}
