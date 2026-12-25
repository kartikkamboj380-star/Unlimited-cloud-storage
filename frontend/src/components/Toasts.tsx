import { CheckCircle2, Info, X, XCircle } from "lucide-react";
import { useStore } from "../store";

export default function Toasts() {
  const { toasts, dismissToast } = useStore();
  if (toasts.length === 0) return null;
  return (
    <div className="pointer-events-none fixed bottom-4 left-1/2 z-[100] flex w-[min(92vw,420px)] -translate-x-1/2 flex-col gap-2">
      {toasts.map((t) => (
        <div
          key={t.id}
          className={`pointer-events-auto flex items-center gap-3 rounded-xl px-4 py-3 text-sm shadow-lg ${
            t.kind === "success"
              ? "bg-emerald-600 text-white"
              : t.kind === "error"
                ? "bg-red-600 text-white"
                : "bg-slate-800 text-white dark:bg-slate-700"
          }`}
        >
          {t.kind === "success" ? (
            <CheckCircle2 size={18} className="shrink-0" />
          ) : t.kind === "error" ? (
            <XCircle size={18} className="shrink-0" />
          ) : (
            <Info size={18} className="shrink-0" />
          )}
          <span className="min-w-0 flex-1 break-words">{t.message}</span>
          <button onClick={() => dismissToast(t.id)} aria-label="Dismiss">
            <X size={16} />
          </button>
        </div>
      ))}
    </div>
  );
}
