import React, { useEffect, useMemo, useState } from "react";
import { ChevronRight, Folder as FolderIcon, Plus } from "lucide-react";
import { api } from "../lib/api";
import { useStore } from "../store";
import type { FileItem, Folder, Share } from "../lib/types";

export function Modal({
  title,
  children,
  onClose,
  width = "max-w-md",
}: {
  title: string;
  children: React.ReactNode;
  onClose: () => void;
  width?: string;
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4" onClick={onClose}>
      <div
        className={`w-full ${width} rounded-2xl bg-white p-5 shadow-2xl dark:bg-slate-900`}
        onClick={(e) => e.stopPropagation()}
      >
        <h3 className="mb-4 text-base font-semibold">{title}</h3>
        {children}
      </div>
    </div>
  );
}

export function PromptDialog({
  title,
  initial,
  placeholder,
  submitLabel,
  onSubmit,
  onClose,
}: {
  title: string;
  initial?: string;
  placeholder?: string;
  submitLabel: string;
  onSubmit: (value: string) => Promise<void>;
  onClose: () => void;
}) {
  const [value, setValue] = useState(initial || "");
  const [busy, setBusy] = useState(false);
  return (
    <Modal title={title} onClose={onClose}>
      <form
        onSubmit={async (e) => {
          e.preventDefault();
          if (!value.trim() || busy) return;
          setBusy(true);
          try {
            await onSubmit(value.trim());
            onClose();
          } catch (err) {
            useStoreToastError(err);
          } finally {
            setBusy(false);
          }
        }}
      >
        <input
          className="input"
          value={value}
          autoFocus
          onChange={(e) => setValue(e.target.value)}
          placeholder={placeholder}
        />
        <div className="mt-4 flex justify-end gap-2">
          <button type="button" className="btn-ghost" onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="btn-primary" disabled={busy || !value.trim()}>
            {submitLabel}
          </button>
        </div>
      </form>
    </Modal>
  );
}

// small helper to surface dialog errors through the global toast store
function useStoreToastError(err: unknown) {
  useStore.getState().toast("error", err instanceof Error ? err.message : "Something went wrong");
}

export function MoveDialog({
  files,
  onClose,
  onDone,
}: {
  files: FileItem[];
  onClose: () => void;
  onDone: () => void;
}) {
  const [folders, setFolders] = useState<Folder[]>([]);
  const [selected, setSelected] = useState<string | "root">("root");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api<Folder[]>("/folders")
      .then(setFolders)
      .catch(() => undefined);
  }, []);

  const tree = useMemo(() => {
    const byParent = new Map<string | null, Folder[]>();
    for (const f of folders) {
      const key = f.parent_id || null;
      if (!byParent.has(key)) byParent.set(key, []);
      byParent.get(key)!.push(f);
    }
    return byParent;
  }, [folders]);

  const renderTree = (parent: string | null, depth: number): React.ReactNode =>
    (tree.get(parent) || []).map((f) => (
      <div key={f.id}>
        <button
          className={`flex w-full items-center gap-1 rounded-lg px-2 py-1.5 text-left text-sm hover:bg-slate-100 dark:hover:bg-slate-800 ${
            selected === f.id ? "bg-brand-50 dark:bg-brand-900/40" : ""
          }`}
          style={{ paddingLeft: depth * 18 + 8 }}
          onClick={() => setSelected(f.id)}
        >
          <FolderIcon size={15} className="text-brand-500" /> <span className="truncate">{f.name}</span>
        </button>
        {renderTree(f.id, depth + 1)}
      </div>
    ));

  return (
    <Modal title={`Move ${files.length} item${files.length > 1 ? "s" : ""}`} onClose={onClose}>
      <div className="max-h-72 overflow-y-auto rounded-lg border border-slate-200 p-2 dark:border-slate-700">
        <button
          className={`flex w-full items-center gap-1 rounded-lg px-2 py-1.5 text-left text-sm hover:bg-slate-100 dark:hover:bg-slate-800 ${
            selected === "root" ? "bg-brand-50 dark:bg-brand-900/40" : ""
          }`}
          onClick={() => setSelected("root")}
        >
          <FolderIcon size={15} className="text-brand-500" /> My Files (root)
        </button>
        {renderTree(null, 1)}
      </div>
      <div className="mt-4 flex justify-end gap-2">
        <button className="btn-ghost" onClick={onClose}>
          Cancel
        </button>
        <button
          className="btn-primary"
          disabled={busy}
          onClick={async () => {
            setBusy(true);
            try {
              await api("/files/batch-move", {
                method: "POST",
                body: { ids: files.map((f) => f.id), folder_id: selected === "root" ? "" : selected },
              });
              onDone();
              onClose();
            } catch (err) {
              useStoreToastError(err);
            } finally {
              setBusy(false);
            }
          }}
        >
          Move here
        </button>
      </div>
    </Modal>
  );
}

