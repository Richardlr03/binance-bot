// What the bot does, what it did, and why. Amounts are text, so that nothing is lost on the way.
import { queryOptions } from "@tanstack/react-query";
import { request, requestIfThere, withParameters } from "./client";

export type BotStatus = "stopped" | "starting" | "running" | "emergency stop";
export type Purpose = "buy" | "sell" | "stop-loss" | "take-profit" | "unprotected";
export type OrderStatus =
  | "sending"
  | "unknown"
  | "open"
  | "cancelling"
  | "filled"
  | "partly filled"
  | "not filled"
  | "cancelled"
  | "rejected"
  | "never placed";
export type SignalKind = "buy" | "sell" | "hold";
export type Protection = "none" | "needed" | "placed" | "removed" | "refused";

export interface OrderShort {
  status: OrderStatus;
  status_reason: string | null;
  ended_by: "bot" | "you" | "Binance" | null;
  quantity: string;
  executed_quantity: string;
  limit_price: string | null;
  stop_price: string | null;
  average_price: string | null;
  value: string;
  /** Of the buys that it closed. */
  result: string | null;
  finished_at: string | null;
}

/** An order of the bot, or a signal that your limits did not let through. */
export interface Entry {
  at: string;
  purpose: Purpose;
  strategy_id: number;
  strategy: string;
  symbol: string;
  run_id: number;
  reason: string | null;
  refusal: string | null;
  order: OrderShort | null;
  fees: string | null;
}

export interface Run {
  id: number;
  scheduled_at: string;
  strategy_id: number;
  strategy: string;
  symbol: string;
  /** Null when the strategy gave no answer. Then `error` says why. */
  signal: SignalKind | null;
  reason: string | null;
  error: string | null;
  refusal: string | null;
  order: OrderShort | null;
}

export interface Bot {
  status: BotStatus;
  reason: string | null;
  changed_at: string;
  changed_by: string;
  started_at: string | null;
  trouble: string | null;
  trouble_since: string | null;
  program_is_running: boolean;
  why_not_start: string | null;
  last_run_at: string | null;
  /** At the engine's last look at your account, with the newest prices. `at` is when those are from. */
  money: { at: string; free: string; equity: string; exposure: string } | null;
  buys: { count: number; cost: string; value: string | null };
  /** Unknown while the engine has not looked at your account since 00:00 UTC. */
  result_today: string | null;
  loss_limit_hit_at: string | null;
  signals: Run[];
  orders: Entry[];
}

export interface LogEntry {
  id: number;
  at: string;
  actor: string;
  severity: "info" | "warning" | "error";
  event: string;
  details: Record<string, unknown>;
  run_id: number | null;
}

export interface OpenBuy {
  id: number;
  run_id: number;
  strategy_id: number;
  strategy: string;
  symbol: string;
  coin: string;
  opened_at: string;
  quantity: string;
  remaining: string;
  /** What one coin cost, with the fee. */
  paid: string;
  price: string | null;
  cost: string;
  value: string | null;
  unrealised: string | null;
  realised: string;
  stop_loss: string | null;
  take_profit: string | null;
  protection: Protection;
  protection_note: string | null;
}

export interface HeldCoin {
  symbol: string;
  coin: string;
  owned: string;
  price: string;
  value: string;
  bought: string;
  not_bought: string;
}

export interface Positions {
  at: string | null;
  buys: OpenBuy[];
  coins: HeldCoin[];
}

const EVERY_HALF_MINUTE = 30_000;

export const botQuery = queryOptions({
  queryKey: ["bot"],
  queryFn: () => request<Bot>("GET", "/api/bot"),
  refetchInterval: EVERY_HALF_MINUTE,
});

/** Null means that no account was ever connected. */
export const positionsQuery = queryOptions({
  queryKey: ["positions"],
  queryFn: () => requestIfThere<Positions>("/api/bot/positions"),
  refetchInterval: EVERY_HALF_MINUTE,
});

export function readLog(before?: number): Promise<{ entries: LogEntry[]; has_more: boolean }> {
  return request("GET", withParameters("/api/bot/log", { before }));
}

export const startBot = (code: string) => request<void>("POST", "/api/bot/start", { code });
export const stopBot = () => request<void>("POST", "/api/bot/stop");
export const stopInAnEmergency = () => request<void>("POST", "/api/bot/emergency-stop");
export const liftEmergencyStop = (code: string) =>
  request<void>("POST", "/api/bot/emergency-stop/lift", { code });

