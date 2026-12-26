/**
 * End-to-end proof of the direct phone -> Telegram upload.
 *
 * The script talks MTProto to Telegram itself (WebSocket transport, exactly
 * like the browser does) and uploads a file straight into a channel. The
 * application server is NOT started and never sees a single byte of the file
 * - which is the whole point of the "direct" upload mode.
 *
 * Environment:
 *   TELEGRAM_API_ID, TELEGRAM_API_HASH, TELEGRAM_SESSION, TELEGRAM_CHANNEL_ID
 *
 * The channel is resolved by the session's own account. To keep the test
 * independent of the production channel, a temporary channel is created and
 * removed again.
 */
import { Api, Logger, TelegramClient, WebSocketTransport } from "teleproto";
import { LogLevel } from "teleproto/extensions/Logger";
import { StringSession } from "teleproto/sessions";
import { randomBytes } from "node:crypto";
import bigInteger from "big-integer";
import { uploadDirect } from "../frontend/src/lib/telegram/directUpload";

const apiId = Number(process.env.TELEGRAM_API_ID ?? 0);
const apiHash = process.env.TELEGRAM_API_HASH ?? "";
const session = process.env.TELEGRAM_SESSION ?? "";
const channelId = Number(process.env.TELEGRAM_CHANNEL_ID ?? 0);

if (!apiId || !apiHash || !session) {
  console.error("missing TELEGRAM_API_ID / TELEGRAM_API_HASH / TELEGRAM_SESSION");
  process.exit(2);
}

function fail(message: string): never {
  console.error(`FAIL  ${message}`);
  // the annotation shows up in the GitHub UI even when the log is truncated
  console.error(`::error title=Direct upload failed::${message.replace(/\n/g, " | ").slice(0, 900)}`);
  process.exit(1);
}

async function main(): Promise<void> {
  const timer = setTimeout(() => {
    fail("timed out after 150 seconds");
  }, 150_000);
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
  console.log(`node ${process.version}, websocket available: ${typeof WebSocket !== "undefined"}`);
  console.log("expected websocket endpoint: wss://venus.web.telegram.org:443/apiws");
  await client.connect();
  clearTimeout(timer);

  // A private channel that only exists for this test.
  const title = `skyvault-direct-test-${Date.now()}`;
  const created = (await client.invoke(
    new Api.channels.CreateChannel({ title, megagroup: false, about: "direct upload test" })
  )) as { chats?: Api.Channel[] };
  const channel = created.chats?.[0];
  if (!channel || !("id" in channel)) fail("could not create the test channel");
  console.log(`created test channel ${channel.id}`);

  const payload = randomBytes(5 * 1024 * 1024 + 4321);
  const caption = JSON.stringify({ v: 1, f: "direct-test", nm: "direct.bin" });

  const started = Date.now();
  let lastLoaded = 0;
  const result = await uploadDirect(client as never, {
    file: new Blob([payload]),
    name: "direct-upload-test.bin",
    caption,
    target: { chatId: Number(channel.id), accessHash: String(channel.accessHash) },
    onProgress: (loaded) => {
      if (loaded - lastLoaded >= 1024 * 1024) {
        lastLoaded = loaded;
        process.stdout.write(`  ${Math.round((loaded / payload.length) * 100)}%\n`);
      }
    },
  });
  const seconds = (Date.now() - started) / 1000;
  console.log(
    `uploaded ${payload.length} bytes in ${seconds.toFixed(1)}s ` +
      `(${result.parts} parts, message ${result.messageId})`
  );

  // Read the document back from Telegram and compare the bytes.
  const messages = (await client.invoke(
    new Api.channels.GetMessages({
      channel: new Api.InputPeerChannel({
        channelId: bigInteger(String(channel.id)),
        accessHash: bigInteger(String(channel.accessHash)),
      }),
      // the library accepts the plain message id here
      id: [result.messageId] as unknown as Api.TypeInputMessage[],
    })
  )) as { messages?: Api.Message[] };
  const message = messages?.messages?.[0];
  const document = message?.document as Api.Document | undefined;
  if (!document) fail("the uploaded document was not found in the channel");
  if (Number(document.size) !== payload.length) {
    fail(`size mismatch: telegram stored ${document.size}, expected ${payload.length}`);
  }
  console.log(`PASS  telegram stored the document (${document.size} bytes)`);

  const buffer = await client.downloadMedia(message as never, { progressCallback: () => {} });
  const bytes = Buffer.from(buffer as Uint8Array);
  if (!bytes.equals(payload)) fail("the downloaded bytes differ from the uploaded bytes");
  console.log("PASS  the bytes that came back from telegram are identical");

  // Clean up: remove the document and the temporary channel.
  await client.invoke(
    new Api.channels.DeleteMessages({
      channel: new Api.InputChannel({
        channelId: bigInteger(String(channel.id)),
        accessHash: bigInteger(String(channel.accessHash)),
      }),
      id: [result.messageId],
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
  console.error(`::error title=Direct upload crashed::${message.replace(/\n/g, " | ").slice(0, 900)}`);
  process.exit(1);
});
