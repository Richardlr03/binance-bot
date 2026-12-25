import type { OrderDetail, RunDetail } from "../../api/bot";
import { formatMoment } from "../../lib/dates";
import { formatMoney, formatQuantity, isZero } from "../../lib/money";
import { type Outcome, outcomeOfRun } from "../bot/words";

type Buy = NonNullable<RunDetail["buy"]>;

/** "BTC" of "BTCUSDT". The bot only trades pairs with USDT. */
export function coinOf(symbol: string): string {
  return symbol.replace(/USDT$/, "");
}

/** What came of a whole run, for the top of its page. */
export function outcomeOf(run: RunDetail): Outcome & { result: string | null } {
  const { decision, order, buy, closes } = run;
  const refusal = decision && !decision.approved ? decision.explanation : null;
  const outcome = outcomeOfRun({ ...run, refusal });
  if (!order || isZero(order.executed_quantity)) return { ...outcome, result: null };
  const more = [traded(order, coinOf(run.symbol)), buy ? stateOf(buy) : "", order.status_reason];
  return {
    ...outcome,
    more: more.filter(Boolean).join(" "),
    result: buy ? (closes.length > 0 ? buy.result : null) : order.result,
  };
}

function traded({ side, executed_quantity: quantity, value }: OrderDetail, coin: string): string {
  const amount = `${formatQuantity(quantity)} ${coin} for ${formatMoney(value)} USDT.`;
  return `${side === "buy" ? "Bought" : "Sold"} ${amount}`;
}

export function stateOf(buy: Buy): string {
  if (buy.closed_at) return `Nothing is left of it since ${formatMoment(buy.closed_at)}.`;
  return isZero(buy.result) ? "It is still open." : "A part of it is still open.";
}
