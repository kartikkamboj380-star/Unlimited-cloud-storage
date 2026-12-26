import React, { useState } from "react";
import {
  Archive,
  Clock,
  Download,
  File as FileIcon,
  FileCode2,
  FileText,
  Film,
  Folder as FolderIcon,
  FolderInput,
  Image as ImageIcon,
  Info,
  MoreVertical,
  Music,
  Pencil,
  Share2,
  Star,
  Trash2,
  Undo2,
} from "lucide-react";
import { fileKind, ext, formatBytes, formatDate, KIND_LABELS } from "../lib/format";
import type { FileItem } from "../lib/types";

export interface FileActions {
  onPreview: (f: FileItem) => void;
  onDownload: (f: FileItem) => void;
  onShare: (f: FileItem) => void;
  onRename: (f: FileItem) => void;
  onMove: (files: FileItem[]) => void;
  onTrash: (files: FileItem[]) => void;
  onRestore: (files: FileItem[]) => void;
  onDelete: (files: FileItem[]) => void;
  onStar: (f: FileItem) => void;
  onOpenFolder: (folderId: string) => void;
  onDetails?: (f: FileItem) => void;
}

function Thumb({ f, size = "h-10 w-10" }: { f: FileItem; size?: string }) {
  const kind = fileKind(f.mime);
  const [failed, setFailed] = useState(false);
  if (kind === "image" && f.thumb && !failed) {
    return (
      <img
        src={`/api/files/${f.id}/thumbnail`}
        alt=""
        loading="lazy"
        onError={() => setFailed(true)}
        className={`${size} rounded-lg object-cover`}
      />
    );
  }
  const cls = `${size} rounded-lg flex items-center justify-center`;
  const iconSize = 20;
  if (kind === "image")
    return (
      <div className={`${cls} bg-violet-100 dark:bg-violet-900/40`}>
        <ImageIcon size={iconSize} className="text-violet-600 dark:text-violet-300" />
      </div>
    );
  if (kind === "video")
    return (
      <div className={`${cls} bg-rose-100 dark:bg-rose-900/40`}>
        <Film size={iconSize} className="text-rose-600 dark:text-rose-300" />
      </div>
    );
  if (kind === "audio")
    return (
      <div className={`${cls} bg-sky-100 dark:bg-sky-900/40`}>
        <Music size={iconSize} className="text-sky-600 dark:text-sky-300" />
      </div>
    );
  if (kind === "pdf")
    return (
      <div className={`${cls} bg-red-100 dark:bg-red-900/40`}>
        <FileText size={iconSize} className="text-red-600 dark:text-red-300" />
      </div>
    );
  if (kind === "archive")
    return (
      <div className={`${cls} bg-amber-100 dark:bg-amber-900/40`}>
        <Archive size={iconSize} className="text-amber-600 dark:text-amber-300" />
      </div>
    );
  if (kind === "code")
    return (
      <div className={`${cls} bg-emerald-100 dark:bg-emerald-900/40`}>
        <FileCode2 size={iconSize} className="text-emerald-600 dark:text-emerald-300" />
      </div>
    );
  if (kind === "text")
    return (
      <div className={`${cls} bg-blue-100 dark:bg-blue-900/40`}>
        <FileText size={iconSize} className="text-blue-600 dark:text-blue-300" />
      </div>
    );
  return (
    <div className={`${cls} bg-slate-100 dark:bg-slate-800`}>
      <FileIcon size={iconSize} className="text-slate-500 dark:text-slate-400" />
    </div>
  );
}

