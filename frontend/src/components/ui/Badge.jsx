const VARIANT_CLASSES = {
  neutral: "bg-surface-subtle text-ink border-surface-line",
  brand: "bg-brand-aqua-soft text-brand-ocean border-brand-aqua-border",
  ocean: "bg-brand-ocean text-white border-brand-ocean",
  success: "bg-emerald-50 text-emerald-800 border-emerald-200",
  warning: "bg-amber-50 text-amber-800 border-amber-200",
  danger: "bg-rose-50 text-rose-800 border-rose-200",
  info: "bg-brand-aqua-tint text-brand-aqua-hover border-brand-aqua-border",
};

const DOT_CLASSES = {
  neutral: "bg-ink-muted",
  brand: "bg-brand-aqua",
  ocean: "bg-brand-aqua-soft",
  success: "bg-emerald-600",
  warning: "bg-amber-500",
  danger: "bg-rose-600",
  info: "bg-brand-aqua",
};

export default function Badge({
  variant = "neutral",
  dot = false,
  className = "",
  children,
}) {
  const style = VARIANT_CLASSES[variant] || VARIANT_CLASSES.neutral;
  const dotColor = DOT_CLASSES[variant] || DOT_CLASSES.neutral;

  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium whitespace-nowrap ${style} ${className}`}
    >
      {dot && (
        <span
          className={`w-1.5 h-1.5 rounded-full shrink-0 ${dotColor}`}
          aria-hidden="true"
        />
      )}
      {children}
    </span>
  );
}
