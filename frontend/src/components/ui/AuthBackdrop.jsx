export default function AuthBackdrop({ variant = "light" }) {
  const isDark = variant === "dark";

  return (
    <div
      aria-hidden="true"
      className="pointer-events-none absolute inset-0 overflow-hidden"
    >
      {/* Subtle gradient lighting */}
      <div
        className={
          isDark
            ? "absolute inset-0 bg-[radial-gradient(ellipse_at_top_right,rgba(57,138,145,0.22),transparent_55%),radial-gradient(ellipse_at_bottom_left,rgba(213,235,235,0.12),transparent_50%)]"
            : "absolute inset-0 bg-[radial-gradient(ellipse_at_top_right,rgba(213,235,235,0.75),transparent_55%),radial-gradient(ellipse_at_bottom_left,rgba(57,138,145,0.12),transparent_50%)]"
        }
      />

      {/* Slowly drifting blurred orbs */}
      <div
        className={`wfx-auth-ambient absolute -top-24 -right-24 w-96 h-96 rounded-full blur-3xl ${
          isDark ? "bg-brand-aqua/20" : "bg-brand-aqua-soft/65"
        }`}
      />
      <div
        className={`wfx-auth-ambient-alt absolute -bottom-24 -left-24 w-80 h-80 rounded-full blur-3xl ${
          isDark ? "bg-brand-aqua-soft/12" : "bg-brand-aqua/15"
        }`}
      />

      {/* Subtle connected-node workflow pattern */}
      <svg
        className={`absolute inset-0 w-full h-full ${
          isDark ? "opacity-[0.14]" : "opacity-[0.22]"
        }`}
        xmlns="http://www.w3.org/2000/svg"
      >
        <defs>
          <pattern
            id={`wfx-nodes-${variant}`}
            width="120"
            height="120"
            patternUnits="userSpaceOnUse"
          >
            <path
              d="M 18 24 L 64 56 L 104 28 M 64 56 L 96 96"
              fill="none"
              stroke={isDark ? "#D5EBEB" : "#398A91"}
              strokeWidth="1"
              strokeOpacity="0.45"
            />
            <circle
              cx="18"
              cy="24"
              r="2.2"
              fill={isDark ? "#D5EBEB" : "#398A91"}
              fillOpacity="0.65"
            />
            <circle
              cx="64"
              cy="56"
              r="2.6"
              fill={isDark ? "#398A91" : "#203744"}
              fillOpacity="0.6"
            />
            <circle
              cx="104"
              cy="28"
              r="2"
              fill={isDark ? "#D5EBEB" : "#398A91"}
              fillOpacity="0.55"
            />
            <circle
              cx="96"
              cy="96"
              r="2"
              fill={isDark ? "#D5EBEB" : "#203744"}
              fillOpacity="0.45"
            />
          </pattern>
        </defs>
        <rect width="100%" height="100%" fill={`url(#wfx-nodes-${variant})`} />
      </svg>
    </div>
  );
}
