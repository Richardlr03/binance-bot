// Your limits as you enter them, and how much of each one is used. Amounts are text.
import { queryOptions } from "@tanstack/react-query";
import { request } from "./client";

export type LimitName =
  | "allocation_per_trade"
  | "max_per_coin"
  | "max_exposure"
  | "min_cash_reserve"
  | "max_open_positions"
  | "max_daily_loss"
  | "risk_per_trade"
  | "max_slippage";

export type Limits = Record<LimitName, string> & {
  default_stop_loss: string | null;
  default_take_profit: string | null;
  /** Per coin, how many of it the bot never sells. */
  protected: Record<string, string>;
};

export interface Risk {
  /** Null until you have set them. There are no built-in values. */
  limits: Limits | null;
  saved_at: string | null;
  /**
   * The rest is from the engine's last look at your account, with the newest prices. Null until there
   * was one.
   */
  at: string | null;
  /** USDT for new positions, and what is kept for buying back the open shorts. */
  free: string | null;
  for_shorts: string | null;
  equity: string | null;
  exposure: string | null;
  /** What a share comes to right now, in USDT. */
  in_money: Record<
    "allocation_per_trade" | "max_per_coin" | "max_exposure" | "risk_per_trade" | "max_daily_loss",
    string
  > | null;
  /** `shorts` is the part of the value that open shorts will buy back. */
  coins: { coin: string; value: string; shorts: string; counts: boolean }[];
  /** Of your whole account, and of the bot's longs and shorts alone. */
  today: {
    result: string;
    positions: string | null;
    worst_loss: string;
    limit_hit_at: string | null;
  } | null;
  budgets: { strategy_id: number; strategy: string; budget: string; used: string }[];
}

const EVERY_HALF_MINUTE = 30_000;

export const riskQuery = queryOptions({
  queryKey: ["risk"],
  queryFn: () => request<Risk>("GET", "/api/risk"),
  refetchInterval: EVERY_HALF_MINUTE,
});

/** The code is needed for the first limits, and when something is looser than before. */
export function saveLimits({ limits, code }: { limits: Limits; code?: string | undefined }) {
  return request<void>("PUT", "/api/risk", { limits, code });
}
