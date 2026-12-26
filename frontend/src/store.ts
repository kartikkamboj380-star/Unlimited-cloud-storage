import { create } from "zustand";
import { api, clearToken, getToken, setToken } from "./lib/api";
import { abortUpload, listActiveUploads, uploadFile } from "./lib/upload";
import { directEnabled } from "./lib/telegram/session";
import { uploadDirectFile } from "./lib/telegram/directUploadFlow";
import { sha256OfFile } from "./lib/sha256";
import type { UploadState } from "./lib/upload";
import type { User } from "./lib/types";

export interface Toast {
  id: number;
  kind: "success" | "error" | "info";
  message: string;
}

export type UploadStatus =
  | "queued"
  | "hashing"
  | "uploading"
  | "paused"
  | "done"
  | "error"
  | "deduped"
  | "cancelled";

export interface UploadTask {
  id: number;
  name: string;
  size: number;
  loaded: number;
  status: UploadStatus;
  error?: string;
  startedAt: number;
  uploadId?: string;
  resumed?: boolean;
  detail?: string;
}

interface Prefs {
  view: "list" | "grid";
  dark: boolean;
  sort: string;
  order: "asc" | "desc";
}

interface StoreState {
  user: User | null;
  authChecked: boolean;
  prefs: Prefs;
  toasts: Toast[];
  uploads: UploadTask[];
  searchQuery: string;
  refreshUsage: number;
  interrupted: UploadState[];

  bootstrap: () => Promise<void>;
  login: (email: string, password: string) => Promise<void>;
  register: (email: string, password: string, name: string) => Promise<void>;
  socialLogin: (provider: "google" | "telegram", payload: Record<string, unknown>) => Promise<void>;
  logout: () => void;
  setUser: (user: User | null) => void;

  setPref: <K extends keyof Prefs>(key: K, value: Prefs[K]) => void;
  setSearchQuery: (q: string) => void;
  bumpUsage: () => void;
  refreshInterrupted: () => Promise<void>;
  dismissInterrupted: (uploadId: string) => Promise<void>;

  toast: (kind: Toast["kind"], message: string) => void;
  dismissToast: (id: number) => void;

  enqueueUploads: (items: Array<{ file: File; folderId: string | null }>) => void;
  cancelUpload: (id: number) => void;
  pauseUpload: (id: number) => void;
  resumeUpload: (id: number) => void;
  clearFinishedUploads: () => void;
  updateUpload: (id: number, patch: Partial<UploadTask>) => void;
}

let toastId = 0;
let uploadId = 0;
const MAX_CONCURRENT = 2;
// Client-side dedupe hashing is optional; keep it cheap on mobile devices.
const DEDUPE_MAX_BYTES = 64 * 1024 * 1024;

/** Runtime state that must not trigger re-renders. */
interface UploadRuntime {
  file: File;
  folderId: string | null;
  controller: AbortController;
}
const runtime = new Map<number, UploadRuntime>();

function loadPrefs(): Prefs {
  try {
    const raw = localStorage.getItem("sv_prefs");
    if (raw) return JSON.parse(raw) as Prefs;
  } catch {
    /* ignore */
  }
  return { view: "list", dark: false, sort: "updated", order: "desc" };
}

