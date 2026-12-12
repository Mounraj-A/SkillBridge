import { AlertCircle, CheckCircle2, Info, X } from "lucide-react";
import { useTranslation } from "react-i18next";

import { ToastVariant, useToastStore } from "./toastStore";

const VARIANT_STYLES: Record<ToastVariant, string> = {
  success: "border-emerald-300 bg-emerald-50 text-emerald-950",
  error: "border-rose-300 bg-rose-50 text-rose-950",
  warning: "border-amber-300 bg-amber-50 text-amber-950",
  info: "border-blue-300 bg-blue-50 text-blue-950",
};

function ToastIcon({ variant }: { variant: ToastVariant }) {
  if (variant === "success") {
    return <CheckCircle2 className="h-5 w-5 shrink-0 text-emerald-700" aria-hidden="true" />;
  }
  if (variant === "error" || variant === "warning") {
    return <AlertCircle className="h-5 w-5 shrink-0 text-rose-700" aria-hidden="true" />;
  }
  return <Info className="h-5 w-5 shrink-0 text-blue-700" aria-hidden="true" />;
}

export function ToastContainer() {
  const { t } = useTranslation();
  const { toasts, dismissToast } = useToastStore();

  if (toasts.length === 0) {
    return null;
  }

  return (
    <div
      aria-live="polite"
      className="pointer-events-none fixed bottom-20 right-4 z-50 flex w-[calc(100vw-2rem)] max-w-md flex-col gap-2 md:bottom-4"
    >
      {toasts.map((toast) => (
        <div
          key={toast.id}
          role="alert"
          className={`pointer-events-auto rounded-xl border p-4 shadow-lg ${VARIANT_STYLES[toast.variant]}`}
        >
          <div className="flex items-start gap-3">
            <ToastIcon variant={toast.variant} />
            <div className="min-w-0 flex-1">
              <p className="text-sm font-bold">{toast.title}</p>
              <p className="mt-0.5 text-sm">{toast.message}</p>
              {(toast.traceId || toast.code || toast.status) && (
                <details className="mt-2 text-xs opacity-90">
                  <summary className="cursor-pointer font-semibold underline">
                    {t("common.details")}
                  </summary>
                  <div className="mt-1 space-y-0.5 rounded-lg bg-white/70 p-2 font-mono text-[11px] text-slate-800">
                    {toast.status && <p>HTTP: {toast.status}</p>}
                    {toast.code && <p>Code: {toast.code}</p>}
                    {toast.traceId && (
                      <p className="break-all">
                        {t("common.traceId")}: {toast.traceId}
                      </p>
                    )}
                  </div>
                </details>
              )}
            </div>
            <button
              type="button"
              onClick={() => dismissToast(toast.id)}
              aria-label="Close notification"
              className="rounded-lg p-1 hover:bg-black/5"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>
        </div>
      ))}
    </div>
  );
}
