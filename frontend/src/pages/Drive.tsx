import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import {
  ChevronRight,
  Folder as FolderIcon,
  FolderPlus,
  Grid3X3,
  List,
  Loader2,
  FolderInput,
  RotateCcw,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { api } from "../lib/api";
import { formatBytes } from "../lib/format";
import { directEnabled } from "../lib/telegram/session";
import {
  downloadDirectFile,
  getStoredProgress,
} from "../lib/telegram/directDownload";
import type { FileItem, FileList as FileListType, Folder } from "../lib/types";
import { useStore } from "../store";
import FileList, { type FileActions } from "../components/FileList";
import PreviewModal from "../components/PreviewModal";
import { MoveDialog, PromptDialog, ShareDialog } from "../components/Dialogs";

type Mode = "files" | "trash" | "starred";

interface Entry {
  path: string;
  file: File;
}

async function collectDropped(dataTransfer: DataTransfer): Promise<Entry[]> {
  const entries: Array<{ entry: FileSystemEntry; path: string }> = [];
  const items = Array.from(dataTransfer.items);
  for (const item of items) {
    const entry = item.webkitGetAsEntry?.();
    if (entry) entries.push({ entry, path: entry.name });
  }
  const out: Entry[] = [];
  const walk = async (dir: FileSystemDirectoryEntry, prefix: string): Promise<void> => {
    const reader = dir.createReader();
    while (true) {
      const results = await new Promise<FileSystemEntry[]>((res, rej) =>
        reader.readEntries(
          (r) => (r.length === 0 ? res([]) : res(r)),
          (e) => rej(e)
        )
      );
      if (results.length === 0) break;
      for (const child of results) {
        if (child.isFile) {
          const file = await new Promise<File>((res, rej) =>
            (child as FileSystemFileEntry).file(res, rej)
          );
          out.push({ file, path: prefix + child.name });
        } else if (child.isDirectory) {
          await walk(child as FileSystemDirectoryEntry, `${prefix}${child.name}/`);
        }
      }
    }
  };
  for (const { entry, path } of entries) {
    if (entry.isFile) {
      const file = await new Promise<File>((res, rej) =>
        (entry as FileSystemFileEntry).file(res, rej)
      );
      out.push({ file, path });
    } else if (entry.isDirectory) {
      await walk(entry as FileSystemDirectoryEntry, `${path}/`);
    }
  }
  return out;
}

export default function Drive({ mode = "files" }: { mode?: Mode }) {
  const {
    prefs,
    setPref,
    searchQuery,
    toast,
    enqueueUploads,
    bumpUsage,
    refreshUsage,
    user,
    interrupted,
    dismissInterrupted,
  } = useStore();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const folderId = mode === "files" ? searchParams.get("folder") || null : null;

  const [files, setFiles] = useState<FileItem[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [folders, setFolders] = useState<Folder[]>([]);
  const [selection, setSelection] = useState<Set<string>>(new Set());
  const [preview, setPreview] = useState<FileItem | null>(null);
  const [shareFile, setShareFile] = useState<FileItem | null>(null);
  const [moveFiles, setMoveFiles] = useState<FileItem[] | null>(null);
  const [renameFile, setRenameFile] = useState<FileItem | null>(null);
  const [newFolderParent, setNewFolderParent] = useState<string | null | undefined>(undefined);
  const [dragOver, setDragOver] = useState(false);
  const dropDepth = useRef(0);
  // progress of a running direct download (file id -> loaded/total)
  const [downloadProgress, setDownloadProgress] = useState<
    Record<string, { loaded: number; total: number }>
  >({});

  const setProgress = useCallback(
    (fileId: string, loaded: number | null, total: number | null) => {
      setDownloadProgress((current) => {
        if (loaded === null || total === null) {
          if (!(fileId in current)) return current;
          const next = { ...current };
          delete next[fileId];
          return next;
        }
        return { ...current, [fileId]: { loaded, total } };
      });
    },
    []
  );

  const reload = useCallback(async () => {
    setLoading(true);
    try {
      if (mode === "files") {
        const params = new URLSearchParams({
          sort: prefs.sort,
          order: prefs.order,
          pageSize: "100",
        });
        if (folderId) params.set("folderId", folderId);
        if (searchQuery) params.set("search", searchQuery);
        const data = await api<FileListType>(`/files?${params.toString()}`);
        setFiles(data.items);
        setTotal(data.total);
      } else if (mode === "trash") {
        const params = new URLSearchParams({ trashed: "true", sort: prefs.sort, order: prefs.order, pageSize: "100" });
        if (searchQuery) params.set("search", searchQuery);
        const data = await api<FileListType>(`/files?${params.toString()}`);
        setFiles(data.items);
        setTotal(data.total);
      } else {
        const params = new URLSearchParams({ starred: "true", sort: prefs.sort, order: prefs.order, pageSize: "100" });
        const data = await api<FileListType>(`/files?${params.toString()}`);
        setFiles(data.items);
        setTotal(data.total);
      }
      if (mode === "files" && !searchQuery) {
        setFolders(await api<Folder[]>("/folders"));
      }
    } catch (e) {
      toast("error", e instanceof Error ? e.message : "Failed to load files");
    } finally {
      setLoading(false);
      setSelection(new Set());
    }
  }, [mode, prefs.sort, prefs.order, folderId, searchQuery, toast]);

  useEffect(() => {
    void reload();
  }, [reload, refreshUsage]);

  useEffect(() => {
    const onFinished = () => bumpUsage();
    window.addEventListener("sv-upload-finished", onFinished);
    return () => window.removeEventListener("sv-upload-finished", onFinished);
  }, [bumpUsage]);

  const folder = useMemo(() => folders.find((f) => f.id === folderId) || null, [folders, folderId]);
  const breadcrumb = useMemo(() => {
    if (mode !== "files" || !folder) return [];
    const chain: Folder[] = [];
    let cur: Folder | null = folder;
    while (cur) {
      chain.unshift(cur);
      cur = folders.find((f) => f.id === cur!.parent_id) || null;
    }
    return chain;
  }, [folder, folders, mode]);

  const ensureFolderPath = async (parts: string[], parentId: string | null): Promise<string | null> => {
    let parent = parentId;
    for (const name of parts) {
      if (!name) continue;
      const existing = (await api<Folder[]>("/folders")).find(
        (f) => f.name === name && (f.parent_id || null) === parent
      );
      if (existing) {
        parent = existing.id;
      } else {
        const created = await api<Folder>("/folders", { method: "POST", body: { name, parent_id: parent } });
        parent = created.id;
      }
    }
    return parent;
  };

  const openFolder = (id: string | null) => {
    if (id === null) setSearchParams({});
    else setSearchParams({ folder: id });
  };

  const actions: FileActions = {
    onPreview: (f) => setPreview(f),
    onDownload: async (f) => {
      // 1) direct: the device pulls the bytes straight out of Telegram, the
      //    server transfers nothing at all
      if (directEnabled()) {
        // an interrupted download can be continued - the bytes that already
        // arrived are on the device
        const stored = getStoredProgress(f.id);
        try {
          const result = await downloadDirectFile(f.id, {
            onProgress: (loaded, total) => setProgress(f.id, loaded, total),
          });
          if (result) {
            const resumed = result.resumed
              ? ` (continued from ${formatBytes(result.resumedBytes)})`
              : "";
            toast(
              "success",
              `Downloaded straight from Telegram - the server transferred 0 bytes${resumed}${
                result.verified ? " (checksum verified)" : ""
              }`
            );
            return;
          }
        } catch (e) {
          const message = e instanceof Error ? e.message : "unknown";
          const keep = stored ? " - the received bytes are kept, the download can be continued" : "";
          toast("info", `Direct download failed (${message})${keep} - using the server`);
        } finally {
          setProgress(f.id, null, null);
        }
      }
      // 2) fallback: native streaming download via single-use ticket
      try {
        const { ticket, url } = await api<{ ticket: string; url: string }>(
          `/files/${f.id}/download-ticket`,
          { method: "POST" }
        );
        const a = document.createElement("a");
        a.href = `${url}?ticket=${encodeURIComponent(ticket)}`;
        a.download = f.name;
        document.body.appendChild(a);
        a.click();
        a.remove();
      } catch (e) {
        toast("error", e instanceof Error ? e.message : "Download failed");
      }
    },
    onShare: (f) => setShareFile(f),
    onRename: (f) => setRenameFile(f),
    onMove: (list) => setMoveFiles(list),
    onTrash: async (list) => {
      try {
        if (list.length === 1) await api(`/files/${list[0].id}/trash`, { method: "POST" });
        else await api("/files/batch-trash", { method: "POST", body: { ids: list.map((f) => f.id) } });
        toast("success", list.length === 1 ? "Moved to trash" : `${list.length} files moved to trash`);
        bumpUsage();
        void reload();
      } catch (e) {
        toast("error", e instanceof Error ? e.message : "Failed to trash");
      }
    },
    onRestore: async (list) => {
      try {
        if (list.length === 1) await api(`/files/${list[0].id}/restore`, { method: "POST" });
        else await api("/files/batch-restore", { method: "POST", body: { ids: list.map((f) => f.id) } });
        toast("success", "Restored");
        bumpUsage();
        void reload();
      } catch (e) {
        toast("error", e instanceof Error ? e.message : "Restore failed");
      }
    },
    onDelete: async (list) => {
      if (!confirm(list.length === 1 ? `Permanently delete "${list[0].name}"?` : `Permanently delete ${list.length} files?`)) return;
      try {
        await api("/files/batch-delete", { method: "POST", body: { ids: list.map((f) => f.id) } });
        toast("success", "Deleted forever");
        bumpUsage();
        void reload();
      } catch (e) {
        toast("error", e instanceof Error ? e.message : "Delete failed");
      }
    },
    onStar: async (f) => {
      try {
        await api(`/files/${f.id}`, { method: "PATCH", body: { starred: !f.starred } });
        void reload();
      } catch (e) {
        toast("error", e instanceof Error ? e.message : "Failed to star");
      }
    },
    onOpenFolder: (id) => openFolder(id),
  };

  const selectedFiles = files.filter((f) => selection.has(f.id));
  const inputRef = useRef<HTMLInputElement>(null);
  const folderInputRef = useRef<HTMLInputElement>(null);

  const handleDropped = async (e: React.DragEvent) => {
    e.preventDefault();
    setDragOver(false);
    dropDepth.current = 0;
    if (mode !== "files" || searchQuery) return;
    try {
      const entries = await collectDropped(e.dataTransfer);
      if (entries.length === 0) {
        const plain = Array.from(e.dataTransfer.files);
        enqueueUploads(plain.map((file) => ({ file, folderId })));
        return;
      }
      for (const { file, path } of entries) {
        const parts = path.split("/");
        const fileName = parts.pop() || file.name;
        let targetFolder = folderId;
        if (parts.length > 0) {
          targetFolder = await ensureFolderPath(parts, folderId);
        }
        const renamed = new File([file], fileName, { type: file.type });
        enqueueUploads([{ file: renamed, folderId: targetFolder }]);
      }
    } catch {
      const plain = Array.from(e.dataTransfer.files);
      enqueueUploads(plain.map((file) => ({ file, folderId })));
    }
  };

  return (
    <div
      className={`min-h-full ${dragOver ? "ring-2 ring-inset ring-brand-500" : ""}`}
      onDragEnter={(e) => {
        e.preventDefault();
        if (mode === "files" && !searchQuery) {
          dropDepth.current += 1;
          setDragOver(true);
        }
      }}
      onDragLeave={(e) => {
        e.preventDefault();
        dropDepth.current -= 1;
        if (dropDepth.current <= 0) setDragOver(false);
      }}
      onDragOver={(e) => e.preventDefault()}
      onDrop={handleDropped}
    >
      {dragOver && (
        <div className="pointer-events-none fixed inset-0 z-40 flex items-center justify-center bg-brand-500/10">
          <div className="rounded-2xl bg-white px-6 py-4 text-sm font-semibold shadow-xl dark:bg-slate-900">
            Drop files to upload{folder ? ` to "${folder.name}"` : ""}
          </div>
        </div>
      )}

      {/* Interrupted uploads (server kept the session - resume any time) */}
      {interrupted.length > 0 && mode === "files" && !searchQuery && (
        <div className="mx-4 mt-4 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm dark:border-amber-900/60 dark:bg-amber-950/40">
          <div className="font-medium text-amber-800 dark:text-amber-200">
            {interrupted.length} interrupted upload{interrupted.length > 1 ? "s" : ""} waiting to be finished
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            {interrupted.map((s) => (
              <span
                key={s.upload_id}
                className="inline-flex items-center gap-2 rounded-full bg-white px-3 py-1 text-xs text-slate-600 shadow-sm dark:bg-slate-900 dark:text-slate-300"
              >
                {formatBytes(s.size)} uploaded ({s.received.length}/{s.total_segments} segments)
                <button
                  className="font-medium text-red-500 hover:text-red-600"
                  onClick={() => void dismissInterrupted(s.upload_id)}
                >
                  discard
                </button>
              </span>
            ))}
            <span className="text-xs text-slate-500">
              Select the same file again to continue where it stopped.
            </span>
          </div>
        </div>
      )}

      {/* Toolbar */}
      <div className="flex flex-wrap items-center gap-2 px-4 pt-4">
        <div className="flex min-w-0 flex-1 items-center gap-1.5 text-sm">
          {mode === "trash" ? (
            <span className="font-semibold">Trash</span>
          ) : mode === "starred" ? (
            <span className="font-semibold">Starred</span>
          ) : (
            <>
              <button
                className={`rounded-lg px-2 py-1 font-semibold hover:bg-slate-100 dark:hover:bg-slate-800 ${!folderId ? "text-brand-600" : ""}`}
                onClick={() => openFolder(null)}
              >
                My Files
              </button>
              {breadcrumb.map((b) => (
                <span key={b.id} className="flex items-center">
                  <ChevronRight size={14} className="text-slate-400" />
                  <button
                    className={`rounded-lg px-2 py-1 hover:bg-slate-100 dark:hover:bg-slate-800 ${
                      b.id === folderId ? "font-semibold text-brand-600" : ""
                    }`}
                    onClick={() => openFolder(b.id)}
                  >
                    {b.name}
                  </button>
                </span>
              ))}
            </>
          )}
          {searchQuery && (
            <span className="ml-2 flex items-center gap-1 rounded-full bg-brand-50 px-3 py-1 text-xs font-medium text-brand-700 dark:bg-brand-900/40 dark:text-brand-200">
              results for “{searchQuery}”
              <button
                onClick={() => useStore.getState().setSearchQuery("")}
                aria-label="Clear search"
                className="ml-1"
              >
                <X size={12} />
              </button>
            </span>
          )}
        </div>
        <div className="flex items-center gap-2">
          {selectedFiles.length > 0 && (
            <span className="text-xs font-medium text-slate-500">
              {selectedFiles.length} selected
            </span>
          )}
          {mode === "trash" && selectedFiles.length > 0 && (
            <>
              <button className="btn-ghost" onClick={() => actions.onRestore(selectedFiles)}>
                <RotateCcw size={16} /> Restore
              </button>
              <button className="btn-danger" onClick={() => actions.onDelete(selectedFiles)}>
                <Trash2 size={16} /> Delete forever
              </button>
            </>
          )}
          {mode === "files" && selectedFiles.length > 0 && (
            <>
              <button className="btn-ghost" onClick={() => setMoveFiles(selectedFiles)}>
                <FolderInput size={16} /> Move
              </button>
              <button className="btn-ghost text-red-600 dark:text-red-400" onClick={() => actions.onTrash(selectedFiles)}>
                <Trash2 size={16} /> Trash
              </button>
            </>
          )}
          {mode === "files" && (
            <>
              <button className="btn-ghost" onClick={() => setNewFolderParent(folderId)}>
                <FolderPlus size={16} /> <span className="hidden sm:inline">New folder</span>
              </button>
              <button className="btn-ghost" onClick={() => folderInputRef.current?.click()} title="Upload folder">
                <FolderInput size={16} />
                <input
                  ref={folderInputRef}
                  type="file"
                  className="hidden"
                  multiple
                  // @ts-expect-error non-standard but widely supported
                  webkitdirectory="true"
                  onChange={(e) => {
                    const chosen = Array.from(e.target.files || []);
                    enqueueUploads(chosen.map((file) => ({ file, folderId })));
                    e.target.value = "";
                  }}
                />
              </button>
              <button className="btn-primary" onClick={() => inputRef.current?.click()}>
                <Upload size={16} /> Upload
              </button>
            </>
          )}
          <button
            className="btn-ghost px-2"
            title={prefs.view === "list" ? "Grid view" : "List view"}
            onClick={() => setPref("view", prefs.view === "list" ? "grid" : "list")}
          >
            {prefs.view === "list" ? <Grid3X3 size={17} /> : <List size={17} />}
          </button>
          <select
            className="input w-auto text-xs"
            value={`${prefs.sort}:${prefs.order}`}
            onChange={(e) => {
              const [sort, order] = e.target.value.split(":");
              setPref("sort", sort);
              setPref("order", order as "asc" | "desc");
            }}
            aria-label="Sort files"
          >
            <option value="updated:desc">Recent first</option>
            <option value="updated:asc">Oldest first</option>
            <option value="name:asc">Name A→Z</option>
            <option value="name:desc">Name Z→A</option>
            <option value="size:desc">Largest first</option>
            <option value="size:asc">Smallest first</option>
          </select>
        </div>
      </div>

      {/* Content */}
      {loading ? (
        <div className="flex h-64 items-center justify-center">
          <Loader2 className="animate-spin text-brand-500" size={28} />
        </div>
      ) : files.length === 0 ? (
        <EmptyState mode={mode} searchQuery={searchQuery} onUpload={() => inputRef.current?.click()} />
      ) : (
        <FileList
          files={files}
          actions={actions}
          view={prefs.view}
          trashMode={mode === "trash"}
          selection={selection}
          setSelection={setSelection}
          progress={downloadProgress}
        />
      )}

      {/* hidden inputs */}
      <input
        ref={inputRef}
        type="file"
        className="hidden"
        multiple
        onChange={(e) => {
          const chosen = Array.from(e.target.files || []);
          if (chosen.length > 0) enqueueUploads(chosen.map((file) => ({ file, folderId })));
          e.target.value = "";
        }}
      />

      {/* dialogs */}
      {preview && <PreviewModal file={preview} onClose={() => setPreview(null)} onDownload={actions.onDownload} />}
      {shareFile && <ShareDialog file={shareFile} onClose={() => setShareFile(null)} />}
      {moveFiles && <MoveDialog files={moveFiles} onClose={() => setMoveFiles(null)} onDone={() => { toast("success", "Moved"); bumpUsage(); void reload(); }} />}
      {renameFile && (
        <PromptDialog
          title="Rename file"
          initial={renameFile.name}
          submitLabel="Rename"
          onSubmit={async (value) => {
            await api(`/files/${renameFile.id}`, { method: "PATCH", body: { name: value } });
            toast("success", "Renamed");
            void reload();
          }}
          onClose={() => setRenameFile(null)}
        />
      )}
      {newFolderParent !== undefined && (
        <PromptDialog
          title="Create folder"
          placeholder="Folder name"
          submitLabel="Create"
          onSubmit={async (value) => {
            await api("/folders", { method: "POST", body: { name: value, parent_id: newFolderParent } });
            toast("success", "Folder created");
            void reload();
          }}
          onClose={() => setNewFolderParent(undefined)}
        />
      )}
    </div>
  );
}

function EmptyState({ mode, searchQuery, onUpload }: { mode: Mode; searchQuery: string; onUpload: () => void }) {
  if (searchQuery) {
    return (
      <div className="flex flex-col items-center gap-3 py-24 text-center">
        <FolderIcon size={48} className="text-slate-300 dark:text-slate-700" />
        <p className="text-slate-500">No files match “{searchQuery}”</p>
      </div>
    );
  }
  if (mode === "trash") {
    return (
      <div className="flex flex-col items-center gap-3 py-24 text-center">
        <Trash2 size={48} className="text-slate-300 dark:text-slate-700" />
        <p className="font-medium">Trash is empty</p>
        <p className="text-sm text-slate-500">Trashed files are purged automatically after 30 days</p>
      </div>
    );
  }
  if (mode === "starred") {
    return (
      <div className="flex flex-col items-center gap-3 py-24 text-center">
        <Star48 />
        <p className="font-medium">Nothing starred yet</p>
        <p className="text-sm text-slate-500">Star files to pin them here</p>
      </div>
    );
  }
  return (
    <div className="flex flex-col items-center gap-4 py-24 text-center">
      <div className="flex h-24 w-24 items-center justify-center rounded-full bg-brand-50 dark:bg-brand-900/30">
        <Upload size={40} className="text-brand-500" />
      </div>
      <div>
        <p className="text-lg font-semibold">Drag &amp; drop files anywhere</p>
        <p className="mt-1 text-sm text-slate-500">
          Files stream straight to your private vault — up to 20 GB per file, split &amp; stitched automatically
        </p>
      </div>
      <button className="btn-primary" onClick={onUpload}>
        <Upload size={16} /> Choose files
      </button>
    </div>
  );
}

function Star48() {
  return (
    <svg width="48" height="48" viewBox="0 0 24 24" fill="none" className="text-slate-300 dark:text-slate-700">
      <path
        d="M12 2l3.09 6.26L22 9.27l-5 4.87 1.18 6.88L12 17.77l-6.18 3.25L7 14.14 2 9.27l6.91-1.01L12 2z"
        fill="currentColor"
      />
    </svg>
  );
}
