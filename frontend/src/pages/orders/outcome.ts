import type { OrderDetail, PositionDetail, RunDetail, SignalDetail } from "../../api/bot";
import { formatMoment } from "../../lib/dates";
import { formatMoney, formatQuantity, isZero } from "../../lib/money";
import { nameOfSignal, type Outcome, outcomeOfSignal } from "../bot/words";

/** "BTC" of "BTCUSDT". The bot only trades pairs with USDT. */
export function coinOf(symbol: string): string {
  return symbol.replace(/USDT$/, "");
}

/** What a run was about, such as "Open long BTCUSDT". */
export function titleOf({ signals, symbol }: Pick<RunDetail, "signals" | "symbol">): string {
  const [first, ...others] = signals;
  if (!first) return `Failed run, ${symbol}`;
  return others.length > 0
    ? `${signals.length} signals, ${symbol}`
    : `${nameOfSignal(first)} ${symbol}`;
}

/** What came of a signal, from its order to what became of the position. */
export function outcomeOf(
  signal: SignalDetail,
  { symbol, error }: Pick<RunDetail, "symbol" | "error">,
): Outcome & { result: string | null } {
  const { kind, decision, order, position, closes } = signal;
  const refusal = decision && !decision.approved ? decision.explanation : null;
  const outcome = outcomeOfSignal({ ...signal, refusal }, error);
  if (!order || isZero(order.executed_quantity)) return { ...outcome, result: null };
  const hasOpened = kind !== "close";
  const more = [
    traded(order, coinOf(symbol)),
    hasOpened && position ? stateOf(position) : "",
    order.status_reason,
  ];
  const result = hasOpened ? (closes.length > 0 ? position?.result : null) : order.result;
  return { ...outcome, more: more.filter(Boolean).join(" "), result: result ?? null };
}

function traded(order: OrderDetail, coin: string): string {
  const { side, purpose, executed_quantity: quantity, value } = order;
  // Only a short is bought to close it.
  const did = side === "sell" ? "Sold" : purpose === "open" ? "Bought" : "Bought back";
  return `${did} ${formatQuantity(quantity)} ${coin} for ${formatMoney(value)} USDT.`;
}

export function stateOf({
  closed_at: closedAt,
  remaining,
  quantity,
}: Pick<PositionDetail, "closed_at" | "remaining" | "quantity">): string {
  if (closedAt) return `It closed on ${formatMoment(closedAt)}.`;
  return formatQuantity(remaining) === formatQuantity(quantity)
    ? "It is still open."
    : "A part of it is still open.";
}
