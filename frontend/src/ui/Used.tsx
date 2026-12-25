import { divide, isLess, isZero } from "../lib/money";

/** How much of a limit is used. It turns amber when nothing is left. */
export function Used({ label, amount, limit }: { label: string; amount: string; limit: string }) {
  const isNegative = isLess(amount, "0");
  const ratio = isZero(limit) ? 1 : isNegative ? 0 : Number(divide(amount, limit));
  const shown = Math.min(1, ratio);
  return (
    // biome-ignore lint/a11y/useSemanticElements: a meter looks different in every browser.
    <div
      role="meter"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={Math.round(shown * 100)}
      className="h-1 rounded-full bg-raised"
    >
      <div
        className={`h-full rounded-full ${ratio >= 1 ? "bg-attention" : "bg-accent"}`}
        style={{ width: `${shown * 100}%` }}
      />
    </div>
  );
}