export const useStore = create<StoreState>((set, get) => ({
  user: null,
  authChecked: false,
  prefs: loadPrefs(),
  toasts: [],
  uploads: [],
  searchQuery: "",
  refreshUsage: 0,
  interrupted: [],

  async bootstrap() {
    if (!getToken()) {
      set({ authChecked: true, user: null });
      return;
    }
    try {
      const user = await api<User>("/auth/me");
      set({ user, authChecked: true });
      void get().refreshInterrupted();
    } catch {
      clearToken();
      set({ authChecked: true, user: null });
    }
  },

  async login(email, password) {
    const data = await api<{ token: string; user: User }>("/auth/login", {
      method: "POST",
      body: { email, password },
    });
    setToken(data.token);
    set({ user: data.user });
  },

  async register(email, password, name) {
    const data = await api<{ token: string; user: User }>("/auth/register", {
      method: "POST",
      body: { email, password, name },
    });
    setToken(data.token);
    set({ user: data.user });
  },

  async socialLogin(provider, payload) {
    const data = await api<{ token: string; user: User }>(`/auth/${provider}`, {
      method: "POST",
      body: payload,
    });
    setToken(data.token);
    set({ user: data.user });
    void get().refreshInterrupted();
  },

  logout() {
    clearToken();
    set({ user: null });
  },

  setUser(user) {
    set({ user });
  },

  setPref(key, value) {
    const prefs = { ...get().prefs, [key]: value };
    localStorage.setItem("sv_prefs", JSON.stringify(prefs));
    set({ prefs });
    if (key === "dark") {
      document.documentElement.classList.toggle("dark", prefs.dark);
    }
  },

  setSearchQuery(q) {
    set({ searchQuery: q });
  },

  bumpUsage() {
    set({ refreshUsage: get().refreshUsage + 1 });
  },

  async refreshInterrupted() {
    const sessions = await listActiveUploads();
    set({ interrupted: sessions });
  },

  async dismissInterrupted(uploadId: string) {
    await abortUpload(uploadId);
    set({ interrupted: get().interrupted.filter((s) => s.upload_id !== uploadId) });
  },

  toast(kind, message) {
    toastId += 1;
    const id = toastId;
    set({ toasts: [...get().toasts, { id, kind, message }] });
    setTimeout(() => get().dismissToast(id), kind === "error" ? 6000 : 3500);
  },

  dismissToast(id) {
    set({ toasts: get().toasts.filter((t) => t.id !== id) });
  },

  enqueueUploads(items) {
    const tasks: UploadTask[] = items.map((item) => {
      uploadId += 1;
      return {
        id: uploadId,
        name: item.file.name,
        size: item.file.size,
        loaded: 0,
        status: "queued",
        startedAt: Date.now(),
      };
    });
    set({ uploads: [...get().uploads, ...tasks] });
    tasks.forEach((task, i) => {
      void pump(task.id, items[i].file, items[i].folderId, null);
    });
  },

  cancelUpload(id) {
    const run = runtime.get(id);
    if (run) run.controller.abort();
    const task = get().uploads.find((t) => t.id === id);
    if (task?.uploadId) void abortUpload(task.uploadId);
    get().updateUpload(id, { status: "cancelled" });
  },

  pauseUpload(id) {
    const run = runtime.get(id);
    if (run) run.controller.abort();
    get().updateUpload(id, { status: "paused" });
  },

  resumeUpload(id) {
    const task = get().uploads.find((t) => t.id === id);
    const run = runtime.get(id);
    if (!task || !run) return;
    get().updateUpload(id, { status: "queued", error: undefined, loaded: 0 });
    void pump(id, run.file, run.folderId, task.uploadId ?? null);
  },

  clearFinishedUploads() {
    set({
      uploads: get().uploads.filter(
        (t) => !["done", "error", "deduped", "cancelled"].includes(t.status)
      ),
    });
  },

  updateUpload(id, patch) {
    set({ uploads: get().uploads.map((t) => (t.id === id ? { ...t, ...patch } : t)) });
  },
}));

/** Upload one file with the resumable protocol. */
async function pump(id: number, file: File, folderId: string | null, resumeUploadId: string | null) {
  const store = useStore;
  const update = (patch: Partial<UploadTask>) => store.getState().updateUpload(id, patch);
  const controller = new AbortController();
  const previous = runtime.get(id);
  runtime.set(id, { file, folderId, controller });
  if (previous) previous.controller.abort();

  try {
    let sha: string | null = null;
    if (file.size <= DEDUPE_MAX_BYTES) {
      update({ status: "hashing" });
      try {
        sha = await sha256OfFile(file);
        const dup = await api<{ duplicate: boolean; file_name?: string }>("/files/dedupe", {
          method: "POST",
          body: { sha256: sha, size: file.size },
        });
        if (dup.duplicate) {
          update({ status: "deduped", loaded: file.size });
          store.getState().toast("info", `"${file.name}" is already in your vault - instant upload skipped`);
          store.getState().bumpUsage();
          return;
        }
      } catch {
        sha = null; // hashing failures must never block uploads
      }
    }

    update({ status: "uploading" });
    // When the user connected their Telegram account the file travels
    // straight from the device into Telegram - the server never sees it.
    const direct = directEnabled();
    const result = direct
      ? await uploadDirectFile({
          file,
          folderId: folderId ?? undefined,
          sha256: sha ?? undefined,
          signal: controller.signal,
          onProgress: (loaded) => update({ loaded }),
        })
      : await uploadFile({
          file,
          folderId,
          sha256: sha,
          uploadId: resumeUploadId,
          signal: controller.signal,
          onProgress: (loaded) => update({ loaded }),
          onStatus: (detail) => update({ detail }),
        });
    update({
      status: "done",
      loaded: file.size,
      uploadId: result.uploadId,
      resumed: result.resumed,
      detail: undefined,
    });
    store.getState().bumpUsage();
    void store.getState().refreshInterrupted();
  } catch (err) {
    const message = err instanceof Error ? err.message : "Upload failed";
    const cancelled = controller.signal.aborted;
    update({
      status: cancelled ? "paused" : "error",
      error: cancelled ? undefined : message,
    });
    if (!cancelled) store.getState().toast("error", `${file.name}: ${message}`);
  } finally {
    window.dispatchEvent(new CustomEvent("sv-upload-finished"));
  }
}
