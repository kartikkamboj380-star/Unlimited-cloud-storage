/**
 * The Telegram session of the *user's own* account.
 *
 * The login is brokered by the application server (the Telegram API
 * credentials never leave it); the resulting session is kept in the browser
 * and used to talk MTProto to Telegram directly - the file bytes never pass
 * through the server.
 */
import { api } from "../api";

const SESSION_KEY = "skyvault.telegram.session";
const PHONE_KEY = "skyvault.telegram.phone";
const API_KEY = "skyvault.telegram.api";

export interface DirectChannel {
  chat_id: number;
  invite_link: string;
  title: string;
}

export interface TelegramCredentials {
  session: string;
  api_id: number;
  api_hash: string;
}

function read(key: string): string {
  try {
    return window.localStorage.getItem(key) ?? "";
  } catch {
    return "";
  }
}

function write(key: string, value: string): void {
  try {
    window.localStorage.setItem(key, value);
  } catch {
    /* private mode - the session is simply not remembered */
  }
}

export function storedSession(): string {
  return read(SESSION_KEY);
}

export function storedPhone(): string {
  return read(PHONE_KEY);
}

export function hasDirectSession(): boolean {
  return storedSession().length > 0;
}

/** The direct mode is active as soon as the account is connected. */
export function directEnabled(): boolean {
  return hasDirectSession();
}

export function storeCredentials(credentials: TelegramCredentials, phone: string): void {
  write(SESSION_KEY, credentials.session);
  write(PHONE_KEY, phone);
  write(API_KEY, JSON.stringify({ api_id: credentials.api_id, api_hash: credentials.api_hash }));
}

export function clearSession(): void {
  try {
    window.localStorage.removeItem(SESSION_KEY);
    window.localStorage.removeItem(PHONE_KEY);
    window.localStorage.removeItem(API_KEY);
  } catch {
    /* ignore */
  }
}

/** Ask the server to send a Telegram login code to the phone number. */
export async function requestLoginCode(phone: string): Promise<string> {
  const result = await api<{ phone_code_hash: string }>("/uploads/direct/auth/code", {
    method: "POST",
    body: { phone },
  });
  return result.phone_code_hash;
}

/** Finish the login and remember the session of the account. */
export async function completeLogin(
  phone: string,
  code: string,
  phoneCodeHash: string,
  password?: string
): Promise<void> {
  const result = await api<TelegramCredentials>("/uploads/direct/auth/signin", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      phone,
      code,
      phone_code_hash: phoneCodeHash,
      password: password || undefined,
    }),
  });
  storeCredentials(result, phone);
}

/** The private channel of the account (created on demand). */
export async function directChannel(): Promise<DirectChannel> {
  return api<DirectChannel>("/uploads/direct/channel");
}

/** Connect to Telegram with the stored session (WebSocket transport). */
export async function connectTelegram(): Promise<import("teleproto").TelegramClient> {
  const [{ TelegramClient, WebSocketTransport }, { StringSession }] = await Promise.all([
    import("teleproto"),
    import("teleproto/sessions"),
  ]);
  const session = storedSession();
  if (!session) throw new Error("no Telegram session - connect your account first");
  let api: { api_id: number; api_hash: string } = { api_id: 0, api_hash: "" };
  try {
    api = JSON.parse(read(API_KEY) || "{}");
  } catch {
    /* the credentials are missing - the client cannot connect */
  }
  if (!api.api_id || !api.api_hash) {
    throw new Error("the Telegram credentials are missing - connect your account again");
  }
  const client = new TelegramClient(
    new StringSession(session),
    Number(api.api_id),
    String(api.api_hash),
    { transport: new WebSocketTransport() as never }
  );
  await client.connect();
  return client;
}
