import type { Missing } from "../api/dashboard";
import { formatDay } from "../lib/dates";
import { formatQuantity } from "../lib/money";

const SHOWN = 3;

/** One sentence for each kind of thing that is missing, however many coins it is about. */
export function explainMissing(missing: Missing[]): string[] {
  const about = (kind: Missing["kind"]) => missing.filter((row) => row.kind === kind);
  const sentences = [];

  const coins = about("missing coins");
  if (coins.length > 0) {
    const amounts = coins.map((row) => `${formatQuantity(row.quantity ?? "0")} ${row.asset}`);
    sentences.push(
      `You used ${list(amounts)} of which your history does not show where it came from. It counts as money put in, with the value it had then.`,
    );
  }
  const unknown = about("no value");
  if (unknown.length > 0) {
    sentences.push(
      `Binance has no price for ${list(unknown.map(({ asset }) => asset))} from when it came in or went out. That counts as nothing.`,
    );
  }
  const unpriced = about("no price");
  if (unpriced.length > 0) {
    sentences.push(
      `Your value does not include ${list(unpriced.map((row) => `${row.asset} ${period(row)}`))}, because Binance has no price for it.`,
    );
  }
  return sentences;
}

/** "since 1 Mar 2026", "on 1 Mar 2026" or "from 1 Mar 2026 to 9 Mar 2026" */
function period({ from_day: first, to_day: last }: Missing): string {
  if (last === null) return `since ${formatDay(first)}`;
  if (last === first) return `on ${formatDay(first)}`;
  return `from ${formatDay(first)} to ${formatDay(last)}`;
}

/** "BTC, ETH and SOL", or "BTC, ETH, SOL and 4 more" */
export function list(names: string[]): string {
  const more = names.length - SHOWN;
  const shown = more > 0 ? [...names.slice(0, SHOWN), `${more} more`] : names;
  return new Intl.ListFormat("en-GB").format(shown);
}
