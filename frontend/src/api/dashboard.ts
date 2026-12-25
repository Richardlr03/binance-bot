// What your portfolio is worth now, and how it was at the end of every day before.
// Amounts are text, so that nothing is lost on the way. All of them are in USDT unless noted.
import { queryOptions } from "@tanstack/react-query";
import { requestIfThere } from "./client";

export interface DaySummary {
  day: string;
  portfolio_value: string;
  net_invested: string;
  realised: string;
  unrealised: string;
  rewards: string;
  withdrawn_gains: string;
  withdrawal_fees: string;
  /** Total profit divided by all money put in, so 0.05 is 5%. */
  overall_return: string;
  /** Counted from the start of the account up to this day. */
  fees_paid: string;
  trades: number;
  /** False when something is missing that these figures need. */
  complete: boolean;
}

export interface Holding {
  asset: string;
  /** In the coin itself. */
  quantity: string;
  /** Null when Binance has no price for it. It then counts as nothing. */
  price: string | null;
  value: string;
  /** Without what open shorts got for the coins that they sold. */
  cost: string;
  /** Also of the open shorts. */
  unrealised: string;
  /** Part of the portfolio, so 0.4 is 40%. */
  share: string;
  /** How many coins they sold and will buy back, and how much they got. */
  in_shorts: string;
  shorts_entry: string;
}

/** Something that the figures need and that nobody has. */
export interface Missing {
  kind: "missing coins" | "no value" | "no price";
  asset: string;
  from_day: string;
  /** Null when it still is that way. */
  to_day: string | null;
  quantity: string | null;
}

export interface Dashboard {
  figures: {
    /** False while something new still has to be counted. */
    up_to_date: boolean;
    as_of: string | null;
    worked_out_at: string | null;
    prices_done: number;
    prices_total: number | null;
    error: string | null;
  };
  /** Null until the figures were worked out for the first time. */
  today: DaySummary | null;
  /** Null as well while you have nothing but USDT. */
  prices_at: string | null;
  /** Most valuable first. */
  holdings: Holding[];
  available: string;
  missing: Missing[];
  /** Your history leads to other amounts than you have. Only when that is worth mentioning. */
  mismatch: { coins: string[]; value: string } | null;
}

/** Null means that no account was ever connected. */
export const dashboardQuery = queryOptions({
  queryKey: ["dashboard"],
  queryFn: () => requestIfThere<Dashboard>("/api/dashboard"),
  refetchInterval: 10_000,
});

/** Every day that is over, and today as of the last sync. They only change with new figures. */
export const daysQuery = (workedOutAt: string | null) =>
  queryOptions({
    queryKey: ["days", workedOutAt],
    queryFn: () => requestIfThere<DaySummary[]>("/api/dashboard/days"),
    staleTime: Number.POSITIVE_INFINITY,
  });
