import type { LimitName, Limits } from "../../api/risk";

/** What a limit is entered in. The number of coins has no unit. */
export const UNITS_OF_LIMITS: Record<LimitName, string> = {
  allocation_per_trade: "%",
  max_per_coin: "%",
  max_exposure: "%",
  min_cash_reserve: "USDT",
  max_open_positions: "",
  max_daily_loss: "%",
  risk_per_trade: "%",
  max_slippage: "%",
};

/** What each limit does. */
export const MEANINGS: Record<LimitName, string> = {
  allocation_per_trade:
    "Share of your free USDT that one long may use, and share of your free coins that one short may sell.",
  max_per_coin:
    "Share of the equity in one coin, including what you hold of it already. The open shorts of a coin may be worth as much.",
  max_exposure: "Share of the equity in all coins together. All open shorts may be worth as much.",
  min_cash_reserve: "This much always stays free.",
  max_open_positions:
    "Different coins at the same time. Several longs and shorts of one coin count once. A coin that you hold yourself counts too.",
  max_daily_loss:
    "Share of the equity at 00:00 UTC, with what you moved since. Once this much is lost, nothing more is opened on that day.",
  risk_per_trade:
    "Share of the equity that a long or a short may lose when it closes at its stop-loss.",
  max_slippage: "How much worse than the current price an order may be filled.",
};

/** A coin that the bot leaves alone, as it is typed. */
export interface Protected {
  /** Only tells the rows apart. */
  key: number;
  coin: string;
  amount: string;
}

/** An empty optional field means that there is none. */
export function readLimits(form: FormData, kept: Protected[]): Limits {
  const text = (name: string) => String(form.get(name) ?? "").trim();
  const names = Object.keys(UNITS_OF_LIMITS) as LimitName[];
  return {
    ...(Object.fromEntries(names.map((name) => [name, text(name)])) as Record<LimitName, string>),
    default_stop_loss: text("default_stop_loss") || null,
    default_take_profit: text("default_take_profit") || null,
    protected: Object.fromEntries(
      kept
        .map(({ coin, amount }) => [coin.trim().toUpperCase(), amount.trim()] as const)
        .filter(([coin, amount]) => coin !== "" || amount !== ""),
    ),
  };
}
