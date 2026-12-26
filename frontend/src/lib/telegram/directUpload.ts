/**
 * Direct phone -> Telegram upload.
 *
 * The file bytes travel from the device straight into Telegram over MTProto
 * (WebSocket transport). The application server never sees them: it only
 * receives the metadata of the finished document and registers it in the
 * catalogue.
 *
 * The module is shared by the web app and by the end-to-end test in
 * `scripts/verify_direct_upload.ts`, so the tested code is the shipped code.
 */
import bigInteger from "big-integer";
import { Sha256 } from "../sha256";

/**
 * The Telegram library is loaded on demand - it is only needed when the
 * direct upload mode is used and would otherwise triple the size of the app.
 */
async function telegramApi(): Promise<typeof import("teleproto").Api> {
  const module = await import("teleproto");
  return module.Api;
}

/** MTProto upload part size (Telegram requires 512 KiB multiples). */
export const PART_BLOCK = 512 * 1024;
/** Telegram verifies the MD5 of every file that is not bigger than 10 MiB. */
export const SMALL_FILE_LIMIT = 10 * 1024 * 1024;

export interface DirectUploadTarget {
  /** Channel id (the peer the document is posted into). */
  chatId: number;
  /** Access hash of the channel - only known to a member of the channel. */
  accessHash?: string;
  /** Invite link of the channel (used when the access hash is unknown). */
  inviteLink?: string;
}

export interface DirectUploadOptions {
  /** The file to upload (a browser `File` or a `Blob` with a name). */
  file: Blob;
  /** File name that is stored with the document. */
  name: string;
  /** Caption of the document (the recovery metadata of SkyVault). */
  caption: string;
  /** Where the document is posted. */
  target: DirectUploadTarget;
  /** SHA-256 of the file - computed in a separate pass when it is unknown. */
  sha256?: string;
  /** Called with the number of bytes that Telegram accepted. */
  onProgress?: (loaded: number, total: number) => void;
  /** Aborts the transfer. */
  signal?: AbortSignal;
  /** Number of parts that are uploaded in parallel. */
  workers?: number;
}

export interface DirectUploadResult {
  /** Id of the message that carries the document. */
  messageId: number;
  /** Size of the document as Telegram stored it. */
  size: number;
  /** SHA-256 of the uploaded bytes (computed while uploading). */
  sha256: string;
  /** Number of MTProto parts that were sent. */
  parts: number;
}

/** Minimal shape of the Telegram client that this module needs. */
export interface DirectClient {
  invoke<T>(request: unknown): Promise<T>;
  /** The telegram library takes the file inside the parameter object. */
  sendFile(
    peer: unknown,
    params: Record<string, unknown>
  ): Promise<{ id: number }>;
  getEntity(peer: unknown): Promise<unknown>;
}

/**
 * The Telegram library only accepts real buffers for binary fields - in the
 * browser that is the `buffer` polyfill, on the server the node builtin. The
 * module is loaded on demand so the polyfill stays out of the main bundle.
 *
 * The concrete type of the buffer differs between the browser polyfill and
 * the node builtin, and the telegram types describe the node one. The bytes
 * are identical either way, so the buffer is widened where it is handed to
 * the library.
 */
type BufferLike = { from(data: Uint8Array): Uint8Array } & Record<string, unknown>;
type BufferModule = { Buffer: BufferLike };

let bufferModule: Promise<BufferModule> | null = null;

function telegramBuffer(): Promise<BufferModule> {
  if (!bufferModule) {
    bufferModule = import("buffer").then(
      (module) => module as unknown as BufferModule
    );
  }
  return bufferModule;
}

function randomLong() {
  // Telegram uses a random 64 bit id for an upload.
  let out = bigInteger.zero;
  for (let i = 0; i < 8; i += 1) {
    out = out.shiftLeft(8).or(bigInteger(Math.floor(Math.random() * 256)));
  }
  // keep the id positive and inside the signed 64 bit range
  return out.and(bigInteger("9223372036854775807"));
}

/** Resolve the channel the document is posted into. */
export async function resolveTarget(client: DirectClient, target: DirectUploadTarget): Promise<unknown> {
  if (target.inviteLink) {
    const joined = await client.getEntity(target.inviteLink);
    return joined;
  }
  if (target.accessHash) {
    const Api = await telegramApi();
    return new Api.InputPeerChannel({
      channelId: bigInteger(target.chatId),
      accessHash: bigInteger(target.accessHash),
    });
  }
  return client.getEntity(target.chatId);
}

/**
 * Upload a file straight into Telegram.
 *
 * The file is read in 512 KiB parts (the size Telegram expects) and every
 * part is sent with `upload.saveBigFilePart`, so the device never holds more
 * than a few hundred kilobytes of the file - no matter how big it is.
 */