export function ShareDialog({ file, onClose }: { file: FileItem; onClose: () => void }) {
  const [shares, setShares] = useState<Share[]>([]);
  const [expiresDays, setExpiresDays] = useState<string>("7");
  const [password, setPassword] = useState("");
  const [maxDownloads, setMaxDownloads] = useState("");
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState<string | null>(null);

  const load = () => {
    api<Share[]>("/shares")
      .then((all) => setShares(all.filter((s) => s.file_id === file.id && !s.revoked)))
      .catch(() => undefined);
  };
  useEffect(load, [file.id]);

  const create = async () => {
    setBusy(true);
    try {
      const created = await api<Share>("/shares", {
        method: "POST",
        body: {
          file_id: file.id,
          expires_days: expiresDays === "never" ? null : Number(expiresDays),
          password: password || null,
          max_downloads: maxDownloads ? Number(maxDownloads) : null,
        },
      });
      const url = `${location.origin}/s/${created.token}`;
      await navigator.clipboard.writeText(url).catch(() => undefined);
      useStore.getState().toast("success", "Share link copied to clipboard");
      setPassword("");
      setMaxDownloads("");
      load();
    } catch (err) {
      useStoreToastError(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal title={`Share "${file.name}"`} onClose={onClose} width="max-w-lg">
      <div className="space-y-3">
        {shares.length > 0 && (
          <div className="space-y-2">
            {shares.map((s) => {
              const url = `${location.origin}/s/${s.token}`;
              return (
                <div key={s.id} className="rounded-lg border border-slate-200 p-3 text-sm dark:border-slate-700">
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate font-medium text-brand-600 dark:text-brand-300">{url}</span>
                    <button
                      className="btn-ghost px-2 py-1"
                      onClick={() => {
                        void navigator.clipboard.writeText(url);
                        setCopied(s.id);
                        setTimeout(() => setCopied(null), 1500);
                      }}
                    >
                      {copied === s.id ? "Copied!" : "Copy"}
                    </button>
                  </div>
                  <div className="mt-1 flex flex-wrap gap-3 text-xs text-slate-500">
                    <span>{s.has_password ? "password protected" : "no password"}</span>
                    <span>{s.expires_at ? `expires ${new Date(s.expires_at).toLocaleDateString()}` : "never expires"}</span>
                    <span>
                      {s.downloads}
                      {s.max_downloads ? `/${s.max_downloads}` : ""} downloads
                    </span>
                    <button
                      className="ml-auto text-red-500 hover:underline"
                      onClick={async () => {
                        await api(`/shares/${s.id}`, { method: "DELETE" });
                        load();
                      }}
                    >
                      Revoke
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        )}

        <div className="rounded-lg border border-dashed border-slate-300 p-3 dark:border-slate-700">
          <div className="mb-2 text-xs font-medium uppercase tracking-wide text-slate-500">New link</div>
          <div className="flex flex-wrap items-center gap-2">
            <select className="input w-auto" value={expiresDays} onChange={(e) => setExpiresDays(e.target.value)}>
              <option value="1">1 day</option>
              <option value="7">7 days</option>
              <option value="30">30 days</option>
              <option value="never">Never expires</option>
            </select>
            <input
              className="input w-36"
              type="password"
              placeholder="Password (optional)"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
            <input
              className="input w-32"
              type="number"
              min={1}
              placeholder="Max downloads"
              value={maxDownloads}
              onChange={(e) => setMaxDownloads(e.target.value)}
            />
            <button className="btn-primary" onClick={create} disabled={busy}>
              <Plus size={15} /> Create link
            </button>
          </div>
        </div>
      </div>
    </Modal>
  );
}

export { useStoreToastError };
