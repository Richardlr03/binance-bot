import type {
  CloseKind,
  Entry,
  OrderShort,
  OrderStatus,
  PositionSide,
  Protection,
  Run,
  SignalKind,
  SignalRow,
} from "../../api/bot";
import type { LimitName } from "../../api/risk";
import type { Interval } from "../../api/strategies";
import { formatPrice, formatQuantity } from "../../lib/money";

export const SIDES: Record<PositionSide, string> = { long: "Long", short: "Short" };

const SIGNALS: Record<SignalKind, string> = {
  hold: "Hold",
  "open long": "Open long",
  "open short": "Open short",
  close: "Close",
};

/** "Open short", "Close long". The pair comes after it. */
export function nameOfSignal({ kind, side }: Pick<SignalRow, "kind" | "side">): string {
  return kind === "close" ? `Close ${side ?? "position"}` : SIGNALS[kind];
}

type About = Pick<Entry, "purpose" | "side">;

/** "Open short", "Stop-loss of long". The pair comes after it. */
export function nameOfOrder({ purpose, side }: About): string {
  const position = side ?? "position";
  switch (purpose) {
    case "open":
      return `Open ${position}`;
    case "close":
      return `Close ${position}`;
    case "stop-loss":
      return `Stop-loss of ${position}`;
    case "take-profit":
      return `Take-profit of ${position}`;
    // Binance did not accept its stop-loss, and the bot keeps nothing without one that it wanted.
    case "unprotected":
      return `Close unprotected ${position}`;
  }
}

/** "1 long and 2 shorts". Nothing when there are none. */
export function countOpen(longs: number, shorts: number): string {
  return [longs > 0 ? count(longs, "long") : "", shorts > 0 ? count(shorts, "short") : ""]
    .filter(Boolean)
    .join(" and ");
}

function count(number: number, what: string): string {
  return number === 1 ? `1 ${what}` : `${number} ${what}s`;
}

export const STATUSES: Record<OrderStatus, string> = {
  sending: "On its way",
  unknown: "No clear answer yet",
  open: "Waiting on Binance",
  cancelling: "Being cancelled",
  filled: "Filled",
  "partly filled": "Partly filled",
  "not filled": "Not filled",
  cancelled: "Cancelled",
  rejected: "Rejected by Binance",
  "never placed": "Never reached Binance",
};

/** What closed a position, or a part of it. */
export const CLOSES: Record<CloseKind, string> = {
  signal: "Signal",
  "stop-loss": "Stop-loss",
  "take-profit": "Take-profit",
  unprotected: "Binance did not accept its stop-loss",
  "by hand": "You sold its coins",
  fees: "Fees took its coins",
  missing: "Its coins were gone",
  leftover: "Too small to trade",
  reset: "You reset your virtual funds",
};

/** Null when everything is where it should be. */
export const PROTECTIONS: Record<Protection, string | null> = {
  none: null,
  placed: null,
  needed: "Its stop-loss or take-profit is being placed.",
  removed: "Its stop-loss and take-profit were cancelled on Binance.",
  refused: "Binance does not accept its stop-loss, so it is being closed.",
};

export const LIMITS: Record<LimitName, string> = {
  allocation_per_trade: "Allocation per trade",
  max_per_coin: "Maximum per coin",
  max_exposure: "Maximum exposure",
  min_cash_reserve: "Minimum cash reserve",
  max_open_positions: "Maximum open positions",
  max_daily_loss: "Maximum daily loss",
  risk_per_trade: "Risk per trade",
  max_slippage: "Maximum slippage",
};

const UNITS: Record<string, string> = { m: "minute", h: "hour", d: "day" };

/** "Every hour", "Every 15 minutes" */
export function every(interval: Interval | string): string {
  const count = Number.parseInt(interval, 10);
  const unit = UNITS[interval.slice(-1)] ?? "";
  return count === 1 ? `Every ${unit}` : `Every ${count} ${unit}s`;
}

/** "0.5", or "0.2 of 0.5" when it was not filled completely. */
export function filled({ executed_quantity: done, quantity }: OrderShort): string {
  const all = formatQuantity(quantity);
  return formatQuantity(done) === all ? all : `${formatQuantity(done)} of ${all}`;
}

export interface Outcome {
  text: string;
  /** Such as why it was rejected. */
  more: string | null;
  needsYou: boolean;
}

const NEEDS_YOU = new Set<OrderStatus>(["rejected", "unknown"]);

export function outcomeOfOrder(order: OrderShort, about: About): Outcome {
  return {
    text: STATUSES[order.status],
    more: order.status_reason ?? waitsFor(order, about),
    needsYou: NEEDS_YOU.has(order.status),
  };
}

/** A long is sold when it closes. A short is bought back, so its two prices are the other way. */
function waitsFor(order: OrderShort, { purpose, side }: About): string | null {
  if (order.status !== "open") return null;
  const isShort = side === "short";
  const what = isShort ? "Buys back" : "Sells";
  if (purpose === "stop-loss" && order.stop_price)
    return `${what} when the price ${isShort ? "rises" : "falls"} to ${formatPrice(order.stop_price)}.`;
  if (purpose === "take-profit" && order.limit_price)
    return `${what} when the price ${isShort ? "falls" : "rises"} to ${formatPrice(order.limit_price)}.`;
  return null;
}

const NOT_ALLOWED = "Not allowed by your limits";

export function outcomeOfEntry(entry: Entry): Outcome {
  if (entry.order) return outcomeOfOrder(entry.order, entry);
  return { text: NOT_ALLOWED, more: entry.refusal, needsYou: false };
}

/** What came of one signal, or of a run without any. */
export function outcomeOfSignal(signal: SignalRow | null, error: string | null): Outcome {
  if (signal?.refusal) return { text: NOT_ALLOWED, more: signal.refusal, needsYou: false };
  if (signal?.order) {
    const purpose = signal.kind === "close" ? "close" : "open";
    return outcomeOfOrder(signal.order, { purpose, side: signal.side });
  }
  // Because of a mistake in the strategy, or because Binance did not answer.
  if (error)
    return { text: signal ? "Not carried out" : "The run failed", more: error, needsYou: true };
  if (signal?.kind === "hold") return { text: "Nothing to do", more: null, needsYou: false };
  return { text: "Being decided", more: null, needsYou: false };
}

/** One signal of a run. A strategy can also close one position and open another at once. */
export interface Answer {
  key: string;
  run: Run;
  /** Null when the run brought none. */
  signal: SignalRow | null;
}

export function answersOf(runs: Run[]): Answer[] {
  return runs.flatMap((run): Answer[] =>
    run.signals.length === 0
      ? [{ key: `${run.id}`, run, signal: null }]
      : run.signals.map((signal, index) => ({ key: `${run.id} ${index}`, run, signal })),
  );
}
