import type {
  CloseKind,
  Entry,
  OrderShort,
  OrderStatus,
  Protection,
  Purpose,
  Run,
  SignalKind,
} from "../../api/bot";
import type { LimitName } from "../../api/risk";
import type { Interval } from "../../api/strategies";
import { formatPrice, formatQuantity } from "../../lib/money";

export const PURPOSES: Record<Purpose, string> = {
  buy: "Buy",
  sell: "Sale",
  "stop-loss": "Stop-loss",
  "take-profit": "Take-profit",
  // Binance did not accept its stop-loss, and the bot keeps nothing without one that it wanted.
  unprotected: "Sale of an unprotected buy",
};

export const SIGNALS: Record<SignalKind, string> = { buy: "Buy", sell: "Sell", hold: "Hold" };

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

export const CLOSES: Record<CloseKind, string> = {
  signal: "Sold by a signal",
  "stop-loss": "Stop-loss",
  "take-profit": "Take-profit",
  unprotected: "Sold, because Binance did not accept its stop-loss",
  "by hand": "You sold it",
  fees: "Used for fees",
  missing: "The coins were gone",
  leftover: "Too small to sell",
  reset: "You reset your virtual funds",
};

/** Null when everything is where it should be. */
export const PROTECTIONS: Record<Protection, string | null> = {
  none: null,
  placed: null,
  needed: "Its stop-loss or take-profit is being placed.",
  removed: "Its stop-loss and take-profit were cancelled on Binance.",
  refused: "Binance does not accept its stop-loss, so it is being sold.",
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

export function outcomeOfOrder(order: OrderShort, purpose: Purpose): Outcome {
  return {
    text: STATUSES[order.status],
    more: order.status_reason ?? waitsFor(order, purpose),
    needsYou: NEEDS_YOU.has(order.status),
  };
}

function waitsFor(order: OrderShort, purpose: Purpose): string | null {
  if (order.status !== "open") return null;
  if (purpose === "stop-loss" && order.stop_price)
    return `Sells when the price falls to ${formatPrice(order.stop_price)}.`;
  if (purpose === "take-profit" && order.limit_price)
    return `Sells when the price rises to ${formatPrice(order.limit_price)}.`;
  return null;
}

export function outcomeOfEntry({ order, purpose, refusal }: Entry): Outcome {
  if (order) return outcomeOfOrder(order, purpose);
  return { text: "Not allowed by your limits", more: refusal, needsYou: false };
}

export function outcomeOfRun({ signal, error, refusal, order }: Run): Outcome {
  // Because of a mistake in the strategy, or because Binance did not answer.
  if (error) return { text: "The run failed", more: error, needsYou: true };
  if (refusal) return { text: "Not allowed by your limits", more: refusal, needsYou: false };
  if (order) return outcomeOfOrder(order, signal === "buy" ? "buy" : "sell");
  if (signal === "hold") return { text: "Nothing to do", more: null, needsYou: false };
  return { text: "Being decided", more: null, needsYou: false };
}
