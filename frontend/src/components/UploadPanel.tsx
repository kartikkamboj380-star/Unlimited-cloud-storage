import { CheckCircle2, CircleAlert, Copy, Loader2, Pause, Play, UploadCloud, X } from "lucide-react";
import { useStore } from "../store";
import { formatBytes, speedBytes } from "../lib/format";

export default function UploadPanel() {
  const { uploads, cancelUpload, pauseUpload, resumeUpload, clearFinishedUploads } = useStore();
  if (uploads.length === 0) return null;
  const active = uploads.filter((u) => ["queued", "hashing", "uploading"].includes(u.status));
  const finished = uploads.filter((u) => !["queued", "hashing", "uploading"].includes(u.status));
  const totalProgress =
    uploads.reduce((acc, u) => (u.status === "hashing" ? 0 : u.loaded), 0) /
    Math.max(
      uploads.reduce((acc, u) => acc + u.size, 0),
      1
    );

  return (
    <div className="fixed bottom-4 right-4 z-50 w-[min(92vw,380px)] overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl dark:border-slate-700 dark:bg-slate-900">
      <div className="flex items-center justify-between border-b border-slate-100 px-4 py-2.5 dark:border-slate-800">
        <div className="flex items-center gap-2 text-sm font-semibold">
          <UploadCloud size={16} className="text-brand-600" />
          Uploads
          <span className="rounded-full bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-600 dark:bg-slate-800 dark:text-slate-300">
            {active.length > 0 ? `${active.length} active` : "done"}
          </span>
        </div>
        {finished.length > 0 && active.length === 0 && (
          <button
            className="text-xs text-slate-500 hover:text-slate-700 dark:hover:text-slate-300"
            onClick={clearFinishedUploads}
          >
            Clear
          </button>
        )}
      </div>
      {active.length > 0 && (
        <div className="h-1 bg-slate-100 dark:bg-slate-800">
          <div className="h-full bg-brand-500 transition-all" style={{ width: `${Math.round(totalProgress * 100)}%` }} />
        </div>
      )}
      <div className="max-h-72 overflow-y-auto px-4 py-2">
        {uploads.slice(-8).map((u) => {
          const pct = u.size > 0 ? Math.min(100, Math.round((u.loaded / u.size) * 100)) : 100;
          const elapsed = (Date.now() - u.startedAt) / 1000;
          const speed = u.status === "uploading" && elapsed > 0.5 ? u.loaded / elapsed : 0;
          const paused = u.status === "paused";
          return (
            <div key={u.id} className="flex items-center gap-3 py-2">
              {u.status === "done" ? (
                <CheckCircle2 size={18} className="shrink-0 text-emerald-500" />
              ) : u.status === "error" ? (
                <CircleAlert size={18} className="shrink-0 text-red-500" />
              ) : u.status === "deduped" ? (
                <Copy size={18} className="shrink-0 text-amber-500" />
              ) : u.status === "cancelled" ? (
                <X size={18} className="shrink-0 text-slate-400" />
              ) : paused ? (
                <Pause size={18} className="shrink-0 text-amber-500" />
              ) : (
                <Loader2 size={18} className="shrink-0 animate-spin text-brand-600" />
              )}
              <div className="min-w-0 flex-1">
                <div className="flex items-baseline justify-between gap-2">
                  <span className="truncate text-sm font-medium">{u.name}</span>
                  <span className="shrink-0 text-xs text-slate-500">
                    {u.status === "hashing"
                      ? "preparing…"
                      : u.status === "deduped"
                        ? "instant"
                        : paused
                          ? "paused"
                          : `${pct}%`}
                  </span>
                </div>
                {["uploading", "queued", "paused"].includes(u.status) && (
                  <>
                    <div className="mt-1 h-1 overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
                      <div className="h-full rounded-full bg-brand-500 transition-all" style={{ width: `${pct}%` }} />
                    </div>
                    <div className="mt-0.5 text-[11px] text-slate-400">
                      {formatBytes(u.loaded)} / {formatBytes(u.size)}
                      {u.status === "uploading" ? ` · ${speedBytes(speed)}` : ""}
                      {u.resumed ? " · resumed" : ""}
                    </div>
                  </>
                )}
                {u.detail && u.status === "uploading" && (
                  <div className="text-[11px] text-slate-400">{u.detail}</div>
                )}
                {u.status === "error" && <div className="text-[11px] text-red-500">{u.error}</div>}
                {paused && <div className="text-[11px] text-amber-500">paused - resume to continue</div>}
              </div>
              {paused ? (
                <button onClick={() => resumeUpload(u.id)} aria-label="Resume upload" className="text-slate-400 hover:text-emerald-500">
                  <Play size={16} />
                </button>
              ) : (
                ["queued", "hashing", "uploading"].includes(u.status) && (
                  <>
                    <button
                      onClick={() => pauseUpload(u.id)}
                      aria-label="Pause upload"
                      className="text-slate-400 hover:text-amber-500"
                    >
                      <Pause size={16} />
                    </button>
                    <button
                      onClick={() => cancelUpload(u.id)}
                      aria-label="Cancel upload"
                      className="text-slate-400 hover:text-red-500"
                    >
                      <X size={16} />
                    </button>
                  </>
                )
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
