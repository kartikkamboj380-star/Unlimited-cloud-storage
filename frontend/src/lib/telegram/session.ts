/**
 * The Telegram session of the *user's own* account.
 *
 * The login is brokered by the application server (the Telegram API
 * credentials never leave it); the resulting session is kept in the browser
 * and used to talk MTProto to Telegram directly - the file bytes never pass
 * through the server.
 *
 * **The session is a credential.** It is as good as the password of the
 * Telegram account, so it is only kept in the `sessionStorage` of the tab
 * (a reload keeps it, closing the tab throws it away). The user can ask
 * explicitly for the device to remember it - then it lives in the
 * `localStorage` of the browser until the account is disconnected.
 */
import { api } from "../api";

const SESSION_KEY = "skyvault.telegram.session";
const PHONE_KEY = "skyvault.telegram.phone";
const API_KEY = "skyvault.telegram.api";
const REMEMBER_KEY = "skyvault.telegram.remember";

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

/** The storage of the tab - the session lives here by default. */
function tabStorage(): Storage | null {
  try {
    return window.sessionStorage ?? null;
  } catch {
    return null;
  }
}

/** The storage of the browser - only used when the user asked for it. */
function deviceStorage(): Storage | null {
  try {
    return window.localStorage ?? null;
  } catch {
    return null;
  }
}

function read(key: string): string {
  const tab = tabStorage();
  if (tab) {
    try {
      const value = tab.getItem(key);
      if (value) return value;
    } catch {
      /* fall through to the device storage */
    }
  }
  if (rememberOnDevice()) {
    const device = deviceStorage();
    if (device) {
      try {
        return device.getItem(key) ?? "";
      } catch {
        return "";
      }
    }
  }
  return "";
}

function write(key: string, value: string): void {
  const tab = tabStorage();
  try {
    tab?.setItem(key, value);
  } catch {
    /* private mode - the session is simply not remembered */
  }
  if (rememberOnDevice()) {
    const device = deviceStorage();
    try {
      device?.setItem(key, value);
    } catch {
      /* the device storage is blocked or full */
    }
  }
}

/** True when the device is allowed to remember the session. */
export function rememberOnDevice(): boolean {
  const device = deviceStorage();
  if (!device) return false;
  try {
    return device.getItem(REMEMBER_KEY) === "1";
  } catch {
    return false;
  }
}

/** Let the device remember the session (or forget it again). */
export function setRememberOnDevice(remember: boolean): void {
  const device = deviceStorage();
  const tab = tabStorage();
  try {
    if (remember) {
      device?.setItem(REMEMBER_KEY, "1");
      // move the session of the tab into the device storage
      for (const key of [SESSION_KEY, PHONE_KEY, API_KEY]) {
        const value = tab?.getItem(key);
        if (value) device?.setItem(key, value);
      }
    } else {
      device?.removeItem(REMEMBER_KEY);
      for (const key of [SESSION_KEY, PHONE_KEY, API_KEY]) {
        device?.removeItem(key);
      }
    }
  } catch {
    /* the storage is blocked - the session stays in the tab */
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
  try {
    window.sessionStorage.removeItem(SESSION_KEY);
    window.sessionStorage.removeItem(PHONE_KEY);
    window.sessionStorage.removeItem(API_KEY);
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
    { transport: new WebSocketTransport() }
  );
  await client.connect();
  return client;
}
