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

import { downloadDirectFile, downloadParts, fetchDirectPlan } from "./directDownload";

/**
 * A fake telegram client.
 *
 * It mimics the library's writer target: it writes the bytes into the sink
 * and closes the sink after every document - which is exactly the behaviour
 * that broke the first version of the downloader.
 */
function makeClient(bytes: Record<number, Uint8Array>, existing?: number[]) {
  const written: Uint8Array[] = [];
  const closedPerDocument: number[] = [];
  return {
    written,
    closedPerDocument,
    getEntity: vi.fn(async () => ({ id: 42 })),
    getMessages: vi.fn(async (_entity: unknown, params: { ids: number[] }) =>
      params.ids.filter((id) => !existing || existing.includes(id)).map((id) => ({ id }))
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
        const data = bytes[message.id];
        if (!data) throw new Error("no such message");
        await params.outputFile.write(data);
        written.push(data);
        // the library closes its target after every document
        await params.outputFile.close();
        closedPerDocument.push(message.id);
        return undefined;
      }
    ),
    disconnect: vi.fn(async () => undefined),
  };
}

describe("direct download", () => {
  beforeEach(() => {
    fetchPlan.mockReset();
    connect.mockReset();
    directChannel.mockReset();
    directChannel.mockResolvedValue({ chat_id: 42, invite_link: "https://t.me/+abc" });
  });

  it("reports that a file of the shared channel is not directly downloadable", async () => {
    const { ApiError } = await import("../api");
    fetchPlan.mockRejectedValue(new (ApiError as never as new (s: number, m: string) => Error)(409, "nope"));
    await expect(fetchDirectPlan("abc")).resolves.toBeNull();
    await expect(downloadDirectFile("abc")).resolves.toBeNull();
    expect(connect).not.toHaveBeenCalled();
  });

  it("pulls every part of the file straight out of telegram", async () => {
    const first = new Uint8Array([1, 2, 3]);
    const second = new Uint8Array([4, 5, 6]);
    fetchPlan.mockResolvedValue({
      file_id: "f1",
      name: "movie.bin",
      mime: "application/octet-stream",
      size: 6,
      sha256: null,
      chat_id: 42,
      parts: [
        { index: 0, message_id: 1000, size: 3 },
        { index: 1, message_id: 1001, size: 3 },
      ],
    });
    const client = makeClient({ 1000: first, 1001: second });
    connect.mockResolvedValue(client);

    const result = await downloadDirectFile("f1");
    expect(result).not.toBeNull();
    expect(result?.size).toBe(6);
    // the documents are fetched in the order of the catalogue
    expect(client.downloadMedia).toHaveBeenCalledTimes(2);
    expect((client.downloadMedia.mock.calls[0][0] as { id: number }).id).toBe(1000);
    expect((client.downloadMedia.mock.calls[1][0] as { id: number }).id).toBe(1001);
    expect(client.written.length).toBe(2);
    expect(client.disconnect).toHaveBeenCalled();
  });

  it("keeps the file open across the documents of a file", async () => {
    // three documents, exactly like a file that is split into parts
    const first = new Uint8Array([1, 2]);
    const second = new Uint8Array([3, 4]);
    const third = new Uint8Array([5, 6]);
    const client = makeClient({ 1000: first, 1001: second, 1002: third });

    // a sink that behaves like the browser sinks: the library closes it
    // after every document, the file is only finished at the very end
    const chunks: Uint8Array[] = [];
    let finished = false;
    const sink = {
      bytesWritten: 0,
      write: async (data: Uint8Array) => {
        chunks.push(data);
        sink.bytesWritten += data.length;
      },
      close: async () => {
        /* the library closes the target after every document */
      },
      finish: async () => {
        finished = true;
      },
      abort: async () => {
        chunks.length = 0;
      },
    };

    const plan = {
      file_id: "f1",
      name: "movie.bin",
      mime: "application/octet-stream",
      size: 6,
      sha256: null,
      chat_id: 42,
      parts: [
        { index: 0, message_id: 1000, size: 2 },
        { index: 1, message_id: 1001, size: 2 },
        { index: 2, message_id: 1002, size: 2 },
      ],
    };
    await downloadParts(client as never, {}, plan, sink as never);

    // every byte of every document arrived
    expect(chunks.length).toBe(3);
    expect(chunks.reduce((sum, chunk) => sum + chunk.length, 0)).toBe(6);
    expect(finished).toBe(true);
    expect(client.closedPerDocument.length).toBe(3);
  });

  it("fails when a document is missing in the channel", async () => {
    // telegram puts `undefined` into the list when a message does not exist
    fetchPlan.mockResolvedValue({
      file_id: "f1",
      name: "movie.bin",
      mime: "application/octet-stream",
      size: 6,
      sha256: null,
      chat_id: 42,
      parts: [{ index: 0, message_id: 1000, size: 3 }],
    });
    const client = makeClient({}, []);
    connect.mockResolvedValue(client);
    await expect(downloadDirectFile("f1")).rejects.toThrow(/missing/);
    expect(client.disconnect).toHaveBeenCalled();
  });

  it("verifies the checksum of a small file", async () => {
    const payload = new Uint8Array([9, 9, 9, 9]);
    // sha256 of the four bytes 09 09 09 09
    const digest = "8493100b11a2fe625bcf97fc313f83b580ba4fd2c016221009db93bfe184ee45";
    fetchPlan.mockResolvedValue({
      file_id: "f1",
      name: "x.bin",
      mime: "application/octet-stream",
      size: 4,
      sha256: digest,
      chat_id: 42,
      parts: [{ index: 0, message_id: 7, size: 4 }],
    });
    const client = makeClient({ 7: payload });
    connect.mockResolvedValue(client);
    const result = await downloadDirectFile("f1");
    expect(result?.verified).toBe(true);
    expect(result?.sha256).toBe(digest);
  });

  it("stops the transfer when the caller aborts", async () => {
    fetchPlan.mockResolvedValue({
      file_id: "f1",
      name: "movie.bin",
      mime: "application/octet-stream",
      size: 6,
      sha256: null,
      chat_id: 42,
      parts: [{ index: 0, message_id: 1000, size: 6 }],
    });
    const controller = new AbortController();
    const client = makeClient({ 1000: new Uint8Array([1, 2, 3]) });
    connect.mockResolvedValue(client);
    controller.abort();
    await expect(
      downloadDirectFile("f1", { signal: controller.signal })
    ).rejects.toThrow(/cancel/);
    expect(client.disconnect).toHaveBeenCalled();
  });

  it("rejects bytes that do not match the catalogue", async () => {
    const payload = new Uint8Array([9, 9, 9, 9]);
    fetchPlan.mockResolvedValue({
      file_id: "f1",
      name: "x.bin",
      mime: "application/octet-stream",
      size: 4,
      sha256: "0".repeat(64),
      chat_id: 42,
      parts: [{ index: 0, message_id: 7, size: 4 }],
    });
    const client = makeClient({ 7: payload });
    connect.mockResolvedValue(client);
    await expect(downloadDirectFile("f1")).rejects.toThrow(/checksum/);
  });
});
