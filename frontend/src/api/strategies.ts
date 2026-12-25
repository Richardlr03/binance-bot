// Your strategies: the files that there are, and what each one may do.
import { queryOptions } from "@tanstack/react-query";
import type { SignalKind } from "./bot";
import { request } from "./client";
import type { LimitName } from "./risk";

export type SettingValue = string | number | boolean | null;

/** A field of a settings form. The strategy file decides which ones there are. */
export interface SettingField {
  name: string;
  label: string;
  help: string | null;
  kind: "whole number" | "number" | "yes or no" | "text" | "choice";
  optional: boolean;
  has_default: boolean;
  default: SettingValue;
  choices: (string | number)[];
  at_least: string | null;
  more_than: string | null;
  at_most: string | null;
  less_than: string | null;
}

export interface StrategyFile {
  name: string;
  description: string | null;
  fields: SettingField[];
  code_hash: string | null;
  /** Why it cannot be used. */
  error: string | null;
}

export interface StrategyPair {
  symbol: string;
  coin: string;
  enabled: boolean;
  /** Why the bot switched it off. */
  reason: string | null;
  last_run: LastRun | null;
}

export interface LastRun {
  id: number;
  scheduled_at: string;
  signal: SignalKind | null;
  reason: string | null;
  error: string | null;
}

export type Interval =
  "1m" | "3m" | "5m" | "15m" | "30m" | "1h" | "2h" | "4h" | "6h" | "8h" | "12h" | "1d";

export interface Strategy {
  id: number;
  name: string;
  file: string;
  status: "paused" | "active";
  /** Why it cannot run, although it is switched on. */
  problem: string | null;
  code_changed: boolean;
  version: number;
  saved_at: string;
  parameters: Record<string, SettingValue>;
  run_every: Interval;
  /** Null while it is not going to run. */
  next_run_at: string | null;
  budget: string | null;
  used: string;
  open_buys: number;
  realised: string;
  risk_limits: Partial<Record<LimitName, string>>;
  pairs: StrategyPair[];
}

export interface Strategies {
  files: StrategyFile[];
  strategies: Strategy[];
  intervals: Interval[];
}

export interface EnteredStrategy {
  name: string;
  parameters: Record<string, SettingValue>;
  run_every: string;
  pairs: string[];
  /** The code that the form was made for. */
  code_hash: string;
  budget: string | null;
  risk_limits: Partial<Record<LimitName, string>>;
}

const EVERY_TEN_SECONDS = 10_000;
const EVERY_HOUR = 3_600_000;

export const strategiesQuery = queryOptions({
  queryKey: ["strategies"],
  queryFn: () => request<Strategies>("GET", "/api/strategies"),
  refetchInterval: EVERY_TEN_SECONDS,
});

/** The pairs that a strategy can trade now. */
export const pairsQuery = queryOptions({
  queryKey: ["pairs"],
  queryFn: () => request<string[]>("GET", "/api/pairs"),
  staleTime: EVERY_HOUR,
});

export function createStrategy(entered: EnteredStrategy & { file: string }) {
  return request<{ id: number }>("POST", "/api/strategies", entered);
}

/** The code is only needed when it may spend or risk more than before. */
export function changeStrategy(id: number, entered: EnteredStrategy & { code?: string }) {
  return request<void>("PUT", `/api/strategies/${id}`, entered);
}

export function switchStrategy(id: number, enabled: boolean) {
  return request<void>("POST", `/api/strategies/${id}/switch`, { enabled });
}

export function switchPair(id: number, symbol: string, enabled: boolean) {
  const path = `/api/strategies/${id}/pairs/${encodeURIComponent(symbol)}/switch`;
  return request<void>("POST", path, { enabled });
}

export function deleteStrategy(id: number) {
  return request<void>("DELETE", `/api/strategies/${id}`);
}
