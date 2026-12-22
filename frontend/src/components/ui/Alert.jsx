import { AlertCircle, AlertTriangle, CheckCircle2, Info, X } from "lucide-react";

const VARIANT_CONFIG = {
  error: {
    container: "bg-rose-50 border-rose-200 text-rose-800",
    icon: AlertCircle,
    iconColor: "text-rose-600",
    dismiss: "text-rose-600 hover:bg-rose-100",
  },
  success: {
    container: "bg-emerald-50 border-emerald-200 text-emerald-800",
    icon: CheckCircle2,
    iconColor: "text-emerald-600",
    dismiss: "text-emerald-600 hover:bg-emerald-100",
  },
  warning: {
    container: "bg-amber-50 border-amber-200 text-amber-900",
    icon: AlertTriangle,
    iconColor: "text-amber-600",
    dismiss: "text-amber-700 hover:bg-amber-100",
  },
  info: {
    container: "bg-brand-aqua-tint border-brand-aqua-border text-brand-ocean",
    icon: Info,
    iconColor: "text-brand-aqua",
    dismiss: "text-brand-aqua-hover hover:bg-brand-aqua-soft",
  },
};

export default function Alert({
  variant = "info",
  title,
  onDismiss,
  className = "",
  children,
}) {
  const cfg = VARIANT_CONFIG[variant] || VARIANT_CONFIG.info;
  const Icon = cfg.icon;

  return (
    <div
      role={variant === "error" ? "alert" : "status"}
      className={`rounded-lg border p-3 sm:p-3.5 flex items-start justify-between gap-3 text-sm ${cfg.container} ${className}`}
    >
      <div className="flex items-start gap-2.5 min-w-0">
        <Icon className={`w-4 h-4 shrink-0 mt-0.5 ${cfg.iconColor}`} />
        <div className="min-w-0 break-words">
          {title && <p className="font-semibold text-xs mb-0.5">{title}</p>}
          <div className="text-xs sm:text-sm">{children}</div>
        </div>
      </div>
      {onDismiss && (
        <button
          type="button"
          onClick={onDismiss}
          aria-label="Dismiss message"
          className={`p-1 rounded-md shrink-0 transition-colors ${cfg.dismiss}`}
        >
          <X className="w-4 h-4" />
        </button>
      )}
    </div>
  );
}
