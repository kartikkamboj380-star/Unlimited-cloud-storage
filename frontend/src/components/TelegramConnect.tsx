import { useEffect, useState } from "react";
import { CheckCircle2, Loader2, Send, ShieldCheck, X } from "lucide-react";
import { useStore } from "../store";
import {
  clearSession,
  completeLogin,
  hasDirectSession,
  rememberOnDevice,
  requestLoginCode,
  setRememberOnDevice,
  storedPhone,
} from "../lib/telegram/session";

/**
 * Lets the user connect their own Telegram account.
 *
 * With a connected account the uploads travel straight from the device into
 * Telegram - the application server is not part of the transfer.
 */
export default function TelegramConnect() {
  const { toast } = useStore();
  const [connected, setConnected] = useState(hasDirectSession());
  const [phone, setPhone] = useState(storedPhone());
  const [code, setCode] = useState("");
  const [password, setPassword] = useState("");
  const [needPassword, setNeedPassword] = useState(false);
  const [hash, setHash] = useState("");
  const [busy, setBusy] = useState(false);
  const [remember, setRemember] = useState(rememberOnDevice());

  useEffect(() => {
    setConnected(hasDirectSession());
  }, []);

  const send = async () => {
    setBusy(true);
    try {
      const codeHash = await requestLoginCode(phone);
      setHash(codeHash);
      toast("info", "Telegram sent a login code to your phone");
    } catch (err) {
      toast("error", err instanceof Error ? err.message : "Could not send the code");
    } finally {
      setBusy(false);
    }
  };

  const signIn = async () => {
    setBusy(true);
    try {
      await completeLogin(phone, code, hash, password || undefined);
      setConnected(true);
      setCode("");
      setPassword("");
      toast("success", "Telegram connected - uploads now go straight to Telegram");
    } catch (err) {
      const message = err instanceof Error ? err.message : "Login failed";
      if (message.toLowerCase().includes("two factor")) setNeedPassword(true);
      toast("error", message);
    } finally {
      setBusy(false);
    }
  };

  if (connected) {
    return (
      <div className="card mt-4 p-5">
        <h2 className="font-semibold">Direct upload</h2>
        <p className="mt-2 flex items-center gap-2 text-sm text-emerald-600 dark:text-emerald-400">
          <CheckCircle2 size={16} /> Telegram is connected - files travel directly from this device
          into your private channel.
        </p>
        <label className="mt-4 flex items-center gap-2 text-xs text-slate-500">
          <input
            type="checkbox"
            checked={remember}
            onChange={(e) => {
              setRemember(e.target.checked);
              setRememberOnDevice(e.target.checked);
            }}
          />
          Remember this device (the session is a credential - it stays in this tab otherwise)
        </label>
        <button
          className="btn-ghost mt-4 text-sm"
          onClick={() => {
            clearSession();
            setRememberOnDevice(false);
            setRemember(false);
            setConnected(false);
            toast("info", "Telegram disconnected");
          }}
        >
          Disconnect
        </button>
      </div>
    );
  }

  return (
    <div className="card mt-4 p-5">
      <h2 className="font-semibold">Direct upload</h2>
      <p className="mt-1 text-sm text-slate-500">
        Connect your own Telegram account to upload files straight from this device into your
        private channel. The application server then never handles the file bytes.
      </p>
      <div className="mt-3 space-y-2">
        <label className="block text-xs font-medium text-slate-500">Phone number</label>
        <input
          className="input"
          placeholder="+49 151 12345678"
          value={phone}
          onChange={(e) => setPhone(e.target.value)}
          autoComplete="tel"
        />
        <button className="btn-secondary mt-1" onClick={() => void send()} disabled={busy || !phone}>
          {busy ? <Loader2 size={16} className="animate-spin" /> : <Send size={16} />}
          Send login code
        </button>
        <label className="block text-xs font-medium text-slate-500">Login code</label>
        <input
          className="input"
          placeholder="12345"
          value={code}
          onChange={(e) => setCode(e.target.value)}
          inputMode="numeric"
        />
        {needPassword && (
          <>
            <label className="block text-xs font-medium text-slate-500">Two factor password</label>
            <input
              className="input"
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </>
        )}
        <label className="flex items-center gap-2 text-xs text-slate-500">
          <input
            type="checkbox"
            checked={remember}
            onChange={(e) => {
              setRemember(e.target.checked);
              setRememberOnDevice(e.target.checked);
            }}
          />
          Remember this device (the session is a credential - it stays in this tab otherwise)
        </label>
        <button
          className="btn-primary mt-1"
          onClick={() => void signIn()}
          disabled={busy || !code || !phone}
        >
          {busy ? <Loader2 size={16} className="animate-spin" /> : <ShieldCheck size={16} />}
          Connect
        </button>
      </div>
    </div>
  );
}
