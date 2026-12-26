import { beforeEach, describe, expect, it, vi } from "vitest";

// The module talks to the server and to Telegram - both are replaced here.
const fetchPlan = vi.fn();
const connect = vi.fn();
const directChannel = vi.fn();

vi.mock("../api", () => ({
  api: (...args: unknown[]) => fetchPlan(...args),
  ApiError: class ApiError extends Error {
    status: number;
    constructor(status: number, message: string) {
      super(message);
      this.status = status;
    }
  },
}));

vi.mock("./session", () => ({
  connectTelegram: () => connect(),
  directChannel: () => directChannel(),
}));

import { downloadDirectFile, getStoredProgress, forgetStoredProgress } from "./directDownload";
import {
  MemoryProgressStore,
  OpfsStagedStore,
  planFingerprint,
  StagedSink,
  type DownloadProgress,
  type StagedStore,
  type StagedWriter,
} from "./directResume";

/** A staging area in the RAM - the same contract as the OPFS one. */
class MemoryStagedStore implements StagedStore {
  bytes = new Uint8Array(0);
  cleared = false;
  writes = 0;
  /** The content of the file before it was removed. */
  lastContent = new Uint8Array(0);

  async open(): Promise<StagedWriter> {
    this.writes += 1;
    return {
      write: async (offset: number, data: Uint8Array) => {
        const end = offset + data.length;
        if (this.bytes.length < end) {
          const grown = new Uint8Array(end);
          grown.set(this.bytes);
          this.bytes = grown;
        }
        this.bytes.set(data, offset);
      },
      close: async () => undefined,
      abort: async () => undefined,
    };
  }

  async size(): Promise<number> {
    return this.bytes.length;
  }

  async read(): Promise<Uint8Array> {
    return this.bytes;
  }

  async file(): Promise<Blob> {
    return new Blob([this.bytes]);
  }

  async clear(): Promise<void> {
    this.cleared = true;
    this.lastContent = this.bytes;
    this.bytes = new Uint8Array(0);
  }
}

/**
 * A fake telegram client that can fail in the middle of a file.
 *
 * It mimics the library's writer target: it writes the bytes into the sink
 * and closes the sink after every document.
 */
function makeClient(bytes: Record<number, Uint8Array>, failAfter?: number) {
  let calls = 0;
  return {
    getEntity: vi.fn(async () => ({ id: 42 })),
    getMessages: vi.fn(async (_entity: unknown, params: { ids: number[] }) =>
      params.ids.map((id) => ({ id }))
    ),
    downloadMedia: vi.fn(
      async (
        message: { id: number },
        params: {
          outputFile: {
            write: (data: Uint8Array) => Promise<void>;
            close: () => Promise<void>;
            finish: () => Promise<void>;
          };
        }
      ) => {
        calls += 1;
        if (failAfter !== undefined && calls > failAfter) {
          throw new Error("the connection was lost");
        }
        const data = bytes[message.id];
        if (!data) throw new Error("no such message");
        await params.outputFile.write(data);
        // the library closes its target after every document
        await params.outputFile.close();
        return undefined;
      }
    ),
    disconnect: vi.fn(async () => undefined),
  };
}

const PLAN = {
  file_id: "f1",
  name: "movie.bin",
  mime: "application/octet-stream",
  size: 9,
  sha256: null,
  chat_id: 42,
  parts: [
    { index: 0, message_id: 1000, size: 3 },
    { index: 1, message_id: 1001, size: 3 },
    { index: 2, message_id: 1002, size: 3 },
  ],
};

