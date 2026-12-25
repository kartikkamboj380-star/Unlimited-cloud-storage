import { create } from "zustand";
import { api, clearToken, getToken, setToken } from "./lib/api";
import type { User } from "./lib/types";

export interface Toast {
  id: number;
  kind: "success" | "error" | "info";
  message: string;
}

export interface UploadTask {
  id: number;
  name: string;
  size: number;
  loaded: number;
  status: "queued" | "hashing" | "uploading" | "done" | "error" | "deduped" | "cancelled";
  error?: string;
  startedAt: number;
  xhr?: XMLHttpRequest;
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

  bootstrap: () => Promise<void>;
  login: (email: string, password: string) => Promise<void>;
  register: (email: string, password: string, name: string) => Promise<void>;
  logout: () => void;
  setUser: (user: User | null) => void;

  setPref: <K extends keyof Prefs>(key: K, value: Prefs[K]) => void;
  setSearchQuery: (q: string) => void;
  bumpUsage: () => void;

  toast: (kind: Toast["kind"], message: string) => void;
  dismissToast: (id: number) => void;

  enqueueUploads: (items: Array<{ file: File; folderId: string | null }>) => void;
  cancelUpload: (id: number) => void;
  clearFinishedUploads: () => void;
  updateUpload: (id: number, patch: Partial<UploadTask>) => void;
}

let toastId = 0;
let uploadId = 0;
const MAX_CONCURRENT = 3;
// Client-side dedupe hashing buffers the file in memory; keep it modest.
const DEDUPE_MAX_BYTES = 64 * 1024 * 1024;

function loadPrefs(): Prefs {
  try {
    const raw = localStorage.getItem("sv_prefs");
    if (raw) return JSON.parse(raw) as Prefs;
  } catch {
    /* ignore */
  }
  return { view: "list", dark: false, sort: "updated", order: "desc" };
}

async function sha256OfFile(file: File, onProgress?: (loaded: number) => void): Promise<string> {
  const Crypto = window.crypto.subtle;
  const chunk = 4 * 1024 * 1024;
  let offset = 0;
  const digest: number[] = [];
  const algo = { name: "SHA-256" };
  // incremental digest is unsupported in WebCrypto; stream into buffers then hash at once
  const buffers: ArrayBuffer[] = [];
  while (offset < file.size) {
    const slice = file.slice(offset, Math.min(offset + chunk, file.size));
    const buf = await slice.arrayBuffer();
    buffers.push(buf);
    offset += chunk;
    onProgress?.(offset);
  }
  const all = new Uint8Array(file.size);
  let pos = 0;
  for (const b of buffers) {
    all.set(new Uint8Array(b), pos);
    pos += b.byteLength;
  }
  void digest;
  void algo;
  const hash = await Crypto.digest("SHA-256", all);
  return Array.from(new Uint8Array(hash))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

export const useStore = create<StoreState>((set, get) => ({
  user: null,
  authChecked: false,
  prefs: loadPrefs(),
  toasts: [],
  uploads: [],
  searchQuery: "",
  refreshUsage: 0,

  async bootstrap() {
    if (!getToken()) {
      set({ authChecked: true, user: null });
      return;
    }
    try {
      const user = await api<User>("/auth/me");
      set({ user, authChecked: true });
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
    // pair tasks with their files via closure capture
    tasks.forEach((task, i) => {
      void pump(task.id, items[i], set, get);
    });
  },

  cancelUpload(id) {
    const task = get().uploads.find((t) => t.id === id);
    if (task?.xhr) task.xhr.abort();
    get().updateUpload(id, { status: "cancelled" });
  },

  clearFinishedUploads() {
    set({ uploads: get().uploads.filter((t) => !["done", "error", "deduped", "cancelled"].includes(t.status)) });
  },

  updateUpload(id, patch) {
    set({ uploads: get().uploads.map((t) => (t.id === id ? { ...t, ...patch } : t)) });
  },
}));

async function pump(
  id: number,
  item: { file: File; folderId: string | null },
  set: (partial: Partial<StoreState>) => void,
  get: () => StoreState
) {
  const store = useStore;
  const update = (patch: Partial<UploadTask>) => store.getState().updateUpload(id, patch);
  try {
    const { file, folderId } = item;
    update({ status: "hashing" });
    let sha: string | null = null;
    if (file.size <= DEDUPE_MAX_BYTES) {
      try {
        sha = await sha256OfFile(file);
        const dup = await api<{ duplicate: boolean; file_name?: string }>("/files/dedupe", {
          method: "POST",
          body: { sha256: sha, size: file.size },
        });
        if (dup.duplicate) {
          update({ status: "deduped", loaded: file.size });
          store.getState().toast("info", `"${file.name}" is already in your vault — instant upload skipped`);
          store.getState().bumpUsage();
          return;
        }
      } catch {
        sha = null; // hashing failures must never block uploads
      }
    }
    update({ status: "uploading" });

    const params = new URLSearchParams({ name: file.name, size: String(file.size) });
    if (file.type) params.set("mime", file.type);
    if (folderId) params.set("folderId", folderId);
    if (sha) params.set("sha256", sha);

    const xhr = new XMLHttpRequest();
    update({ xhr });
    await new Promise<void>((resolve, reject) => {
      xhr.open("POST", `/api/files/upload?${params.toString()}`);
      const token = getToken();
      if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);
      xhr.upload.onprogress = (e) => {
        if (e.lengthComputable) update({ loaded: e.loaded });
      };
      xhr.onload = () => {
        if (xhr.status >= 200 && xhr.status < 300) {
          update({ status: "done", loaded: file.size });
          store.getState().bumpUsage();
          resolve();
        } else {
          let detail = `Upload failed (${xhr.status})`;
          try {
            const data = JSON.parse(xhr.responseText);
            if (data?.detail) detail = String(data.detail);
          } catch {
            /* ignore */
          }
          update({ status: "error", error: detail });
          reject(new Error(detail));
        }
      };
      xhr.onerror = () => {
        update({ status: "error", error: "Network error" });
        reject(new Error("Network error"));
      };
      xhr.onabort = () => {
        resolve();
      };
      xhr.send(file);
    });
  } catch {
    /* status already recorded */
  } finally {
    window.dispatchEvent(new CustomEvent("sv-upload-finished"));
  }
}
