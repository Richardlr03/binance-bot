import { formatPercent } from "../../lib/money";
import { Unknown } from "../../ui/Sum";

/** How many of the closed trades brought something, and of how many. */
export function WinRate({ of }: { of: { closed: number; win_rate: string | null } }) {
  if (of.win_rate === null) return <Unknown meaning="Nothing was closed" />;
  return (
    <>
      {formatPercent(of.win_rate, { decimals: 0 })}{" "}
      <span className="text-muted">of {of.closed.toLocaleString("en-US")}</span>
    </>
  );
}
