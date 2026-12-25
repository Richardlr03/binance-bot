// Amounts are text, so that nothing is lost on the way.
import { queryOptions } from "@tanstack/react-query";
import { request, requestIfThere } from "./client";

export interface Holding {
  asset: string;
  spot: string;
  funding: string;
  earn: string;
  /** The part of Spot that is locked in open orders. */
  in_orders: string;
  total: string;
  /** In USDT, like the ones below. Null when Binance has no price, and until it was read. */
  price: string | null;
  value: string | null;
  /**
   * What you paid for all of it, without what open shorts got for the coins that they sold. Null
   * while the figures do not include all of it yet, like everything below.
   */
  cost: string | null;
  /** Also of the open shorts. */
  unrealised: string | null;
  /** How many coins they sold and will buy back, and how much they got. */
  in_shorts: string | null;
  shorts_entry: string | null;
}

export interface OpenOrder {
  symbol: string;
  side: string;
  type: string;
  price: string;
  stop_price: string;
  quantity: string;
  executed_quantity: string;
  placed_at: string;
}

export interface Difference {
  asset: string;
  ledger_amount: string;
  binance_amount: string;
  difference: string;
  explanation: string;
}

export interface OpenRecord {
  title: string;
  occurred_at: string;
  reason: string;
  needs_attention: boolean;
}

/** A period that Binance cannot supply. */
export interface Gap {
  title: string;
  /** Some of the trading pairs it is about. Empty when it is about everything. */
  pairs: string[];
  pair_count: number;
  after: string;
  before: string;
  reason: string;
}

export type EntryType = "deposit" | "withdrawal" | "reward" | "convert";

export interface EntryByHand {
  id: number;
  type: EntryType;
  occurred_at: string;
  note: string | null;
  amounts: { asset: string; amount: string }[];
}

export interface Portfolio {
  /** When the balances were read. Null until the first sync has read them. */
  as_of: string | null;
  /** Where the history in Demo Trading begins. Always null for your real account. */
  history_from: string | null;
  holdings: Holding[];
  open_orders: OpenOrder[];
  other_wallets: { name: string; value_usdt: string }[];
  /** Null until the history was compared with the balances for the first time. */
  compared_at: string | null;
  coins_that_add_up: number;
  differences: Difference[];
  open_records: OpenRecord[];
  gaps: Gap[];
  by_hand: EntryByHand[];
}

/** Null means that no account was ever connected. */
export const portfolioQuery = queryOptions({
  queryKey: ["portfolio"],
  queryFn: () => requestIfThere<Portfolio>("/api/portfolio"),
  refetchInterval: 10_000,
});

/** For after a reset of your virtual funds. The next sync begins with what you have then. */
export function startAgain(): Promise<void> {
  return request("POST", "/api/portfolio/start-again");
}

export interface NewEntry {
  type: EntryType;
  /** With its time zone, as in "2026-10-14T09:00:00.000Z". */
  occurred_at: string;
  received?: { asset: string; amount: string };
  given?: { asset: string; amount: string };
  note: string;
}

export function addEntry(entry: NewEntry): Promise<void> {
  return request("POST", "/api/portfolio/entries", entry);
}

export function removeEntry(id: number): Promise<void> {
  return request("DELETE", `/api/portfolio/entries/${id}`);
}
