// Everything that happened in your account, and the orders that some of it came from.
// Amounts are text, so that nothing is lost on the way.
import { queryOptions } from "@tanstack/react-query";
import { request, requestIfThere, withParameters } from "./client";

export type TransactionType =
  | "buy"
  | "sell"
  | "convert"
  | "dust"
  | "deposit"
  | "withdrawal"
  | "fiat deposit"
  | "fiat withdrawal"
  | "card purchase"
  | "card sale"
  | "p2p"
  | "pay"
  | "reward"
  | "earn"
  | "transfer"
  | "starting funds";

/** "moved" stays in your portfolio. "paid in" and "paid out" is money that went past it. */
export type Role = "received" | "given" | "fee" | "moved" | "paid in" | "paid out";

export interface AmountOfCoin {
  asset: string;
  /** Below zero when it went out. */
  amount: string;
  wallet: "spot" | "funding" | "earn" | null;
  role: Role;
  /** Null when nobody knows, and until the figures were worked out. */
  usdt_value: string | null;
}

/** A whole order, also when Binance filled it in many parts. Or anything else that happened. */
export interface Transaction {
  id: string;
  type: TransactionType;
  occurred_at: string;
  /** The one that was bought or sold, or that came or went. */
  coin: string | null;
  /** Of one coin at that moment, or the average of the order. */
  price: string | null;
  /** What the price is in. Almost always USDT. */
  price_in: string;
  by_hand: boolean;
  note: string | null;
  amounts: AmountOfCoin[];
  /** When it sold a coin and it is known what that had cost, and when it closed a short. */
  profit: string | null;
}

export type OrderState = "open" | "filled" | "not filled";
export type Side = "BUY" | "SELL";

export interface Order {
  symbol: string;
  /** Null when Binance does not list the pair any more. */
  coin: string | null;
  /** What its prices are in. */
  price_in: string | null;
  order_id: string;
  side: string;
  type: string;
  /** As Binance calls it. */
  status: string;
  /** Null for an order that takes the best price it can get. */
  price: string | null;
  stop_price: string | null;
  quantity: string;
  executed_quantity: string;
  placed_at: string;
  average_price: string | null;
  value: string | null;
  fees: string | null;
  profit: string | null;
}

/** What both lists can look for. Everything that is not there matches. */
interface Wanted {
  coin?: string | undefined;
  /** Moments. The last one is not included any more. */
  since?: string | undefined;
  until?: string | undefined;
  search?: string | undefined;
  page?: number | undefined;
}

export interface WantedTransactions extends Wanted {
  type?: TransactionType | undefined;
  with_fee?: boolean | undefined;
}

export interface WantedOrders extends Wanted {
  state?: OrderState | undefined;
  side?: Side | undefined;
}

export interface List<Row> {
  /** All that match, also those on other pages. */
  total: number;
  page_size: number;
  rows: Row[];
}

export interface TransactionsFound extends List<Transaction> {
  /** Of all that match, in USDT. */
  fees: string;
  /** They are not part of the sum. All of them are, until the figures were worked out. */
  fees_without_value: number;
}

const EVERY_HALF_MINUTE = 30_000;

export const transactionsQuery = (wanted: WantedTransactions) =>
  queryOptions({
    queryKey: ["transactions", wanted],
    queryFn: () =>
      request<TransactionsFound>("GET", withParameters("/api/transactions", { ...wanted })),
    refetchInterval: EVERY_HALF_MINUTE,
  });

export const ordersQuery = (wanted: WantedOrders) =>
  queryOptions({
    queryKey: ["orders", wanted],
    queryFn: () => request<List<Order>>("GET", withParameters("/api/orders", { ...wanted })),
    refetchInterval: EVERY_HALF_MINUTE,
  });

export interface Choices {
  /** The most frequent first. Only what is in your history. */
  types: { type: TransactionType; count: number }[];
  coins: string[];
}

/** Null means that no account was ever connected. */
export const choicesQuery = queryOptions({
  queryKey: ["choices"],
  queryFn: () => requestIfThere<Choices>("/api/transactions/choices"),
  refetchInterval: EVERY_HALF_MINUTE,
});
