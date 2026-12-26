import React, { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Loader2 } from "lucide-react";
import { useStore } from "../store";
import { AuthShell } from "./Login";
import SocialAuth from "../components/SocialAuth";

function strength(pw: string): { score: number; label: string } {
  let score = 0;
  if (pw.length >= 8) score += 1;
  if (pw.length >= 12) score += 1;
  if (/[A-Z]/.test(pw) && /[a-z]/.test(pw)) score += 1;
  if (/\d/.test(pw)) score += 1;
  if (/[^A-Za-z0-9]/.test(pw)) score += 1;
  const labels = ["too weak", "weak", "fair", "good", "strong", "excellent"];
  return { score, label: labels[Math.min(score, 5)] };
}

export default function Register() {
  const { register, toast } = useStore();
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [busy, setBusy] = useState(false);
  const pw = useMemo(() => strength(password), [password]);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy) return;
    if (password !== confirm) {
      toast("error", "Passwords do not match");
      return;
    }
    setBusy(true);
    try {
      await register(email, password, name);
      navigate("/");
    } catch (err) {
      toast("error", err instanceof Error ? err.message : "Registration failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <AuthShell>
      <h1 className="text-2xl font-bold">Create your vault</h1>
      <p className="mt-1 text-sm text-slate-500">Free, private, and yours alone</p>
      <form onSubmit={submit} className="mt-6 space-y-4">
        <div>
          <label className="mb-1 block text-sm font-medium" htmlFor="name">
            Display name <span className="text-slate-400">(optional)</span>
          </label>
          <input id="name" className="input" value={name} onChange={(e) => setName(e.target.value)} placeholder="KartiK" />
        </div>
        <div>
          <label className="mb-1 block text-sm font-medium" htmlFor="email">
            Email
          </label>
          <input
            id="email"
            type="email"
            className="input"
            autoComplete="email"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="you@example.com"
          />
        </div>
        <div>
          <label className="mb-1 block text-sm font-medium" htmlFor="password">
            Password
          </label>
          <input
            id="password"
            type="password"
            className="input"
            autoComplete="new-password"
            required
            minLength={8}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder="At least 8 characters"
          />
          {password && (
            <div className="mt-1.5 flex items-center gap-2">
              <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-slate-200 dark:bg-slate-800">
                <div
                  className={`h-full rounded-full transition-all ${
                    pw.score <= 1 ? "bg-red-500" : pw.score <= 3 ? "bg-amber-500" : "bg-emerald-500"
                  }`}
                  style={{ width: `${(pw.score / 5) * 100}%` }}
                />
              </div>
              <span className="text-xs text-slate-500">{pw.label}</span>
            </div>
          )}
        </div>
        <div>
          <label className="mb-1 block text-sm font-medium" htmlFor="confirm">
            Confirm password
          </label>
          <input
            id="confirm"
            type="password"
            className="input"
            autoComplete="new-password"
            required
            value={confirm}
            onChange={(e) => setConfirm(e.target.value)}
            placeholder="Repeat password"
          />
        </div>
        <button className="btn-primary w-full" disabled={busy}>
          {busy && <Loader2 size={16} className="animate-spin" />} Create account
        </button>
      </form>
      <SocialAuth />
      <p className="mt-5 text-center text-sm text-slate-500">
        Already have an account?{" "}
        <Link className="font-medium text-brand-600 hover:underline" to="/login">
          Sign in
        </Link>
      </p>
    </AuthShell>
  );
}
