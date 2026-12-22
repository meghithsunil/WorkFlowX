import { useEffect, useId } from "react";
import { X } from "lucide-react";

const SIZE_CLASSES = {
  sm: "max-w-sm",
  md: "max-w-md",
  lg: "max-w-lg",
  xl: "max-w-2xl",
};

export default function Modal({
  open,
  title,
  onClose,
  disableClose = false,
  size = "md",
  footer,
  children,
}) {
  const titleId = useId();
  const maxWidth = SIZE_CLASSES[size] || SIZE_CLASSES.md;

  useEffect(() => {
    if (!open || disableClose || !onClose) return undefined;
    const onKeyDown = (e) => {
      if (e.key === "Escape") {
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, disableClose, onClose]);

  if (!open) return null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
      className="wfx-backdrop-enter fixed inset-0 z-50 bg-brand-ocean/55 flex items-center justify-center p-4"
    >
      <div
        className={`wfx-modal-enter w-full ${maxWidth} max-h-[90dvh] flex flex-col bg-surface-card rounded-xl border border-surface-line shadow-xl overflow-hidden`}
      >
        <div className="px-5 sm:px-6 py-4 border-b border-surface-line flex items-center justify-between gap-3 shrink-0">
          <h2
            id={titleId}
            className="text-base font-semibold text-ink truncate"
          >
            {title}
          </h2>
          {onClose && (
            <button
              type="button"
              disabled={disableClose}
              onClick={onClose}
              aria-label="Close dialog"
              className="p-1.5 rounded-lg text-ink-muted hover:bg-surface-subtle hover:text-ink disabled:opacity-50 shrink-0 transition-colors"
            >
              <X className="w-4 h-4" />
            </button>
          )}
        </div>

        <div className="px-5 sm:px-6 py-4 overflow-y-auto flex-1 text-sm text-ink">
          {children}
        </div>

        {footer && (
          <div className="px-5 sm:px-6 py-4 border-t border-surface-line bg-surface-canvas flex flex-wrap justify-end gap-2 shrink-0">
            {footer}
          </div>
        )}
      </div>
    </div>
  );
}
