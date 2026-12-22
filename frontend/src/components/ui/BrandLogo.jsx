const ICON_SIZES = {
  sm: "w-8 h-8",
  md: "w-10 h-10",
  lg: "w-12 h-12",
};

const TEXT_SIZES = {
  sm: "text-lg",
  md: "text-xl",
  lg: "text-2xl",
};

export function BrandIcon({ variant = "light", size = "md", className = "" }) {
  const isDark = variant === "dark";
  const sizeClass = ICON_SIZES[size] || ICON_SIZES.md;

  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 40 40"
      fill="none"
      aria-hidden="true"
      className={`${sizeClass} shrink-0 ${className}`.trim()}
    >
      <rect
        width="40"
        height="40"
        rx="10"
        fill={isDark ? "#294653" : "#203744"}
      />
      <rect
        x="0.75"
        y="0.75"
        width="38.5"
        height="38.5"
        rx="9.25"
        stroke={isDark ? "#D5EBEB" : "#398A91"}
        strokeOpacity={isDark ? "0.35" : "0.45"}
        strokeWidth="1.5"
      />
      {/* Geometric W workflow path */}
      <path
        d="M7.5 13L11.75 26.5L16.25 16.5L20.75 26.5L25 13"
        stroke="#F5F9FA"
        strokeWidth="2.6"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      {/* Interlocking X approval node */}
      <path
        d="M23.5 13L32.5 26.5M32.5 13L23.5 26.5"
        stroke={isDark ? "#D5EBEB" : "#398A91"}
        strokeWidth="2.6"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      {/* Connected workflow node accents */}
      <circle cx="7.5" cy="13" r="1.6" fill="#D5EBEB" />
      <circle cx="16.25" cy="16.5" r="1.5" fill="#D5EBEB" />
      <circle
        cx="32.5"
        cy="13"
        r="1.75"
        fill={isDark ? "#398A91" : "#D5EBEB"}
      />
    </svg>
  );
}

export default function BrandLogo({
  variant = "light",
  size = "md",
  subtitle = "",
  animate = false,
  className = "",
}) {
  const isDark = variant === "dark";
  const textSizeClass = TEXT_SIZES[size] || TEXT_SIZES.md;

  return (
    <div
      className={`inline-flex items-center gap-3 min-w-0 ${
        animate ? "wfx-logo-enter" : ""
      } ${className}`.trim()}
    >
      <BrandIcon variant={variant} size={size} />
      <div className="min-w-0">
        <span
          className={`block font-bold tracking-tight leading-none ${textSizeClass} ${
            isDark ? "text-white" : "text-brand-ocean"
          }`}
        >
          WorkFlow
          <span className={isDark ? "text-brand-aqua-soft" : "text-brand-aqua"}>
            X
          </span>
        </span>
        {subtitle && (
          <span
            className={`block text-[11px] font-medium tracking-wide mt-1 truncate ${
              isDark ? "text-brand-aqua-soft/85" : "text-ink-muted"
            }`}
          >
            {subtitle}
          </span>
        )}
      </div>
    </div>
  );
}
