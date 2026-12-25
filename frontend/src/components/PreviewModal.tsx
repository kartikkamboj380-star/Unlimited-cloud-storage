import React, { useEffect, useState } from "react";
import { Download, FileQuestion, X } from "lucide-react";
import { getDownloadUrl } from "../lib/api";
import { fileKind, formatBytes, formatDate } from "../lib/format";
import type { FileItem } from "../lib/types";

export default function PreviewModal({
  file,
  onClose,
  onDownload,
}: {
  file: FileItem;
  onClose: () => void;
  onDownload: (f: FileItem) => void;
}) {
  const [url, setUrl] = useState<string | null>(null);
  const [text, setText] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const kind = fileKind(file.mime);

  useEffect(() => {
    let active = true;
    setUrl(null);
    setText(null);
    setError(null);
    (async () => {
      try {
        const ticketUrl = await getDownloadUrl(file.id);
        if (!active) return;
        if (["image", "video", "audio", "pdf"].includes(kind)) {
          setUrl(ticketUrl);
        } else if (kind === "text" || kind === "code") {
          if (file.size > 1024 * 1024) {
            setText("// preview limited to first 1 MB of text files");
            return;
          }
          const resp = await fetch(`${ticketUrl}&inline=1`);
          if (!resp.ok) throw new Error("preview unavailable");
          const body = await resp.text();
          if (!active) return;
          setText(body.slice(0, 1024 * 1024));
        }
      } catch (e) {
        if (active) setError(e instanceof Error ? e.message : "Preview unavailable");
      }
    })();
    return () => {
      active = false;
    };
  }, [file.id, kind]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4" onClick={onClose}>
      <div
        className="flex max-h-[92vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl bg-white shadow-2xl dark:bg-slate-900"
        onClick={(e) => e.stopPropagation()}
      >
        <header className="flex items-center gap-3 border-b border-slate-200 px-5 py-3 dark:border-slate-800">
          <div className="min-w-0 flex-1">
            <h2 className="truncate text-base font-semibold">{file.name}</h2>
            <p className="text-xs text-slate-500">
              {formatBytes(file.size)} · {formatDate(file.updated_at)} · {file.mime}
              {file.parts > 1 && ` · ${file.parts} chunks`}
            </p>
          </div>
          <button className="btn-ghost" onClick={() => onDownload(file)} title="Download">
            <Download size={18} />
          </button>
          <button className="btn-ghost px-2" onClick={onClose} aria-label="Close preview">
            <X size={18} />
          </button>
        </header>
        <div className="flex min-h-[320px] flex-1 items-center justify-center overflow-auto bg-slate-50 p-4 dark:bg-slate-950">
          {error ? (
            <div className="text-center text-sm text-red-500">{error}</div>
          ) : kind === "image" && url ? (
            <img src={url} alt={file.name} className="max-h-[68vh] max-w-full rounded-lg object-contain" />
          ) : kind === "video" && url ? (
            <video src={url} controls className="max-h-[68vh] max-w-full rounded-lg" />
          ) : kind === "audio" && url ? (
            <audio src={url} controls className="w-full max-w-md" />
          ) : kind === "pdf" && url ? (
            <iframe src={url} title={file.name} className="h-[68vh] w-full rounded-lg" />
          ) : text !== null ? (
            <pre className="max-h-[68vh] w-full overflow-auto whitespace-pre-wrap break-words rounded-lg bg-slate-900 p-4 text-xs leading-relaxed text-slate-200">
              {text}
            </pre>
          ) : url === null && text === null ? (
            <div className="flex flex-col items-center gap-3 text-slate-400">
              <div className="h-7 w-7 animate-spin rounded-full border-2 border-brand-500 border-t-transparent" />
              <span className="text-sm">Loading preview…</span>
            </div>
          ) : (
            <div className="flex flex-col items-center gap-3 text-slate-400">
              <FileQuestion size={44} />
              <span className="text-sm">No preview available for this file type</span>
              <button className="btn-primary" onClick={() => onDownload(file)}>
                <Download size={16} /> Download
              </button>
            </div>
          )}
        </div>
        {file.sha256 && (
          <footer className="border-t border-slate-200 px-5 py-2 text-[11px] text-slate-400 dark:border-slate-800">
            <button
              className="underline-offset-2 hover:underline"
              title="Copy checksum"
              onClick={() => {
                void navigator.clipboard.writeText(file.sha256 || "");
              }}
            >
              SHA-256: {file.sha256.slice(0, 24)}… (click to copy)
            </button>
          </footer>
        )}
      </div>
    </div>
  );
}
