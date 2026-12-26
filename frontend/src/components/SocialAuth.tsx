import React, { useEffect, useRef, useState } from "react";
import { api } from "../lib/api";
import { useStore } from "../store";

interface AuthConfig {
  google_client_id: string;
  google_login: boolean;
  telegram_login: boolean;
  telegram_bot_name: string;
}

declare global {
  interface Window {
    google?: {
      accounts: {
        id: {
          initialize: (opts: { client_id: string; callback: (response: { credential: string }) => void }) => void;
          renderButton: (parent: HTMLElement, opts: Record<string, string | number>) => void;
        };
      };
    };
    Telegram?: {
      LoginWidget: (opts: {
        bot_username: string;
        data_onauth?: (user: Record<string, unknown>) => void;
        request_access?: (access: boolean) => void;
        onerror?: (error: unknown) => void;
      }) => void;
    };
  }
}

/**
 * Google Sign-In and Telegram Login buttons.
 *
 * Both providers are optional: the server only advertises them when the
 * matching credentials are configured, so the buttons simply disappear when
 * the feature is not available.
 */
export default function SocialAuth({ compact = false }: { compact?: boolean }) {
  const { socialLogin, toast } = useStore();
  const [config, setConfig] = useState<AuthConfig | null>(null);
  const googleRef = useRef<HTMLDivElement>(null);
  const telegramRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let cancelled = false;
    api<AuthConfig>("/auth/config")
      .then((cfg) => {
        if (!cancelled) setConfig(cfg);
      })
      .catch(() => setConfig(null));
    return () => {
      cancelled = true;
    };
  }, []);

  // ------------------------------------------------------------------ Google
  useEffect(() => {
    if (!config?.google_login || !googleRef.current) return;
    const clientId = config.google_client_id;
    const existing = document.querySelector<HTMLScriptElement>("script[data-sv-google]");
    const start = () => {
      const google = window.google;
      if (!google || !googleRef.current) return;
      google.accounts.id.initialize({
        client_id: clientId,
        callback: (response: { credential: string }) => {
          void socialLogin("google", { credential: response.credential }).catch((err) =>
            toast("error", err instanceof Error ? err.message : "Google sign-in failed")
          );
        },
      });
      google.accounts.id.renderButton(googleRef.current, {
        theme: document.documentElement.classList.contains("dark") ? "filled_black" : "outline",
        size: "large",
        width: Math.min(320, Math.max(240, googleRef.current.clientWidth || 300)),
      });
    };
    if (existing && window.google) {
      start();
      return;
    }
    const script = existing ?? document.createElement("script");
    script.src = "https://accounts.google.com/gsi/client";
    script.async = true;
    script.defer = true;
    script.dataset.svGoogle = "1";
    script.addEventListener("load", start);
    if (!existing) document.head.appendChild(script);
    return () => script.removeEventListener("load", start);
  }, [config, socialLogin, toast]);

  // ---------------------------------------------------------------- Telegram
  useEffect(() => {
    if (!config?.telegram_login || !telegramRef.current) return;
    const botName = config.telegram_bot_name;
    const start = () => {
      const Telegram = window.Telegram;
      if (!Telegram || !telegramRef.current) return;
      Telegram.LoginWidget({
        bot_username: botName,
        data_onauth: (user: Record<string, unknown>) => {
          void socialLogin("telegram", user).catch((err) =>
            toast("error", err instanceof Error ? err.message : "Telegram sign-in failed")
          );
        },
        request_access: () => undefined,
      });
    };
    const existing = document.querySelector<HTMLScriptElement>("script[data-sv-telegram]");
    if (existing && window.Telegram) {
      start();
      return;
    }
    const script = existing ?? document.createElement("script");
    script.src = "https://telegram.org/js/telegram-widget.js?23";
    script.async = true;
    script.defer = true;
    script.dataset.svTelegram = "1";
    script.addEventListener("load", start);
    if (!existing) document.head.appendChild(script);
    return () => script.removeEventListener("load", start);
  }, [config, socialLogin, toast]);

  if (!config || (!config.google_login && !config.telegram_login)) return null;

  return (
    <div className={compact ? "mt-4" : "mt-6"}>
      <div className="my-4 flex items-center gap-3 text-xs text-slate-400">
        <span className="h-px flex-1 bg-slate-200 dark:bg-slate-700" />
        or continue with
        <span className="h-px flex-1 bg-slate-200 dark:bg-slate-700" />
      </div>
      <div className="flex flex-col items-center gap-3">
        {config.google_login && (
          <div ref={googleRef} className="flex min-h-[44px] items-center justify-center" />
        )}
        {config.telegram_login && (
          <div ref={telegramRef} className="flex min-h-[44px] items-center justify-center" />
        )}
      </div>
    </div>
  );
}
