import { queryOptions } from "@tanstack/react-query";
import { request } from "./client";

export type ConnectionStatus =
  "not connected" | "preparing" | "checking" | "connected" | "failing" | "refused";

export interface Connection {
  status: ConnectionStatus;
  /** Why the key was refused, or why it does not work right now. */
  reason: string | null;
  key_type: "ed25519" | "hmac" | null;
  /** The half that you give to Binance. Only while you are connecting. */
  public_key: string | null;
  api_key_last4: string | null;
  restricted_to_address: boolean | null;
  checked_at: string | null;
  /** Stays after disconnecting, because the history stays. */
  account: {
    connected_at: string;
    disconnected_at: string | null;
    account_type: string | null;
    maker_fee: string | null;
    taker_fee: string | null;
  } | null;
}

export type RunStatus = "waiting" | "running" | "finished" | "failed" | "stopped";

export interface StreamProgress {
  name: string;
  title: string;
  note: string | null;
  status: RunStatus;
  steps_done: number;
  steps_total: number | null;
  records: number;
  read_at: string | null;
  error: string | null;
}

export interface Sync {
  program_is_running: boolean;
  /** Whether Binance tells the app at once when something happens. Null while nobody listens. */
  listening: { since: string; problem: string | null } | null;
  run: {
    trigger: "first" | "manual" | "scheduled" | "event";
    status: RunStatus;
    requested_at: string;
    started_at: string | null;
    finished_at: string | null;
    error: string | null;
  } | null;
  next_at: string | null;
  streams: StreamProgress[];
}

export interface Problem {
  occurred_at: string;
  severity: "warning" | "error";
  event: string;
  reason: string | null;
}

/** How often a page looks again: while something is happening, and otherwise. */
const SOON = 1_000;
const LATER = 10_000;

export function isAtWork(sync: Sync | undefined): boolean {
  return sync?.run?.status === "waiting" || sync?.run?.status === "running";
}

export const connectionQuery = queryOptions({
  queryKey: ["binance"],
  queryFn: () => request<Connection>("GET", "/api/binance"),
  refetchInterval: ({ state }) => (state.data?.status === "checking" ? SOON : LATER),
});

export const syncQuery = queryOptions({
  queryKey: ["sync"],
  queryFn: () => request<Sync>("GET", "/api/sync"),
  refetchInterval: ({ state }) => (isAtWork(state.data) ? SOON : LATER),
});

export const problemsQuery = queryOptions({
  queryKey: ["problems"],
  queryFn: () => request<Problem[]>("GET", "/api/problems"),
  refetchInterval: LATER,
});

export function makeKeyPair(): Promise<{ public_key: string }> {
  return request("POST", "/api/binance/key-pair");
}

export interface Keys {
  api_key: string;
  /** Only for the older kind of key. */
  secret?: string;
  code: string;
}

export function connect(keys: Keys): Promise<void> {
  return request("POST", "/api/binance/connect", keys);
}

export function disconnect(code: string): Promise<void> {
  return request("POST", "/api/binance/disconnect", { code });
}

export function startSync(): Promise<void> {
  return request("POST", "/api/sync");
}
