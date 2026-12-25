import React, { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { Download, Lock, ShieldAlert } from "lucide-react";
import { api } from "../lib/api";
import { fileKind, formatBytes } from "../lib/format";
import type { PublicShare } from "../lib/types";

export default function ShareView() {
  const { token } = useParams<{ token: string }>();
  const [meta, setMeta] = useState<PublicShare | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [password, setPassword] = useState("");
  const [pwNeeded, setPwNeeded] = useState(false);
  const [loading, setLoading] = useState(true);
  const [pwError, setPwError] = useState<string | null>(null);

  useEffect(() => {
    if (!token) {
      setError("Invalid share link");
      setLoading(false);
      return;
    }
    let active = true;
    api<PublicShare>(`/public/shares/${token}`)
      .then((data) => {
        if (!active) return;
        setMeta(data);
        setPwNeeded(data.has_password);
        setLoading(false);
      })
      .catch((e) => {
        if (!active) return;
        setError(e instanceof Error ? e.message : "Share not found");
        setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [token]);

  if (!token) {
    return (
      <Shell>
        <p className="text-red-500">Invalid share link</p>
      </Shell>
    );
  }

  const downloadHref = () => `/api/public/shares/${token}/download${pwNeeded && password ? `?password=${encodeURIComponent(password)}` : ""}`;

  const verifyPassword = async () => {
    setPwError(null);
    try {
      // POST to validate password; then use GET href for the native download
      const resp = await fetch(`/api/public/shares/${token}/download`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ password }),
      });
      if (resp.status === 403) {
        setPwError("Incorrect password");
        return;
      }
      if (!resp.ok) {
        setPwError("Download failed");
        return;
      }
      // stream to blob is wasteful for big files; instead navigate with the GET href
      window.location.href = downloadHref();
    } catch {
      setPwError("Download failed");
    }
  };

  const kind = meta ? fileKind(meta.mime) : "other";

  return (
    <Shell>
      {loading ? (
        <div className="flex justify-center py-8">
          <div className="h-7 w-7 animate-spin rounded-full border-2 border-brand-600 border-t-transparent" />
        </div>
      ) : error ? (
        <div className="flex flex-col items-center gap-3 py-6 text-center">
          <ShieldAlert size={44} className="text-red-400" />
          <p className="font-medium">{error}</p>
          <p className="text-sm text-slate-500">The link may have been revoked or expired.</p>
        </div>
      ) : meta ? (
        <div className="text-center">
          <div className="mx-auto flex h-16 w-16 items-center justify-center rounded-2xl bg-brand-50 text-3xl dark:bg-brand-900/40">
            {kind === "image" ? "🖼️" : kind === "video" ? "🎬" : kind === "audio" ? "🎵" : kind === "pdf" ? "📕" : "📦"}
          </div>
          <h1 className="mt-4 break-words text-lg font-semibold">{meta.name}</h1>
          <p className="mt-1 text-sm text-slate-500">
            {formatBytes(meta.size)} · shared via SkyVault
          </p>
          {meta.expires_at && (
            <p className="mt-1 text-xs text-slate-400">
              Expires {new Date(meta.expires_at).toLocaleString()}
            </p>
          )}

          {pwNeeded ? (
            <div className="mt-6 space-y-3">
              <div className="mx-auto flex max-w-xs items-center gap-2 rounded-lg border border-slate-300 px-3 dark:border-slate-700">
                <Lock size={16} className="text-slate-400" />
                <input
                  type="password"
                  className="w-full bg-transparent py-2 text-sm outline-none"
                  placeholder="Enter share password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") void verifyPassword();
                  }}
                />
              </div>
              {pwError && <p className="text-sm text-red-500">{pwError}</p>}
              <button className="btn-primary w-full" onClick={() => void verifyPassword()}>
                <Download size={16} /> Unlock &amp; download
              </button>
            </div>
          ) : (
            <a className="btn-primary mt-6 w-full" href={downloadHref()} download>
              <Download size={16} /> Download
            </a>
          )}
          <p className="mt-6 text-[11px] text-slate-400">
            Large files stream natively in your browser — no waiting page, no app install.
          </p>
        </div>
      ) : null}
    </Shell>
  );
}

function Shell({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex min-h-screen items-center justify-center bg-gradient-to-br from-brand-50 via-slate-50 to-brand-100 p-4 dark:from-slate-950 dark:via-slate-900 dark:to-brand-950">
      <div className="w-full max-w-md">
        <div className="mb-6 flex items-center justify-center gap-2">
          <img src="/favicon.svg" alt="SkyVault" className="h-10 w-10" />
          <span className="text-2xl font-extrabold tracking-tight">SkyVault</span>
        </div>
        <div className="card p-7">{children}</div>
      </div>
    </div>
  );
}
