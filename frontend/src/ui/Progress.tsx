import { type ReactNode, useId } from "react";

/** How far something is. The ratio is null while nobody can tell. */
export function Progress({ ratio, children }: { ratio: number | null; children: ReactNode }) {
  const label = useId();
  return (
    <div className="grid max-w-prose gap-2">
      <div id={label}>{children}</div>
      <div
        role="progressbar"
        aria-labelledby={label}
        aria-valuenow={ratio === null ? undefined : Math.floor(ratio * 100)}
        className="h-1.5 rounded-full bg-raised"
      >
        <div
          className="h-full rounded-full bg-accent"
          style={{ width: `${(ratio ?? 0) * 100}%` }}
        />
      </div>
    </div>
  );
}