// --- Its history ---

export type EntryKind = "buy" | "sell" | "stop-loss" | "take-profit";
export type Outcome = "open" | "filled" | "not filled" | "rejected";

export interface WantedEntries {
  strategy?: number | undefined;
  symbol?: string | undefined;
  kind?: EntryKind | undefined;
  outcome?: Outcome | undefined;
  /** Moments. The last one is not included any more. */
  since?: string | undefined;
  until?: string | undefined;
  page?: number | undefined;
}

export interface Found<Row> {
  /** All that match, also those on other pages. */
  total: number;
  page_size: number;
  rows: Row[];
}

/** Null means that no account was ever connected. */
export const entriesQuery = (wanted: WantedEntries) =>
  queryOptions({
    queryKey: ["bot", "orders", wanted],
    queryFn: () => requestIfThere<Found<Entry>>(withParameters("/api/bot/orders", { ...wanted })),
  });

export interface WantedRuns {
  strategy: number;
  symbol?: string | undefined;
  kind?: "signals" | "problems" | undefined;
  page?: number | undefined;
}

export const runsQuery = (wanted: WantedRuns) =>
  queryOptions({
    queryKey: ["bot", "runs", wanted],
    queryFn: () => requestIfThere<Found<Run>>(withParameters("/api/bot/runs", { ...wanted })),
  });

// --- One run ---

export interface OrderDetail extends OrderShort {
  purpose: Purpose;
  side: "buy" | "sell";
  client_order_id: string;
  binance_order_id: string | null;
  then_stop_loss: string | null;
  then_take_profit: string | null;
  balance_before: string | null;
  balance_after: string | null;
  sent_at: string;
  fees: string;
  steps: { at: string; status: OrderStatus; note: string | null }[];
  trades: {
    at: string;
    number: string;
    price: string;
    quantity: string;
    value: string;
    fee: string;
    fee_asset: string;
    fee_usdt: string;
  }[];
}

export interface Check {
  rule: string;
  ok: boolean;
  unit: "usdt" | "coins" | "price" | "count" | "seconds" | null;
  limit: string | null;
  actual: string | null;
  note: string | null;
}

export type CloseKind =
  | "signal"
  | "stop-loss"
  | "take-profit"
  | "unprotected"
  | "by hand"
  | "fees"
  | "missing"
  | "leftover"
  | "reset";

export interface Close {
  kind: CloseKind;
  quantity: string;
  cost: string;
  proceeds: string;
  fee: string;
  result: string;
  closed_at: string;
  bought_by: number;
  sold_by: number | null;
}

/** What a strategy may show next to its answer. */
type Shown = string | number | boolean | null;

export interface RunDetail {
  id: number;
  strategy_id: number;
  strategy: string;
  file: string;
  version: number;
  run_every: string;
  parameters: Record<string, Shown>;
  symbol: string;
  scheduled_at: string;
  started_at: string;
  signal: SignalKind | null;
  reason: string | null;
  error: string | null;
  request: {
    stop_loss?: string;
    take_profit?: string;
    buys?: number[];
    fraction?: string;
  } | null;
  indicators: Record<string, Shown> | null;
  market: {
    bid: string;
    ask: string;
    last: string;
    age: string;
    candles: number;
    last_candle: {
      open_time: string;
      open: string;
      high: string;
      low: string;
      close: string;
      volume: string;
    } | null;
    open_buys: { id: number; quantity: string; price: string }[];
    bought: string;
    already_held: string;
    cash_available: string;
  } | null;
  decision: {
    approved: boolean;
    explanation: string;
    limiting_rule: string | null;
    checks: Check[];
  } | null;
  order: OrderDetail | null;
  buy: {
    quantity: string;
    remaining: string;
    price: string;
    cost: string;
    fees: string;
    stop_loss: string | null;
    take_profit: string | null;
    protection: Protection;
    protection_note: string | null;
    result: string;
    opened_at: string;
    closed_at: string | null;
  } | null;
  exits: OrderDetail[];
  closes: Close[];
}

export const runQuery = (id: number) =>
  queryOptions({
    queryKey: ["bot", "run", id],
    queryFn: () => request<RunDetail>("GET", `/api/bot/runs/${id}`),
  });