function ActionMenu({
  f,
  actions,
  trashMode,
  onClose,
  x,
  y,
}: {
  f: FileItem;
  actions: FileActions;
  trashMode: boolean;
  onClose: () => void;
  x: number;
  y: number;
}) {
  const positionStyle: React.CSSProperties = {
    left: Math.min(x, window.innerWidth - 220),
    top: Math.min(y, window.innerHeight - 240),
  };
  return (
    <>
      <div className="fixed inset-0 z-30" onClick={onClose} onContextMenu={(e) => { e.preventDefault(); onClose(); }} />
      <div className="menu fixed z-40" style={positionStyle}>
        {!trashMode && (
          <>
            <button className="menu-item" onClick={() => { actions.onPreview(f); onClose(); }}>
              <Info size={15} /> Preview
            </button>
            <button className="menu-item" onClick={() => { actions.onDownload(f); onClose(); }}>
              <Download size={15} /> Download
            </button>
            <button className="menu-item" onClick={() => { actions.onShare(f); onClose(); }}>
              <Share2 size={15} /> Share
            </button>
            <button className="menu-item" onClick={() => { actions.onRename(f); onClose(); }}>
              <Pencil size={15} /> Rename
            </button>
            <button className="menu-item" onClick={() => { actions.onMove([f]); onClose(); }}>
              <FolderInput size={15} /> Move
            </button>
            <button className="menu-item" onClick={() => { actions.onStar(f); onClose(); }}>
              <Star size={15} /> {f.starred ? "Unstar" : "Star"}
            </button>
            <hr className="my-1 border-slate-200 dark:border-slate-700" />
            <button
              className="menu-item text-red-600 dark:text-red-400"
              onClick={() => { actions.onTrash([f]); onClose(); }}
            >
              <Trash2 size={15} /> Move to trash
            </button>
          </>
        )}
        {trashMode && (
          <>
            <button className="menu-item" onClick={() => { actions.onRestore([f]); onClose(); }}>
              <Undo2 size={15} /> Restore
            </button>
            <button
              className="menu-item text-red-600 dark:text-red-400"
              onClick={() => { actions.onDelete([f]); onClose(); }}
            >
              <Trash2 size={15} /> Delete forever
            </button>
          </>
        )}
      </div>
    </>
  );
}

