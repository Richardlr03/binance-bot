import type { Check } from "../../api/bot";
import { formatMoney, formatPrice, formatQuantity } from "../../lib/money";

/** How the figure of a trade has to compare with the limit. All others may be at most as large. */
const DIRECTIONS: Record<string, string> = {
  "Maximum daily loss": "Less than",
  "Stop-loss below the price": "Below",
  "Take-profit above the price": "Above",
  "Protected amount is there": "At least",
  "Protected amount": "At least",
  "Binance's smallest order": "At least",
  "Large enough to be sold again": "At least",
  "Large enough for its stop-loss": "At least",
  "Buys to close are still open": "Asked for",
};

/** "At most 1,200.00 USDT". Nothing when a rule has no figure. */
export function limitOf({ rule, unit, limit }: Check): string {
  return limit === null ? "" : `${DIRECTIONS[rule] ?? "At most"} ${amountIn(unit, limit)}`;
}

export function amountIn(unit: Check["unit"], amount: string): string {
  switch (unit) {
    case "usdt":
      return `${formatMoney(amount)} USDT`;
    case "price":
      return formatPrice(amount);
    case "seconds":
      return `${formatMoney(amount, { decimals: 1 })} seconds`;
    default:
      return formatQuantity(amount);
  }
}