export async function uploadDirect(
  client: DirectClient,
  options: DirectUploadOptions
): Promise<DirectUploadResult> {
  const { file, name, caption, target, onProgress, signal, workers = 4 } = options;
  const Api = await telegramApi();
  const { Buffer } = await telegramBuffer();
  const size = file.size;
  const partCount = Math.max(1, Math.ceil(size / PART_BLOCK));
  const fileId = randomLong();
  const peer = await resolveTarget(client, target);

  let uploaded = 0;
  let next = 0;
  const failures: unknown[] = [];

  const worker = async (): Promise<void> => {
    for (;;) {
      if (signal?.aborted) throw new Error("upload aborted");
      const index = next;
      next += 1;
      if (index >= partCount) return;
      const start = index * PART_BLOCK;
      const slice = file.slice(start, Math.min(size, start + PART_BLOCK));
      const bytes = Buffer.from(new Uint8Array(await slice.arrayBuffer()));
      // the library wants a node buffer, the bytes are the same either way
      const buffer = bytes as unknown as ConstructorParameters<
        typeof Api.upload.SaveFilePart
      >[0]["bytes"];
      if (size <= SMALL_FILE_LIMIT) {
        await client.invoke(
          new Api.upload.SaveFilePart({ fileId, filePart: index, bytes: buffer })
        );
      } else {
        await client.invoke(
          new Api.upload.SaveBigFilePart({
            fileId,
            filePart: index,
            fileTotalParts: partCount,
            bytes: buffer,
          })
        );
      }
      uploaded += bytes.length;
      onProgress?.(uploaded, size);
    }
  };

  const pool = Array.from({ length: Math.max(1, Math.min(workers, partCount)) }, () =>
    worker().catch((error) => {
      failures.push(error);
    })
  );
  await Promise.all(pool);
  if (failures.length) throw failures[0];

  const input =
    size <= SMALL_FILE_LIMIT
      ? new Api.InputFile({
          id: fileId,
          parts: partCount,
          name,
          md5Checksum: toHex(await md5OfFile(file)),
        })
      : new Api.InputFileBig({ id: fileId, parts: partCount, name });

  const message = await client.sendFile(peer, {
    file: input,
    caption,
    forceDocument: true,
    attributes: [new Api.DocumentAttributeFilename({ fileName: name })],
    // the document is a private archive entry - never notify anybody
    silent: true,
  });

  return {
    messageId: Number(message.id),
    size,
    sha256: options.sha256 ?? (await sha256OfBlob(file)),
    parts: partCount,
  };
}

/** SHA-256 of a blob, computed in a bounded sequential pass. */
export async function sha256OfBlob(file: Blob): Promise<string> {
  const hash = new Sha256();
  const chunk = 4 * 1024 * 1024;
  let offset = 0;
  while (offset < file.size) {
    const slice = file.slice(offset, Math.min(offset + chunk, file.size));
    hash.update(new Uint8Array(await slice.arrayBuffer()));
    offset += chunk;
  }
  return hash.hex();
}

function toHex(bytes: Uint8Array): string {
  return Array.from(bytes)
    .map((byte) => byte.toString(16).padStart(2, "0"))
    .join("");
}

/** MD5 of a (small) file - Telegram verifies it for files <= 10 MiB. */
export async function md5OfFile(file: Blob): Promise<Uint8Array> {
  const buffer = new Uint8Array(await file.arrayBuffer());
  // A tiny, dependency free MD5 (RFC 1321) - the browser has no MD5 API.
  return md5(buffer);
}

/* ------------------------------------------------------------------ MD5 */

function md5(input: Uint8Array): Uint8Array {
  const s = [
    7, 12, 17, 22, 7, 12, 17, 22, 7, 12, 17, 22, 7, 12, 17, 22,
    5, 9, 14, 20, 5, 9, 14, 20, 5, 9, 14, 20, 5, 9, 14, 20,
    4, 11, 16, 23, 4, 11, 16, 23, 4, 11, 16, 23, 4, 11, 16, 23,
    6, 10, 15, 21, 6, 10, 15, 21, 6, 10, 15, 21, 6, 10, 15, 21,
  ];
  const k = new Uint32Array(64);
  for (let i = 0; i < 64; i += 1) {
    k[i] = Math.floor(Math.abs(Math.sin(i + 1)) * 4294967296);
  }
  let a0 = 0x67452301;
  let b0 = 0xefcdab89;
  let c0 = 0x98badcfe;
  let d0 = 0x10325476;
  const original = input.length;
  const padded = new Uint8Array((((original + 8) >> 6) + 1) * 64);
  padded.set(input);
  padded[original] = 0x80;
  const view = new DataView(padded.buffer);
  const bits = original * 8;
  view.setUint32(padded.length - 8, bits >>> 0, true);
  view.setUint32(padded.length - 4, Math.floor(bits / 4294967296), true);
  const rotl = (x: number, c: number): number => ((x << c) | (x >>> (32 - c))) >>> 0;
  for (let offset = 0; offset < padded.length; offset += 64) {
    const m = new Uint32Array(16);
    for (let i = 0; i < 16; i += 1) m[i] = view.getUint32(offset + i * 4, true);
    let a = a0;
    let b = b0;
    let c = c0;
    let d = d0;
    for (let i = 0; i < 64; i += 1) {
      let f: number;
      let g: number;
      if (i < 16) {
        f = (b & c) | (~b & d);
        g = i;
      } else if (i < 32) {
        f = (d & b) | (~d & c);
        g = (5 * i + 1) % 16;
      } else if (i < 48) {
        f = b ^ c ^ d;
        g = (3 * i + 5) % 16;
      } else {
        f = c ^ (b | ~d);
        g = (7 * i) % 16;
      }
      f = (f + a + k[i] + m[g]) >>> 0;
      a = d;
      d = c;
      c = b;
      b = (b + rotl(f, s[i])) >>> 0;
    }
    a0 = (a0 + a) >>> 0;
    b0 = (b0 + b) >>> 0;
    c0 = (c0 + c) >>> 0;
    d0 = (d0 + d) >>> 0;
  }
  const out = new Uint8Array(16);
  const outView = new DataView(out.buffer);
  outView.setUint32(0, a0, true);
  outView.setUint32(4, b0, true);
  outView.setUint32(8, c0, true);
  outView.setUint32(12, d0, true);
  return out;
}