describe("resumable direct download", () => {
  beforeEach(() => {
    fetchPlan.mockReset();
    connect.mockReset();
    directChannel.mockReset();
    directChannel.mockResolvedValue({ chat_id: 42, invite_link: "https://t.me/+abc" });
  });

  it("keeps the bytes of an interrupted download", async () => {
    const store = new MemoryProgressStore();
    const staged = new MemoryStagedStore();
    fetchPlan.mockResolvedValue(PLAN);
    const first = new Uint8Array([1, 2, 3]);
    const second = new Uint8Array([4, 5, 6]);
    const third = new Uint8Array([7, 8, 9]);
    const client = makeClient({ 1000: first, 1001: second, 1002: third }, 1);
    connect.mockResolvedValue(client);

    // the connection dies after the first document
    await expect(
      downloadDirectFile("f1", { progressStore: store, stagedStore: staged })
    ).rejects.toThrow(/connection was lost/);

    // the progress of the first document was written down
    const progress = store.load("f1");
    expect(progress).not.toBeNull();
    expect(progress?.completedParts).toEqual([1000]);
    expect(progress?.bytesWritten).toBe(3);
    // and the bytes themselves are on the device
    expect(Array.from(staged.bytes)).toEqual([1, 2, 3]);
  });

  it("continues an interrupted download instead of starting over", async () => {
    const store = new MemoryProgressStore();
    const staged = new MemoryStagedStore();
    fetchPlan.mockResolvedValue(PLAN);
    const client = makeClient(
      { 1000: new Uint8Array([1, 2, 3]), 1001: new Uint8Array([4, 5, 6]), 1002: new Uint8Array([7, 8, 9]) },
      1
    );
    connect.mockResolvedValue(client);
    await expect(
      downloadDirectFile("f1", { progressStore: store, stagedStore: staged })
    ).rejects.toThrow();

    // the second run: the connection works
    const second = makeClient({
      1000: new Uint8Array([1, 2, 3]),
      1001: new Uint8Array([4, 5, 6]),
      1002: new Uint8Array([7, 8, 9]),
    });
    connect.mockResolvedValue(second);
    const result = await downloadDirectFile("f1", { progressStore: store, stagedStore: staged });

    expect(result?.resumed).toBe(true);
    expect(result?.resumedBytes).toBe(3);
    expect(result?.bytesWritten).toBe(9);
    // the first document was NOT fetched again
    expect(second.downloadMedia).toHaveBeenCalledTimes(2);
    expect((second.downloadMedia.mock.calls[0][0] as { id: number }).id).toBe(1001);
    // and the file on the device was complete
    expect(Array.from(staged.lastContent)).toEqual([1, 2, 3, 4, 5, 6, 7, 8, 9]);
    // the staging area is cleaned up after a successful download
    expect(staged.cleared).toBe(true);
    expect(store.load("f1")).toBeNull();
  });

  it("starts over when the plan changed in the meantime", async () => {
    const store = new MemoryProgressStore();
    const staged = new MemoryStagedStore();
    const stale: DownloadProgress = {
      fileId: "f1",
      fingerprint: "something-else",
      name: "movie.bin",
      size: 9,
      sha256: null,
      completedParts: [1000, 1001],
      bytesWritten: 6,
      updatedAt: Date.now(),
    };
    store.save(stale);
    fetchPlan.mockResolvedValue(PLAN);
    const client = makeClient({
      1000: new Uint8Array([1, 2, 3]),
      1001: new Uint8Array([4, 5, 6]),
      1002: new Uint8Array([7, 8, 9]),
    });
    connect.mockResolvedValue(client);

    const result = await downloadDirectFile("f1", { progressStore: store, stagedStore: staged });
    expect(result?.resumed).toBe(false);
    // every document was fetched again
    expect(client.downloadMedia).toHaveBeenCalledTimes(3);
  });

  it("does not resume without a staging area", async () => {
    const store = new MemoryProgressStore();
    store.save({
      fileId: "f1",
      fingerprint: planFingerprint(PLAN),
      name: "movie.bin",
      size: 9,
      sha256: null,
      completedParts: [1000],
      bytesWritten: 3,
      updatedAt: Date.now(),
    });
    fetchPlan.mockResolvedValue(PLAN);
    const client = makeClient({
      1000: new Uint8Array([1, 2, 3]),
      1001: new Uint8Array([4, 5, 6]),
      1002: new Uint8Array([7, 8, 9]),
    });
    connect.mockResolvedValue(client);

    const result = await downloadDirectFile("f1", {
      progressStore: store,
      stagedStore: null,
    });
    // the bytes of the earlier run are gone - everything is fetched again
    expect(result?.resumed).toBe(false);
    expect(client.downloadMedia).toHaveBeenCalledTimes(3);
  });

  it("exposes and forgets the progress of a file", () => {
    const store = new MemoryProgressStore();
    // the module store is the localStorage one - the tests use their own
    const progress: DownloadProgress = {
      fileId: "f2",
      fingerprint: "x",
      name: "a.bin",
      size: 1,
      sha256: null,
      completedParts: [1],
      bytesWritten: 1,
      updatedAt: 1,
    };
    store.save(progress);
    expect(store.load("f2")).toEqual(progress);
    store.clear("f2");
    expect(store.load("f2")).toBeNull();
    // the public helpers must not throw without a browser storage
    expect(() => getStoredProgress("does-not-exist")).not.toThrow();
    expect(() => forgetStoredProgress("does-not-exist")).not.toThrow();
  });

  it("writes every document at its own offset", async () => {
    const staged = new MemoryStagedStore();
    const sink = new StagedSink(staged, PLAN.parts, 0, 0);
    await sink.write(new Uint8Array([1, 2, 3]));
    await sink.close();
    await sink.write(new Uint8Array([4, 5, 6]));
    await sink.close();
    await sink.write(new Uint8Array([7, 8, 9]));
    await sink.finish();
    expect(Array.from(staged.bytes)).toEqual([1, 2, 3, 4, 5, 6, 7, 8, 9]);
    expect(sink.bytesWritten).toBe(9);
  });

  it("keeps the space of the documents that are already there", async () => {
    const staged = new MemoryStagedStore();
    // the first document was already received
    staged.bytes = new Uint8Array([1, 2, 3]);
    const sink = new StagedSink(staged, PLAN.parts, 1, 3);
    await sink.write(new Uint8Array([4, 5, 6]));
    await sink.close();
    await sink.write(new Uint8Array([7, 8, 9]));
    await sink.finish();
    expect(Array.from(staged.bytes)).toEqual([1, 2, 3, 4, 5, 6, 7, 8, 9]);
    // the counter includes the bytes of the earlier run
    expect(sink.bytesWritten).toBe(9);
  });

  it("has no OPFS in a browser without it", async () => {
    // the test environment has no navigator.storage.getDirectory
    await expect(OpfsStagedStore.create("f1")).resolves.toBeNull();
  });
});
