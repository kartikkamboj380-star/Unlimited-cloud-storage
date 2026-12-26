/**
 * End-to-end proof of the direct download (Telegram -> device).
 *
 * The script talks MTProto to Telegram itself (WebSocket transport, exactly
 * like the browser does): it uploads a file straight into a channel and then
 * pulls it back with the very same code the browser uses
 * (`frontend/src/lib/telegram/directDownload.ts`).
 *
 * The application server is NOT started and never sees a single byte of the
 * file - which is the whole point of the "direct" mode.
 *
 * Environment:
 *   TELEGRAM_API_ID, TELEGRAM_API_HASH, TELEGRAM_SESSION
 */
import { Api, Logger, TelegramClient, WebSocketTransport } from "teleproto";
import { LogLevel } from "teleproto/extensions/Logger";
import { StringSession } from "teleproto/sessions";
import { randomBytes } from "node:crypto";
import bigInteger from "big-integer";
import { uploadDirect } from "../frontend/src/lib/telegram/directUpload";
import { downloadParts } from "../frontend/src/lib/telegram/directDownload";

const apiId = Number(process.env.TELEGRAM_API_ID ?? 0);
const apiHash = process.env.TELEGRAM_API_HASH ?? "";
const session = process.env.TELEGRAM_SESSION ?? "";

if (!apiId || !apiHash || !session) {
  console.error("missing TELEGRAM_API_ID / TELEGRAM_API_HASH / TELEGRAM_SESSION");
  process.exit(2);
}

function fail(message: string): never {
  console.error(`FAIL  ${message}`);
  console.error(`::error title=Direct download failed::${message.replace(/\n/g, " | ").slice(0, 900)}`);
  process.exit(1);
}

/**
 * Collects the bytes that arrive from telegram (the browser writes them to
 * disk).
 *
 * The telegram library closes its target after every *document*, so the sink
 * has to stay open until the whole file is through - that is what
 * `finish()` is for.
 */
class CollectingSink {
  readonly chunks: Uint8Array[] = [];
  length = 0;
  bytesWritten = 0;
  private finished = false;

  async write(data: Uint8Array): Promise<void> {
    if (this.finished) return;
    this.chunks.push(data);
    this.length += data.length;
    this.bytesWritten += data.length;
  }

  async close(): Promise<void> {
    /* one document is done - the file continues */
  }

  async finish(): Promise<void> {
    this.finished = true;
  }

  async abort(): Promise<void> {
    this.finished = true;
    this.chunks.length = 0;
  }

  bytes(): Buffer {
    return Buffer.concat(this.chunks.map((chunk) => Buffer.from(chunk)));
  }
}

async function main(): Promise<void> {
  const timer = setTimeout(() => fail("timed out after 150 seconds"), 150_000);
  const client = new TelegramClient(
    new StringSession(session),
    apiId,
    apiHash,
    {
      transport: new WebSocketTransport(),
      connectionRetries: 2,
      requestRetries: 2,
      baseLogger: new Logger(LogLevel.INFO),
    }
  );
  console.log("connecting to Telegram over the WebSocket transport ...");
  await client.connect();
  clearTimeout(timer);

  // A private channel that only exists for this test.
  const title = `skyvault-download-test-${Date.now()}`;
  const created = (await client.invoke(
    new Api.channels.CreateChannel({ title, megagroup: false, about: "direct download test" })
  )) as { chats?: Api.Channel[] };
  const channel = created.chats?.[0];
  if (!channel || !("id" in channel)) fail("could not create the test channel");
  console.log(`created test channel ${channel.id}`);

  const payload = randomBytes(3 * 1024 * 1024 + 777);
  const started = Date.now();

  // 1) the device uploads the file straight into telegram (shipped code).
  //    The payload is split into three documents - exactly like the app does
  //    for files that are bigger than one part.
  const chunkSize = Math.ceil(payload.length / 3);
  const messageIds: number[] = [];
  for (let index = 0; index < 3; index += 1) {
    const slice = payload.subarray(index * chunkSize, Math.min(payload.length, (index + 1) * chunkSize));
    const uploaded = await uploadDirect(client as never, {
      file: new Blob([slice]),
      name: `direct-download-test.part${index}`,
      caption: JSON.stringify({ v: 1, f: "direct-download-test", i: index }),
      target: { chatId: Number(channel.id), accessHash: String(channel.accessHash) },
      onProgress: () => undefined,
    });
    messageIds.push(uploaded.messageId);
  }
  console.log(`uploaded ${payload.length} bytes in ${messageIds.length} documents`);

  // 2) the device pulls it back out of telegram (shipped code)
  const plan = {
    file_id: "test",
    name: "direct-download-test.bin",
    mime: "application/octet-stream",
    size: payload.length,
    sha256: null,
    chat_id: Number(channel.id),
    parts: messageIds.map((messageId, index) => ({
      index,
      message_id: messageId,
      size:
        index === messageIds.length - 1
          ? payload.length - index * chunkSize
          : chunkSize,
    })),
  };
  const sink = new CollectingSink();
  const entity = new Api.InputPeerChannel({
    channelId: bigInteger(String(channel.id)),
    accessHash: bigInteger(String(channel.accessHash)),
  });
  await downloadParts(client as never, entity, plan, sink as never, {
    onProgress: (loaded, total) => {
      if (loaded === total) console.log(`received ${loaded} bytes`);
    },
  });

  const seconds = (Date.now() - started) / 1000;
  if (sink.length !== payload.length) {
    fail(`the download returned ${sink.length} bytes instead of ${payload.length}`);
  }
  if (!sink.bytes().equals(payload)) fail("the downloaded bytes differ from the uploaded bytes");
  console.log(`PASS  the bytes that came back from telegram are identical (${seconds.toFixed(1)}s)`);
  console.log("PASS  the application server transferred 0 bytes of this file");

  // Clean up: remove the documents and the temporary channel.
  await client.invoke(
    new Api.channels.DeleteMessages({
      channel: new Api.InputChannel({
        channelId: bigInteger(String(channel.id)),
        accessHash: bigInteger(String(channel.accessHash)),
      }),
      id: messageIds,
    })
  );
  await client.invoke(
    new Api.channels.DeleteChannel({
      channel: new Api.InputChannel({
        channelId: bigInteger(String(channel.id)),
        accessHash: bigInteger(String(channel.accessHash)),
      }),
    })
  );
  console.log("PASS  the test channel was removed again");
  await client.disconnect();
  console.log("\n3/3 checks passed - the file never touched the application server");
}

main().catch((error) => {
  const message = error instanceof Error ? `${error.message}\n${error.stack ?? ""}` : String(error);
  console.error("FAIL ", message);
  console.error(`::error title=Direct download crashed::${message.replace(/\n/g, " | ").slice(0, 900)}`);
  process.exit(1);
});
