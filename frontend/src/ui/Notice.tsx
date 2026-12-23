import { TriangleAlert } from "lucide-react";
import type { ReactNode } from "react";

/** Something that needs you. It has a symbol too, because colour alone is easy to miss. */
export function Attention({ children }: { children: ReactNode }) {
  return (
    <div className="flex max-w-prose gap-2 text-attention">
      <TriangleAlert size={18} aria-hidden="true" className="mt-0.5 shrink-0" />
      <div>{children}</div>
    </div>
  );
}

/** Why the thing you just tried did not work. */
export function Failure({ error }: { error: Error | null }) {
  return error ? (
    <p role="alert" className="max-w-prose text-loss">
      {error.message}
    </p>
  ) : null;
}
