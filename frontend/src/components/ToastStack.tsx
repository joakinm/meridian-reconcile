import { CheckCircle2, Info, ShieldAlert, X, XCircle } from "lucide-react";
import type { ToastMessage } from "../types/api";

interface ToastStackProps {
  toasts: ToastMessage[];
  onDismiss: (id: string) => void;
}

const BORDER_STYLE = {
  success: "border-l-emerald-600",
  warning: "border-l-amber-500",
  error: "border-l-rose-600",
  info: "border-l-[#0F6CBD]"
};

export function ToastStack({ toasts, onDismiss }: ToastStackProps) {
  if (toasts.length === 0) return null;

  return (
    <div
      className="fixed bottom-4 right-4 z-50 flex w-full max-w-sm flex-col gap-2"
      role="status"
      aria-live="polite"
    >
      {toasts.map((toast) => (
        <div
          key={toast.id}
          className={`flex items-start gap-2.5 rounded border border-[#E0E0E0] border-l-4 bg-white p-3 shadow-md ${BORDER_STYLE[toast.tone]}`}
        >
          <div className="mt-0.5 shrink-0">
            {toast.tone === "success" && <CheckCircle2 className="h-4 w-4 text-emerald-600" />}
            {toast.tone === "warning" && <ShieldAlert className="h-4 w-4 text-amber-600" />}
            {toast.tone === "error" && <XCircle className="h-4 w-4 text-rose-600" />}
            {toast.tone === "info" && <Info className="h-4 w-4 text-[#0F6CBD]" />}
          </div>
          <div className="min-w-0 flex-1">
            <p className="text-xs font-semibold text-[#242424]">{toast.title}</p>
            {toast.description && (
              <p className="mt-0.5 text-xs text-[#616161] leading-relaxed">{toast.description}</p>
            )}
          </div>
          <button
            type="button"
            onClick={() => onDismiss(toast.id)}
            className="rounded p-0.5 text-[#616161] hover:bg-slate-100 hover:text-[#242424]"
            aria-label="Dismiss notification"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      ))}
    </div>
  );
}
