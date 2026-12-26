import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Loader2, LogOut } from "lucide-react";
import { api } from "../lib/api";
import { formatBytes } from "../lib/format";
import { useStore } from "../store";
import TelegramConnect from "../components/TelegramConnect";

export default function Settings() {
  const { user, setUser, toast, logout, prefs, setPref } = useStore();
  const navigate = useNavigate();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [busy, setBusy] = useState(false);

  const changePassword = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      const updated = await api<typeof user>("/auth/me", {
        method: "PATCH",
        body: { current_password: current, new_password: next },
      });
      setUser(updated);
      toast("success", "Password changed");
      setCurrent("");
      setNext("");
    } catch (err) {
      toast("error", err instanceof Error ? err.message : "Change failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mx-auto max-w-2xl px-4 py-6">
      <h1 className="text-xl font-bold">Settings</h1>

      <TelegramConnect />

      <div className="card mt-4 p-5">
        <h2 className="font-semibold">Account</h2>
        <dl className="mt-3 space-y-2 text-sm">
          <div className="flex justify-between">
            <dt className="text-slate-500">Email</dt>
            <dd className="font-medium">{user?.email}</dd>
          </div>
          <div className="flex justify-between">
            <dt className="text-slate-500">Display name</dt>
            <dd className="font-medium">{user?.name || "—"}</dd>
          </div>
          <div className="flex justify-between">
            <dt className="text-slate-500">Storage used</dt>
            <dd className="font-medium">{formatBytes(user?.used_bytes || 0)} (unlimited total)</dd>
          </div>
          <div className="flex justify-between">
            <dt className="text-slate-500">Role</dt>
            <dd className="font-medium">{user?.is_admin ? "Administrator" : "Member"}</dd>
          </div>
        </dl>
        <button
          className="btn-ghost mt-4 text-red-600 dark:text-red-400"
          onClick={() => {
            logout();
            navigate("/login");
          }}
        >
          <LogOut size={15} /> Sign out
        </button>
      </div>

      <div className="card mt-4 p-5">
        <h2 className="font-semibold">Change password</h2>
        <form onSubmit={changePassword} className="mt-3 space-y-3">
          <input
            className="input"
            type="password"
            autoComplete="current-password"
            placeholder="Current password"
            value={current}
            onChange={(e) => setCurrent(e.target.value)}
            required
          />
          <input
            className="input"
            type="password"
            autoComplete="new-password"
            placeholder="New password (min 8 chars)"
            minLength={8}
            value={next}
            onChange={(e) => setNext(e.target.value)}
            required
          />
          <button className="btn-primary" disabled={busy}>
            {busy && <Loader2 size={15} className="animate-spin" />} Update password
          </button>
        </form>
      </div>

      <div className="card mt-4 p-5">
        <h2 className="font-semibold">Appearance</h2>
        <label className="mt-3 flex items-center justify-between text-sm">
          <span>Dark mode</span>
          <input
            type="checkbox"
            className="h-4 w-4"
            checked={prefs.dark}
            onChange={(e) => setPref("dark", e.target.checked)}
          />
        </label>
      </div>

      <div className="card mt-4 p-5 text-sm text-slate-500">
        <h2 className="font-semibold text-slate-900 dark:text-slate-100">About SkyVault</h2>
        <p className="mt-2">
          Multi-user cloud storage on top of a private Telegram channel. Files are streamed
          server-side into encrypted MTProto storage, automatically split into chunks, and
          re-assembled transparently on download.
        </p>
        <ul className="mt-3 list-disc space-y-1 pl-5">
          <li>Uploads stream directly — your device never stores a full copy</li>
          <li>Files up to 20 GB per upload (chunked under the hood)</li>
          <li>Single-use signed download tickets, share links with expiry &amp; passwords</li>
          <li>sha256 integrity verification for every file</li>
        </ul>
      </div>
    </div>
  );
}
