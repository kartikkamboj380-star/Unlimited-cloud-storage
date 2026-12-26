import React, { useEffect } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { useStore } from "./store";
import Toasts from "./components/Toasts";
import UploadPanel from "./components/UploadPanel";
import Layout from "./components/Layout";
import Drive from "./pages/Drive";
import Login from "./pages/Login";
import Register from "./pages/Register";
import ShareView from "./pages/ShareView";
import Admin from "./pages/Admin";
import Settings from "./pages/Settings";

function RequireAuth({ children }: { children: React.ReactNode }) {
  const { user, authChecked } = useStore();
  if (!authChecked) {
    return (
      <div className="flex h-screen items-center justify-center">
        <div className="h-8 w-8 animate-spin rounded-full border-2 border-brand-600 border-t-transparent" />
      </div>
    );
  }
  if (!user) return <Navigate to="/login" replace />;
  return <Layout>{children}</Layout>;
}

export default function App() {
  const bootstrap = useStore((s) => s.bootstrap);
  const dark = useStore((s) => s.prefs.dark);

  useEffect(() => {
    document.documentElement.classList.toggle("dark", dark);
  }, [dark]);

  useEffect(() => {
    void bootstrap();
  }, [bootstrap]);

  return (
    <BrowserRouter>
      <Routes>
        <Route path="/login" element={<Login />} />
        <Route path="/register" element={<Register />} />
        <Route path="/s/:token" element={<ShareView />} />
        <Route
          path="/"
          element={
            <RequireAuth>
              <Drive />
            </RequireAuth>
          }
        />
        <Route
          path="/trash"
          element={
            <RequireAuth>
              <Drive mode="trash" />
            </RequireAuth>
          }
        />
        <Route
          path="/starred"
          element={
            <RequireAuth>
              <Drive mode="starred" />
            </RequireAuth>
          }
        />
        <Route
          path="/admin"
          element={
            <RequireAuth>
              <Admin />
            </RequireAuth>
          }
        />
        <Route
          path="/settings"
          element={
            <RequireAuth>
              <Settings />
            </RequireAuth>
          }
        />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
      <Toasts />
      <UploadPanel />
    </BrowserRouter>
  );
}
