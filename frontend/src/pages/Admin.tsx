import React, { useEffect, useState } from "react";
import { Loader2, RefreshCw, ShieldCheck, Users } from "lucide-react";
import { api } from "../lib/api";
import { formatBytes } from "../lib/format";
import type { AdminStats, User } from "../lib/types";
import { useStore } from "../store";

export default function Admin() {
  const { toast } = useStore();
  const [users, setUsers] = useState<User[]>([]);
  const [stats, setStats] = useState<AdminStats | null>(null);
  const [busy, setBusy] = useState(true);
  const [rebuilding, setRebuilding] = useState(false);

  const load = () => {
    setBusy(true);
    Promise.all([api<User[]>("/admin/users"), api<AdminStats>("/admin/stats")])
      .then(([u, s]) => {
        setUsers(u);
        setStats(s);
      })
      .catch((e) => toast("error", e instanceof Error ? e.message : "Failed to load admin data"))
      .finally(() => setBusy(false));
  };

  useEffect(load, []); // eslint-disable-line react-hooks/exhaustive-deps

  const patch = async (id: string, body: Record<string, unknown>) => {
    try {
      await api(`/admin/users/${id}`, { method: "PATCH", body });
      toast("success", "User updated");
      load();
    } catch (e) {
      toast("error", e instanceof Error ? e.message : "Update failed");
    }
  };

  const rebuild = async () => {
    if (!confirm("Scan the storage channel and rebuild missing database rows?")) return;
    setRebuilding(true);
    try {
      const result = await api<{ scanned_parts: number; created_files: number }>("/admin/rebuild", {
        method: "POST",
      });
      toast("success", `Rebuild done: ${result.created_files} files recovered from ${result.scanned_parts} parts`);
      load();
    } catch (e) {
      toast("error", e instanceof Error ? e.message : "Rebuild failed");
    } finally {
      setRebuilding(false);
    }
  };

  return (
    <div className="mx-auto max-w-5xl px-4 py-6">
      <div className="flex items-center justify-between">
        <h1 className="text-xl font-bold">Admin console</h1>
        <button className="btn-ghost" onClick={load}>
          <RefreshCw size={15} /> Refresh
        </button>
      </div>

      {stats && (
        <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
          <StatCard icon={<Users size={16} />} label="Users" value={String(stats.users)} />
          <StatCard icon={<ShieldCheck size={16} />} label="Files" value={String(stats.files)} />
          <StatCard icon={<span>💾</span>} label="Stored" value={formatBytes(stats.stored_bytes)} />
          <StatCard
            icon={<span>🔗</span>}
            label="Backend"
            value={stats.storage_mode === "telegram" ? "Telegram" : "Mock"}
          />
        </div>
      )}

      <div className="card mt-5 overflow-hidden">
        <table className="w-full text-sm">
          <thead className="bg-slate-50 text-left text-xs uppercase tracking-wide text-slate-500 dark:bg-slate-800/60">
            <tr>
              <th className="px-4 py-2.5">User</th>
              <th className="px-4 py-2.5">Used</th>
              <th className="px-4 py-2.5">Role</th>
              <th className="px-4 py-2.5">Status</th>
              <th className="px-4 py-2.5">Joined</th>
            </tr>
          </thead>
          <tbody>
            {busy ? (
              <tr>
                <td colSpan={5} className="px-4 py-8 text-center">
                  <Loader2 className="mx-auto animate-spin text-brand-500" size={22} />
                </td>
              </tr>
            ) : (
              users.map((u) => (
                <tr key={u.id} className="border-t border-slate-100 dark:border-slate-800">
                  <td className="px-4 py-3">
                    <div className="font-medium">{u.name || u.email.split("@")[0]}</div>
                    <div className="text-xs text-slate-500">{u.email}</div>
                  </td>
                  <td className="px-4 py-3 tabular-nums">{formatBytes(u.used_bytes)}</td>
                  <td className="px-4 py-3">
                    <button
                      className={`rounded-full px-2.5 py-1 text-xs font-medium ${
                        u.is_admin
                          ? "bg-brand-100 text-brand-700 dark:bg-brand-900/50 dark:text-brand-200"
                          : "bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300"
                      }`}
                      onClick={() => patch(u.id, { is_admin: !u.is_admin })}
                      title="Toggle admin"
                    >
                      {u.is_admin ? "admin" : "user"}
                    </button>
                  </td>
                  <td className="px-4 py-3">
                    <button
                      className={`rounded-full px-2.5 py-1 text-xs font-medium ${
                        u.disabled
                          ? "bg-red-100 text-red-700 dark:bg-red-900/50 dark:text-red-300"
                          : "bg-emerald-100 text-emerald-700 dark:bg-emerald-900/50 dark:text-emerald-300"
                      }`}
                      onClick={() => patch(u.id, { disabled: !u.disabled })}
                    >
                      {u.disabled ? "disabled" : "active"}
                    </button>
                  </td>
                  <td className="px-4 py-3 text-xs text-slate-500">
                    {new Date(u.created_at).toLocaleDateString()}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      <div className="card mt-5 p-5">
        <h2 className="font-semibold">Disaster recovery</h2>
        <p className="mt-1 text-sm text-slate-500">
          Scans every message in the storage channel and rebuilds missing file records from the
          chunk metadata embedded in each caption. Safe to run anytime.
        </p>
        <button className="btn-primary mt-3" onClick={rebuild} disabled={rebuilding}>
          {rebuilding && <Loader2 size={15} className="animate-spin" />} Run channel rebuild
        </button>
      </div>
    </div>
  );
}

function StatCard({ icon, label, value }: { icon: React.ReactNode; label: string; value: string }) {
  return (
    <div className="card flex items-center gap-3 p-4">
      <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-brand-50 text-brand-600 dark:bg-brand-900/40 dark:text-brand-300">
        {icon}
      </div>
      <div>
        <div className="text-xs text-slate-500">{label}</div>
        <div className="text-sm font-semibold">{value}</div>
      </div>
    </div>
  );
}
