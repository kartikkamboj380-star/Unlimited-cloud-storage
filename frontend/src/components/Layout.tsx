import React, { useEffect, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import {
  Cloud,
  HardDrive,
  Home,
  LogOut,
  Moon,
  Search,
  Settings as SettingsIcon,
  ShieldCheck,
  Star,
  Sun,
  Trash2,
  X,
} from "lucide-react";
import { useStore } from "../store";
import { api } from "../lib/api";
import UploadPanel from "./UploadPanel";

export default function Layout({ children }: { children: React.ReactNode }) {
  const { user, logout, prefs, setPref, searchQuery, setSearchQuery } = useStore();
  const navigate = useNavigate();
  const location = useLocation();
  const [menuOpen, setMenuOpen] = useState(false);
  const [localQ, setLocalQ] = useState(searchQuery);

  useEffect(() => {
    setLocalQ(searchQuery);
  }, [searchQuery]);

  const navItems = [
    { to: "/", label: "My Files", icon: Home, active: location.pathname === "/" },
    { to: "/starred", label: "Starred", icon: Star, active: location.pathname === "/starred" },
    { to: "/trash", label: "Trash", icon: Trash2, active: location.pathname === "/trash" },
  ];

  return (
    <div className="flex h-screen overflow-hidden">
      {/* Sidebar */}
      <aside className="hidden w-60 shrink-0 flex-col border-r border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900 md:flex">
        <Link to="/" className="flex items-center gap-2.5 px-5 py-4">
          <img src="/favicon.svg" alt="SkyVault" className="h-8 w-8" />
          <span className="text-lg font-bold tracking-tight">SkyVault</span>
        </Link>
        <nav className="flex-1 space-y-1 px-3 py-2">
          {navItems.map((item) => (
            <Link
              key={item.to}
              to={item.to}
              className={`flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-colors ${
                item.active
                  ? "bg-brand-50 text-brand-700 dark:bg-brand-900/40 dark:text-brand-200"
                  : "text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"
              }`}
            >
              <item.icon size={18} />
              {item.label}
            </Link>
          ))}
          {user?.is_admin && (
            <Link
              to="/admin"
              className={`flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-colors ${
                location.pathname === "/admin"
                  ? "bg-brand-50 text-brand-700 dark:bg-brand-900/40 dark:text-brand-200"
                  : "text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"
              }`}
            >
              <ShieldCheck size={18} />
              Admin
            </Link>
          )}
        </nav>
        <StorageMeter />
        <Link
          to="/settings"
          className="mx-3 mb-3 flex items-center gap-3 rounded-lg px-3 py-2 text-sm text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"
        >
          <SettingsIcon size={18} />
          Settings
        </Link>
      </aside>

      {/* Main column */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 items-center gap-3 border-b border-slate-200 bg-white px-4 dark:border-slate-800 dark:bg-slate-900">
          <Link to="/" className="flex items-center gap-2 md:hidden">
            <img src="/favicon.svg" alt="SkyVault" className="h-7 w-7" />
          </Link>
          <form
            className="relative min-w-0 flex-1 max-w-xl"
            onSubmit={(e) => {
              e.preventDefault();
              setSearchQuery(localQ);
              if (localQ && location.pathname !== "/") navigate("/");
            }}
          >
            <Search size={16} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
            <input
              value={localQ}
              onChange={(e) => setLocalQ(e.target.value)}
              placeholder="Search your files…"
              className="input pl-9 pr-8"
              aria-label="Search files"
            />
            {localQ && (
              <button
                type="button"
                onClick={() => {
                  setLocalQ("");
                  setSearchQuery("");
                }}
                className="absolute right-2 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-600"
                aria-label="Clear search"
              >
                <X size={16} />
              </button>
            )}
          </form>
          <button
            className="btn-ghost px-2"
            onClick={() => setPref("dark", !prefs.dark)}
            aria-label="Toggle dark mode"
            title="Toggle dark mode"
          >
            {prefs.dark ? <Sun size={18} /> : <Moon size={18} />}
          </button>
          <div className="relative">
            <button
              className="flex items-center gap-2 rounded-full py-1 pl-1 pr-2 hover:bg-slate-100 dark:hover:bg-slate-800"
              onClick={() => setMenuOpen((v) => !v)}
            >
              <span className="flex h-8 w-8 items-center justify-center rounded-full bg-brand-600 text-sm font-semibold text-white">
                {(user?.name || user?.email || "?").slice(0, 1).toUpperCase()}
              </span>
              <span className="hidden max-w-[140px] truncate text-sm sm:block">
                {user?.name || user?.email}
              </span>
            </button>
            {menuOpen && (
              <>
                <div className="fixed inset-0 z-30" onClick={() => setMenuOpen(false)} />
                <div className="menu right-0 top-12 z-40">
                  <div className="px-3 py-2 text-xs text-slate-500 dark:text-slate-400">{user?.email}</div>
                  <button
                    className="menu-item"
                    onClick={() => {
                      setMenuOpen(false);
                      navigate("/settings");
                    }}
                  >
                    <SettingsIcon size={16} /> Settings
                  </button>
                  <button
                    className="menu-item text-red-600 dark:text-red-400"
                    onClick={() => {
                      logout();
                      navigate("/login");
                    }}
                  >
                    <LogOut size={16} /> Sign out
                  </button>
                </div>
              </>
            )}
          </div>
        </header>
        <main className="min-h-0 flex-1 overflow-y-auto">{children}</main>
      </div>
      <UploadPanel />
    </div>
  );
}

function StorageMeter() {
  const user = useStore((s) => s.user);
  const refreshUsage = useStore((s) => s.refreshUsage);
  const [used, setUsed] = useState<number | null>(user?.used_bytes ?? null);

  useEffect(() => {
    // re-fetch on demand after uploads/deletes
    api<{ used_bytes: number }>("/auth/me/usage")
      .then((u) => setUsed(u.used_bytes))
      .catch(() => undefined);
  }, [refreshUsage, user?.id]);

  const pct = user?.max_upload_bytes ? Math.min(100, ((used || 0) / user.max_upload_bytes) * 100) : 0;
  return (
    <div className="mx-3 rounded-xl bg-slate-100 p-3 dark:bg-slate-800/60">
      <div className="flex items-center gap-2 text-xs font-medium text-slate-500 dark:text-slate-400">
        <HardDrive size={14} /> Storage
      </div>
      <div className="mt-1.5 text-sm font-semibold">
        {new Intl.NumberFormat().format(Math.round((used || 0) / (1024 * 1024)))} MB used
      </div>
      {user?.max_upload_bytes ? (
        <>
          <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-slate-300 dark:bg-slate-700">
            <div className="h-full rounded-full bg-brand-500" style={{ width: `${pct}%` }} />
          </div>
          <div className="mt-1 text-xs text-slate-500">Quota applied by admin</div>
        </>
      ) : (
        <div className="mt-1 flex items-center gap-1 text-xs font-medium text-emerald-600 dark:text-emerald-400">
          <Cloud size={13} /> Unlimited
        </div>
      )}
    </div>
  );
}
