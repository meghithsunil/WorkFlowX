const VARIANT_CLASSES = {
  primary:
    "bg-brand-aqua hover:bg-brand-aqua-hover active:bg-brand-aqua-active text-white border border-transparent",
  secondary:
    "bg-white hover:bg-surface-subtle text-ink border border-surface-line",
  accent:
    "bg-brand-aqua-soft hover:bg-brand-aqua-border text-brand-ocean border border-brand-aqua-border",
  danger:
    "bg-rose-700 hover:bg-rose-800 text-white border border-transparent",
  success:
    "bg-emerald-700 hover:bg-emerald-800 text-white border border-transparent",
  ghost:
    "bg-transparent hover:bg-surface-subtle text-ink border border-transparent",
};

const SIZE_CLASSES = {
  sm: "px-3 py-1.5 text-xs gap-1.5 min-h-[34px] sm:min-h-[30px]",
  md: "px-4 py-2 text-sm gap-2 min-h-[40px] sm:min-h-[38px]",
  lg: "px-5 py-2.5 text-sm gap-2 min-h-[44px]",
};

export default function Button({
  type = "button",
  variant = "primary",
  size = "md",
  loading = false,
  disabled = false,
  className = "",
  children,
  ...props
}) {
  const variantStyle = VARIANT_CLASSES[variant] || VARIANT_CLASSES.primary;
  const sizeStyle = SIZE_CLASSES[size] || SIZE_CLASSES.md;

  return (
    <button
      type={type}
      disabled={disabled || loading}
      className={`inline-flex items-center justify-center rounded-lg font-medium transition-all duration-150 active:scale-[0.98] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-aqua focus-visible:ring-offset-2 disabled:opacity-50 disabled:cursor-not-allowed disabled:active:scale-100 ${variantStyle} ${sizeStyle} ${className}`}
      {...props}
    >
      {children}
    </button>
  );
}
