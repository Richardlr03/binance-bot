// What the bot does, what it did, and why. Amounts are text, so that nothing is lost on the way.
import { queryOptions } from "@tanstack/react-query";
import { request, requestIfThere, withParameters } from "./client";

export type BotStatus = "stopped" | "starting" | "running" | "emergency stop";
/** A long bought coins and sells them later. A short sold coins and buys them back later. */
export type PositionSide = "long" | "short";
export type Purpose = "open" | "close" | "stop-loss" | "take-profit" | "unprotected";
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
export type SignalKind = "hold" | "open long" | "open short" | "close";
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
  /** Of what it closed. */
  result: string | null;
  finished_at: string | null;
}

/** An order of the bot, or a signal that your limits did not let through. */
export interface Entry {
  /** Only tells the rows apart. */
  id: string;
  at: string;
  purpose: Purpose;
  /** Of its position. Null when a strategy wanted to close one that it never had. */
  side: PositionSide | null;
  strategy_id: number;
  strategy: string;
  symbol: string;
  run_id: number;
  reason: string | null;
  refusal: string | null;
  order: OrderShort | null;
  fees: string | null;
}

export interface SignalRow {
  kind: SignalKind;
  side: PositionSide | null;
  reason: string;
  refusal: string | null;
  order: OrderShort | null;
}

export interface Run {
  id: number;
  scheduled_at: string;
  strategy_id: number;
  strategy: string;
  symbol: string;
  /** In the order of the strategy. Empty when it gave no answer. */
  signals: SignalRow[];
  /** Why it gave none, or why not all of them were carried out. */
  error: string | null;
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
  money: {
    at: string;
    /** USDT for new positions, and what is kept for buying back the open shorts. */
    free: string;
    for_shorts: string;
    equity: string;
    exposure: string;
  } | null;
  /** `unrealised` is what closing all of them now would bring. */
  open: { longs: number; shorts: number; unrealised: string | null };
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

export interface OpenPosition {
  id: number;
  side: PositionSide;
  /** The run that opened it. */
  run_id: number;
  strategy_id: number;
  strategy: string;
  symbol: string;
  coin: string;
  opened_at: string;
  quantity: string;
  remaining: string;
  /** What one coin was bought or sold for, without the fee. */
  entry_price: string;
  price: string | null;
  /** Of what is left: what it cost with the fee, or what selling it brought after the fee. */
  entry: string;
  /** What these coins are worth now. */
  value: string | null;
  unrealised: string | null;
  /** Of the part that was closed already. */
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
  in_longs: string;
  /** What no long bought. */
  yours: string;
  /** What open shorts sold and will buy back. It is not in what you own. */
  in_shorts: string;
}

export interface Positions {
  at: string | null;
  open: OpenPosition[];
  coins: HeldCoin[];
}

export interface ClosedPosition {
  id: number;
  side: PositionSide;
  /** The run that opened it. */
  run_id: number;
  strategy_id: number;
  strategy: string;
  symbol: string;
  coin: string;
  opened_at: string;
  closed_at: string;
  quantity: string;
  entry_price: string;
  /** Null when nothing was traded for it, such as after a reset of your virtual funds. */
  exit_price: string | null;
  entry: string;
  fees: string;
  result: string;
  ended_by: CloseKind[];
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

export interface WantedPositions {
  strategy?: number | undefined;
  side?: PositionSide | undefined;
  page?: number | undefined;
}

/** The last one that closed is the first. Null means that no account was ever connected. */
export const closedPositionsQuery = (wanted: WantedPositions) =>
  queryOptions({
    queryKey: ["positions", "closed", wanted],
    queryFn: () =>
      requestIfThere<Found<ClosedPosition>>(
        withParameters("/api/bot/positions/closed", { ...wanted }),
      ),
    refetchInterval: EVERY_HALF_MINUTE,
  });

export type EntryKind = "open long" | "open short" | "close" | "stop-loss" | "take-profit";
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
  /** All USDT, also what open orders and shorts keep. */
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

/** A part of a position that was closed, or all of it. */
export interface Close {
  kind: CloseKind;
  quantity: string;
  /** This part of what it was opened for, and what it was closed for. */
  entry: string;
  exit: string;
  fee: string;
  result: string;
  closed_at: string;
  /** The run of the signal that closed it, if it was one. */
  closed_by: number | null;
}

export interface Decision {
  approved: boolean;
  explanation: string;
  limiting_rule: string | null;
  checks: Check[];
}

export interface PositionDetail {
  id: number;
  side: PositionSide;
  /** The run that opened it. */
  opened_by: number | null;
  quantity: string;
  remaining: string;
  entry_price: string;
  /** What it cost with the fee, or what selling it brought after the fee. */
  entry: string;
  fees: string;
  stop_loss: string | null;
  take_profit: string | null;
  protection: Protection;
  protection_note: string | null;
  result: string;
  opened_at: string;
  closed_at: string | null;
}

/** What a strategy may show next to its answer. */
type Shown = string | number | boolean | null;

/** One answer of the strategy, from every check to what became of it. */
export interface SignalDetail {
  kind: SignalKind;
  side: PositionSide | null;
  reason: string;
  request: {
    stop_loss?: string;
    take_profit?: string;
    position?: number;
    fraction?: string;
  } | null;
  indicators: Record<string, Shown> | null;
  decision: Decision | null;
  order: OrderDetail | null;
  /** The one that it opened or closed. */
  position: PositionDetail | null;
  /** Only of a signal that opened one: the orders that protected or ended it. */
  exits: OrderDetail[];
  /** How the position that it opened was closed, or what this signal closed. */
  closes: Close[];
}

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
  error: string | null;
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
    open_positions: { id: number; side: PositionSide; quantity: string; price: string }[];
    cash_available: string;
    /** For a short. */
    coins_available: string;
  } | null;
  signals: SignalDetail[];
}

export const runQuery = (id: number) =>
  queryOptions({
    queryKey: ["bot", "run", id],
    queryFn: () => request<RunDetail>("GET", `/api/bot/runs/${id}`),
  });
