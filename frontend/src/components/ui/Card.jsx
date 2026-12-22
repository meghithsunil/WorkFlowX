export function Card({ className = "", children, ...props }) {
  return (
    <div
      className={`bg-surface-card rounded-xl border border-surface-line shadow-card ${className}`}
      {...props}
    >
      {children}
    </div>
  );
}

export function CardHeader({ className = "", children, ...props }) {
  return (
    <div
      className={`px-4 sm:px-5 py-4 border-b border-surface-line flex flex-wrap items-center justify-between gap-2 ${className}`}
      {...props}
    >
      {children}
    </div>
  );
}

export function CardBody({ className = "", children, ...props }) {
  return (
    <div className={`p-4 sm:p-5 ${className}`} {...props}>
      {children}
    </div>
  );
}

export function CardFooter({ className = "", children, ...props }) {
  return (
    <div
      className={`px-4 sm:px-5 py-3 border-t border-surface-line bg-surface-canvas/70 flex flex-wrap items-center justify-between gap-2 rounded-b-xl ${className}`}
      {...props}
    >
      {children}
    </div>
  );
}

export default Card;
