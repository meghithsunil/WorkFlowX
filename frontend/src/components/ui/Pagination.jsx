import Button from "./Button";

export default function Pagination({
  page,
  totalPages,
  total,
  onPageChange,
  disabled = false,
  className = "",
}) {
  const safeTotalPages = Math.max(1, totalPages || 1);

  return (
    <div
      className={`flex flex-wrap items-center justify-between gap-3 text-xs text-ink-muted ${className}`}
    >
      <span>
        {total !== undefined && total !== null && (
          <>
            Total: <strong className="text-ink tabular-nums">{total}</strong>{" "}
            &middot;{" "}
          </>
        )}
        Page <strong className="text-ink tabular-nums">{page}</strong> of{" "}
        <strong className="text-ink tabular-nums">{safeTotalPages}</strong>
      </span>
      <div className="flex items-center gap-2">
        <Button
          variant="secondary"
          size="sm"
          disabled={disabled || page <= 1}
          onClick={() => onPageChange(Math.max(1, page - 1))}
        >
          Previous
        </Button>
        <Button
          variant="secondary"
          size="sm"
          disabled={disabled || page >= safeTotalPages}
          onClick={() => onPageChange(Math.min(safeTotalPages, page + 1))}
        >
          Next
        </Button>
      </div>
    </div>
  );
}
