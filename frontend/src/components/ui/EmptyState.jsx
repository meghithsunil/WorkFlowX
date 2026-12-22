export default function EmptyState({
  icon: Icon,
  title,
  description,
  action,
  className = "",
}) {
  return (
    <div
      className={`wfx-page-enter p-8 text-center flex flex-col items-center justify-center gap-2 ${className}`}
    >
      {Icon && (
        <div className="w-10 h-10 rounded-full bg-brand-aqua-soft text-brand-ocean flex items-center justify-center mb-1">
          <Icon className="w-5 h-5" aria-hidden="true" />
        </div>
      )}
      {title && <p className="text-sm font-semibold text-ink">{title}</p>}
      {description && (
        <p className="text-xs text-ink-muted max-w-sm">{description}</p>
      )}
      {action && <div className="mt-2">{action}</div>}
    </div>
  );
}
