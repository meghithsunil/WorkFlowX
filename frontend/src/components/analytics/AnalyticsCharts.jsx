import { Card } from "../ui/Card";

const DATE_RANGES = [7, 30, 90];

export function DateRangeSelector({ value, onChange, disabled = false }) {
  return (
    <div
      role="group"
      aria-label="Analytics date range"
      className="inline-flex rounded-lg border border-surface-line bg-surface-card p-0.5 shadow-card shrink-0"
    >
      {DATE_RANGES.map((days) => {
        const active = value === days;
        return (
          <button
            key={days}
            type="button"
            disabled={disabled}
            aria-pressed={active}
            onClick={() => onChange(days)}
            className={`px-3 py-1.5 rounded-md text-xs font-medium transition-colors disabled:opacity-50 ${
              active
                ? "bg-brand-aqua text-white shadow-sm"
                : "text-ink-muted hover:bg-brand-aqua-tint hover:text-brand-ocean"
            }`}
          >
            {days}d
          </button>
        );
      })}
    </div>
  );
}

export function StatusDistributionChart({
  title,
  items,
  emptyMessage = "No records to display yet.",
}) {
  const total = items.reduce((sum, item) => sum + (Number(item.value) || 0), 0);

  return (
    <Card className="wfx-page-enter p-4 sm:p-5 space-y-4 min-w-0">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-sm font-semibold text-ink">{title}</h2>
        <span className="text-xs text-ink-muted">
          Total: <strong className="text-ink tabular-nums">{total}</strong>
        </span>
      </div>

      {total === 0 ? (
        <p className="text-xs text-ink-muted py-4 text-center">{emptyMessage}</p>
      ) : (
        <>
          <div
            role="img"
            aria-label={`${title}: ${items
              .map((i) => `${i.label} ${i.value}`)
              .join(", ")}`}
            className="w-full h-3 rounded-full bg-surface-subtle overflow-hidden flex"
          >
            {items.map((item) => {
              const count = Number(item.value) || 0;
              if (count <= 0) return null;
              const pct = (count / total) * 100;
              return (
                <div
                  key={item.key}
                  style={{ width: `${pct}%` }}
                  className={`${item.barClass} h-full transition-all`}
                  title={`${item.label}: ${count} (${Math.round(pct)}%)`}
                />
              );
            })}
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-3 gap-2.5">
            {items.map((item) => {
              const count = Number(item.value) || 0;
              const pct = total > 0 ? Math.round((count / total) * 100) : 0;
              return (
                <div
                  key={item.key}
                  className="flex items-center justify-between gap-2 rounded-lg border border-surface-line bg-surface-canvas px-3 py-2 min-w-0"
                >
                  <div className="flex items-center gap-2 min-w-0">
                    <span
                      className={`w-2.5 h-2.5 rounded-full shrink-0 ${item.barClass}`}
                      aria-hidden="true"
                    />
                    <span className="text-xs text-ink truncate">
                      {item.label}
                    </span>
                  </div>
                  <div className="text-right shrink-0 tabular-nums">
                    <span className="text-xs font-semibold text-ink">
                      {count}
                    </span>
                    <span className="text-[11px] text-ink-muted ml-1">
                      {pct}%
                    </span>
                  </div>
                </div>
              );
            })}
          </div>
        </>
      )}
    </Card>
  );
}

export function HorizontalBarChart({
  title,
  subtitle,
  items,
  emptyMessage = "No breakdown data available.",
}) {
  const maxVal = items.reduce((m, item) => Math.max(m, Number(item.total) || 0), 0);

  return (
    <Card className="wfx-page-enter p-4 sm:p-5 space-y-4 min-w-0">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-sm font-semibold text-ink">{title}</h2>
        {subtitle && <span className="text-xs text-ink-muted">{subtitle}</span>}
      </div>

      {items.length === 0 ? (
        <p className="text-xs text-ink-muted py-4 text-center">{emptyMessage}</p>
      ) : (
        <div className="space-y-3">
          {items.map((item) => {
            const total = Number(item.total) || 0;
            const widthPct = maxVal > 0 ? Math.max(2, (total / maxVal) * 100) : 0;
            return (
              <div
                key={item.department_id || "unassigned"}
                className="space-y-1.5 min-w-0"
              >
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                  <span className="font-medium text-ink truncate min-w-0">
                    {item.department_name}
                  </span>
                  <span className="text-ink-muted shrink-0 tabular-nums">
                    <strong className="text-ink">{total}</strong> total
                    {item.pending > 0 ? ` · ${item.pending} pending` : ""}
                    {item.approved > 0 ? ` · ${item.approved} approved` : ""}
                    {item.rejected > 0 ? ` · ${item.rejected} rejected` : ""}
                  </span>
                </div>
                <div
                  role="img"
                  aria-label={`${item.department_name}: ${total} total requests, ${item.pending} pending, ${item.approved} approved, ${item.rejected} rejected`}
                  className="w-full h-2.5 rounded-full bg-surface-subtle overflow-hidden"
                >
                  <div
                    style={{ width: `${widthPct}%` }}
                    className="h-full rounded-full bg-brand-aqua transition-all"
                  />
                </div>
              </div>
            );
          })}
        </div>
      )}
    </Card>
  );
}

