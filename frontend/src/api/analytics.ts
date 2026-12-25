// How your portfolio and your trading did in a period.
// Amounts are text, so that nothing is lost on the way. All of them are in USDT unless noted.
import { queryOptions } from "@tanstack/react-query";
import type { PositionSide } from "./bot";
import { request, withParameters } from "./client";
import type { Missing } from "./dashboard";

/** Both days belong to it. Null means as early or as late as your history goes. */
export interface Span {
  from: string | null;
  to: string | null;
}

export interface ChangeInPeriod {
  put_in: string;
  taken_out: string;
  profit: string;
  realised: string;
  unrealised: string;
  rewards: string;
  withdrawn_gains: string;
  withdrawal_fees: string;
  fees_paid: string;
  trades: number;
  /** Without the effect of deposits and withdrawals. 0.05 is 5%. */
  growth: string;
}

/** The value and the money put in as they were, and all the rest since the period began. */
export interface DayInPeriod {
  day: string;
  portfolio_value: string;
  net_invested: string;
  profit: string;
  realised: string;
  unrealised: string;
  growth: string;
  complete: boolean;
}

export interface TradeStatistics {
  closed: number;
  wins: number;
  losses: number;
  win_rate: string | null;
  average_win: string | null;
  average_loss: string | null;
  /** Null when nothing was lost. */
  profit_factor: string | null;
  average_holding_seconds: number | null;
}

export interface CoinResult {
  asset: string;
  profit: string;
  realised: string;
  unrealised: string;
  rewards: string;
  withdrawn_gains: string;
  withdrawal_fees: string;
  value: string;
  closed: number;
  win_rate: string | null;
}

export interface PairResult {
  source: "pair" | "convert" | "other exchange" | "fees" | "rewards";
  symbol: string | null;
  trades: number;
  volume: string;
  fees: string;
  realised: string;
  closed: number;
  win_rate: string | null;
}

export interface Allocation {
  coins: string[];
  /** The part of every coin, in the same order. What is missing to 1 is everything else. */
  days: { day: string; shares: string[] }[];
}

export interface Analytics {
  /** The whole history, and the part of it that this is about. */
  first_day: string;
  last_day: string;
  from_day: string;
  to_day: string;
  prices_at: string;
  value_before: string;
  change: ChangeInPeriod;
  days: DayInPeriod[];
  /** The largest fall from a high, without the effect of withdrawals. 0.2 is a fall of 20%. */
  drawdown: { ratio: string; high_on: string; low_on: string } | null;
  volume: string;
  trades: TradeStatistics;
  trades_left_out: number;
  coins: CoinResult[];
  pairs: PairResult[];
  allocation: Allocation;
  missing: Missing[];
}

export type Unit = "day" | "week" | "month" | "year";

export interface PeriodResult extends ChangeInPeriod {
  first: string;
  last: string;
}

export interface CoinDay {
  day: string;
  quantity: string;
  price: string | null;
  value: string;
  /** Without what open shorts got for the coins that they sold. */
  cost: string;
  /** How many coins they sold and will buy back. */
  in_shorts: string;
}

export interface StrategyDay {
  day: string;
  result: string;
  realised: string;
  unrealised: string;
  fees: string;
  opened: number;
  closed: number;
  value_open: string;
}

export interface PositionResults {
  /** The realised part, and the change of what closing its open positions would bring. */
  result: string;
  realised: string;
  unrealised: string;
  fees: string;
  /** Positions. */
  opened: number;
  /** Only days on which it had something open or did something, the oldest first. */
  days: StrategyDay[];
  /** Of the positions that were closed. */
  trades: TradeStatistics;
}

export interface StrategyResult extends PositionResults {
  strategy_id: number;
  name: string;
  deleted: boolean;
  /** Its longs and its shorts, as far as it had any. Together they are the figures above. */
  sides: (PositionResults & { side: PositionSide })[];
}

/** The last day goes on with the prices, so all of this is asked for again once a minute. */
const EVERY_MINUTE = 60_000;

/** `version` changes with every new sync, and makes everything be asked for again. */
export const analyticsQuery = (span: Span, version: string | null) =>
  queryOptions({
    queryKey: ["analytics", version, span],
    queryFn: () => request<Analytics>("GET", withParameters("/api/analytics", { ...span })),
    refetchInterval: EVERY_MINUTE,
  });

export const periodsQuery = (span: Span, unit: Unit, version: string | null) =>
  queryOptions({
    queryKey: ["analytics", version, span, "periods", unit],
    // Says what it is about, because this stays on the page until the next answer is there.
    queryFn: async () => ({
      unit,
      results: await request<PeriodResult[]>(
        "GET",
        withParameters("/api/analytics/periods", { ...span, unit }),
      ),
    }),
    refetchInterval: EVERY_MINUTE,
  });

export const strategyResultsQuery = (span: Span, version: string | null) =>
  queryOptions({
    queryKey: ["analytics", version, span, "strategies"],
    queryFn: () =>
      request<StrategyResult[]>("GET", withParameters("/api/analytics/strategies", { ...span })),
    refetchInterval: EVERY_MINUTE,
  });

export const coinQuery = (asset: string, span: Span, version: string | null) =>
  queryOptions({
    queryKey: ["analytics", version, span, "coin", asset],
    queryFn: async () => ({
      asset,
      days: await request<CoinDay[]>(
        "GET",
        withParameters(`/api/analytics/coins/${encodeURIComponent(asset)}`, { ...span }),
      ),
    }),
    refetchInterval: EVERY_MINUTE,
  });