export default function FileList({
  files,
  actions,
  view,
  trashMode,
  selection,
  setSelection,
  progress,
}: {
  files: FileItem[];
  actions: FileActions;
  view: "list" | "grid";
  trashMode: boolean;
  selection: Set<string>;
  setSelection: (s: Set<string>) => void;
  /** Progress of running direct downloads (file id -> loaded/total). */
  progress?: Record<string, { loaded: number; total: number }>;
}) {
  const [menu, setMenu] = useState<{ f: FileItem; x: number; y: number } | null>(null);

  const toggle = (id: string, e: React.MouseEvent) => {
    e.stopPropagation();
    const next = new Set(selection);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setSelection(next);
  };

  const rowClick = (f: FileItem, e: React.MouseEvent) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey) {
      toggle(f.id, e);
      return;
    }
    actions.onPreview(f);
  };

  if (files.length === 0) return null;

  if (view === "grid") {
    return (
      <>
        <div className="grid grid-cols-[repeat(auto-fill,minmax(140px,1fr))] gap-3 p-4">
          {files.map((f) => (
            <div
              key={f.id}
              onClick={(e) => rowClick(f, e)}
              onContextMenu={(e) => {
                e.preventDefault();
                setMenu({ f, x: e.clientX, y: e.clientY });
              }}
              className={`group relative cursor-pointer rounded-xl border p-3 text-center transition ${
                selection.has(f.id)
                  ? "border-brand-500 bg-brand-50 dark:bg-brand-900/30"
                  : "border-slate-200 bg-white hover:border-brand-300 hover:shadow-sm dark:border-slate-800 dark:bg-slate-900"
              }`}
            >
              <input
                type="checkbox"
                checked={selection.has(f.id)}
                onClick={(e) => e.stopPropagation()}
                onChange={() => undefined}
                onPointerDown={(e) => toggle(f.id, e)}
                className="absolute left-2 top-2 z-10 h-4 w-4 cursor-pointer"
                aria-label={`Select ${f.name}`}
              />
              <div className="flex justify-center py-2">
                <Thumb f={f} size="h-14 w-14" />
              </div>
              <div className="truncate text-sm font-medium" title={f.name}>
                {f.name}
              </div>
              <div className="mt-0.5 text-xs text-slate-500">{formatBytes(f.size)}</div>
              {progress?.[f.id] && (
                <div className="mt-1 h-1 w-full overflow-hidden rounded bg-slate-200 dark:bg-slate-700">
                  <div
                    className="h-full bg-brand-500 transition-all"
                    style={{
                      width: `${Math.min(
                        100,
                        Math.round((progress[f.id].loaded / Math.max(1, progress[f.id].total)) * 100)
                      )}%`,
                    }}
                  />
                </div>
              )}
              {f.starred && !trashMode && (
                <Star size={13} className="absolute right-2 top-2 fill-amber-400 text-amber-400" />
              )}
            </div>
          ))}
        </div>
        {menu && <ActionMenu {...menu} actions={actions} trashMode={trashMode} onClose={() => setMenu(null)} />}
      </>
    );
  }

  return (
    <>
      <div className="min-w-[560px] px-4 pb-24">
        <div className="grid grid-cols-[minmax(0,1fr)_100px_170px_44px] gap-3 border-b border-slate-200 px-2 py-2 text-xs font-medium uppercase tracking-wide text-slate-500 dark:border-slate-800">
          <span>Name</span>
          <span className="text-right">Size</span>
          <span className="text-right">Modified</span>
          <span />
        </div>
        {files.map((f) => (
          <div
            key={f.id}
            onClick={(e) => rowClick(f, e)}
            onContextMenu={(e) => {
              e.preventDefault();
              setMenu({ f, x: e.clientX, y: e.clientY });
            }}
            className={`group grid grid-cols-[minmax(0,1fr)_100px_170px_44px] items-center gap-3 rounded-lg px-2 py-2 transition ${
              selection.has(f.id) ? "bg-brand-50 dark:bg-brand-900/30" : "hover:bg-slate-100 dark:hover:bg-slate-800/70"
            }`}
          >
            <div className="flex min-w-0 items-center gap-3">
              <input
                type="checkbox"
                checked={selection.has(f.id)}
                onClick={(e) => e.stopPropagation()}
                onChange={() => undefined}
                onPointerDown={(e) => toggle(f.id, e)}
                className="h-4 w-4 shrink-0 cursor-pointer"
                aria-label={`Select ${f.name}`}
              />
              <Thumb f={f} />
              <div className="min-w-0">
                <div className="flex items-center gap-1.5">
                  <span className="truncate font-medium" title={f.name}>
                    {f.name}
                  </span>
                  {f.starred && !trashMode && <Star size={13} className="shrink-0 fill-amber-400 text-amber-400" />}
                </div>
                <div className="text-xs text-slate-500">
                  {KIND_LABELS[fileKind(f.mime)]}
                  {ext(f.name) ? ` · ${ext(f.name)}` : ""}
                </div>
                {progress?.[f.id] && (
                  <div className="mt-1 flex items-center gap-2">
                    <div className="h-1 w-24 overflow-hidden rounded bg-slate-200 dark:bg-slate-700">
                      <div
                        className="h-full bg-brand-500 transition-all"
                        style={{
                          width: `${Math.min(
                            100,
                            Math.round(
                              (progress[f.id].loaded / Math.max(1, progress[f.id].total)) * 100
                            )
                          )}%`,
                        }}
                      />
                    </div>
                    <span className="text-[11px] tabular-nums text-slate-500">
                      {Math.round(
                        (progress[f.id].loaded / Math.max(1, progress[f.id].total)) * 100
                      )}
                      % direct
                    </span>
                  </div>
                )}
              </div>
            </div>
            <div className="text-right text-sm tabular-nums text-slate-600 dark:text-slate-300">
              {formatBytes(f.size)}
            </div>
            <div className="flex items-center justify-end gap-1.5 text-sm text-slate-500">
              <Clock size={13} className="hidden sm:block" />
              {formatDate(f.updated_at)}
            </div>
            <div className="flex justify-end">
              <button
                className="btn-ghost rounded-full p-1.5 opacity-0 group-hover:opacity-100"
                onClick={(e) => {
                  e.stopPropagation();
                  const rect = (e.currentTarget as HTMLElement).getBoundingClientRect();
                  setMenu({ f, x: rect.left - 160, y: rect.bottom + 4 });
                }}
                aria-label="More actions"
              >
                <MoreVertical size={18} />
              </button>
            </div>
          </div>
        ))}
      </div>
      {menu && <ActionMenu {...menu} actions={actions} trashMode={trashMode} onClose={() => setMenu(null)} />}
    </>
  );
}

export { Thumb, FileIcon, FolderIcon };