export function DailyTrendChart({
  title,
  data,
  color = "#398A91",
  fillColor = "#D5EBEB",
  emptyMessage = "No activity recorded in this period.",
}) {
  const safeData = Array.isArray(data) ? data : [];
  const total = safeData.reduce((sum, pt) => sum + (Number(pt.count) || 0), 0);
  const maxCount = safeData.reduce(
    (m, pt) => Math.max(m, Number(pt.count) || 0),
    0
  );

  const width = 600;
  const height = 160;
  const padX = 12;
  const padTop = 14;
  const padBottom = 18;
  const innerW = width - padX * 2;
  const innerH = height - padTop - padBottom;
  const barGap = safeData.length > 45 ? 1 : 2;
  const barW =
    safeData.length > 0
      ? Math.max(2, (innerW - barGap * (safeData.length - 1)) / safeData.length)
      : 0;

  const firstLabel = safeData[0]?.date || "";
  const midLabel = safeData[Math.floor(safeData.length / 2)]?.date || "";
  const lastLabel = safeData[safeData.length - 1]?.date || "";

  return (
    <Card className="p-4 sm:p-5 space-y-3 min-w-0">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-sm font-semibold text-ink">{title}</h2>
        <div className="text-xs text-ink-muted tabular-nums">
          Total: <strong className="text-ink">{total}</strong>
          {maxCount > 0 && (
            <span className="ml-2">
              Peak: <strong className="text-ink">{maxCount}</strong>/day
            </span>
          )}
        </div>
      </div>

      {total === 0 ? (
        <p className="text-xs text-ink-muted py-8 text-center">{emptyMessage}</p>
      ) : (
        <div className="w-full overflow-hidden">
          <svg
            viewBox={`0 0 ${width} ${height}`}
            className="w-full h-40 block"
            role="img"
            aria-label={`${title}. Total ${total} across ${safeData.length} days. Peak ${maxCount} in a single day.`}
          >
            <title>{title}</title>
            <desc>
              Daily count bar chart from {firstLabel} to {lastLabel} with a total
              of {total} and peak of {maxCount}.
            </desc>
            <line
              x1={padX}
              y1={padTop + innerH}
              x2={width - padX}
              y2={padTop + innerH}
              stroke="#E2EAED"
              strokeWidth="1"
            />
            <line
              x1={padX}
              y1={padTop}
              x2={width - padX}
              y2={padTop}
              stroke="#EBF2F4"
              strokeWidth="1"
              strokeDasharray="4 4"
            />
            {safeData.map((pt, idx) => {
              const val = Number(pt.count) || 0;
              const barH = maxCount > 0 ? (val / maxCount) * innerH : 0;
              const x = padX + idx * (barW + barGap);
              const y = padTop + innerH - barH;
              return (
                <g key={pt.date}>
                  <rect
                    x={x}
                    y={val > 0 ? y : padTop + innerH - 2}
                    width={barW}
                    height={val > 0 ? barH : 2}
                    rx={Math.min(3, barW / 2)}
                    fill={val > 0 ? color : fillColor}
                  >
                    <title>
                      {pt.date}: {val}
                    </title>
                  </rect>
                </g>
              );
            })}
          </svg>
          <div className="flex items-center justify-between text-[11px] text-ink-muted px-1 tabular-nums">
            <span>{firstLabel}</span>
            <span className="hidden sm:inline">{midLabel}</span>
            <span>{lastLabel}</span>
          </div>
        </div>
      )}
    </Card>
  );
}
