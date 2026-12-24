import type {
  OrderState,
  Side,
  TransactionType,
  WantedOrders,
  WantedTransactions,
} from "../../api/transactions";
import { beginningOf, readDay } from "../../lib/dates";

/** What each kind of transaction is called. */
export const TYPES: Record<TransactionType, string> = {
  trade: "Trade",
  convert: "Convert",
  dust: "Small balances to BNB",
  deposit: "Deposit",
  withdrawal: "Withdrawal",
  "fiat deposit": "Bank deposit",
  "fiat withdrawal": "Bank withdrawal",
  "card purchase": "Card purchase",
  "card sale": "Sale to a card",
  p2p: "P2P trade",
  pay: "Binance Pay",
  reward: "Reward",
  earn: "Simple Earn",
  transfer: "Transfer",
  "starting funds": "Starting funds",
};

export const STATES: Record<OrderState, string> = {
  open: "Open",
  filled: "Filled",
  "not filled": "Cancelled or expired",
};

export const SIDES: Record<Side, string> = { BUY: "Buy", SELL: "Sell" };

/** Everything in the address of this page. What is not there matches everything. */
export interface ListSearch {
  /** The transactions are shown when this is not there. */
  show?: "orders" | undefined;
  type?: TransactionType | undefined;
  with_fee?: true | undefined;
  state?: OrderState | undefined;
  side?: Side | undefined;
  coin?: string | undefined;
  from?: string | undefined;
  to?: string | undefined;
  search?: string | undefined;
  page?: number | undefined;
}

/** Always sets everything, because the router keeps what the address says about the rest. */
export function readList(search: Record<string, unknown>): Required<ListSearch> {
  return {
    show: search.show === "orders" ? "orders" : undefined,
    type: oneOf(TYPES, search.type),
    with_fee: search.with_fee === true ? true : undefined,
    state: oneOf(STATES, search.state),
    side: oneOf(SIDES, search.side),
    coin: text(search.coin),
    from: readDay(search.from),
    to: readDay(search.to),
    search: text(search.search),
    page:
      Number.isInteger(search.page) && Number(search.page) > 1 ? Number(search.page) : undefined,
  };
}

function oneOf<Name extends string>(names: Record<Name, string>, value: unknown): Name | undefined {
  return typeof value === "string" && Object.hasOwn(names, value) ? (value as Name) : undefined;
}

/** The router reads 123 as a number, but here it is the number of an order. */
function text(value: unknown): string | undefined {
  return typeof value === "string" || typeof value === "number"
    ? `${value}` || undefined
    : undefined;
}

export function wantedTransactions(search: ListSearch): WantedTransactions {
  const { type, with_fee, coin, search: words, page } = search;
  return { type, with_fee, coin, ...momentsOf(search), search: words, page };
}

export function wantedOrders(search: ListSearch): WantedOrders {
  const { state, side, coin, search: words, page } = search;
  return { state, side, coin, ...momentsOf(search), search: words, page };
}

/** The lists show times on your own clock, so your own days count here. */
function momentsOf({ from, to }: ListSearch) {
  return { since: from && beginningOf(from), until: to && beginningOf(to, 1) };
}

/** Whether anything is left out of the list that is shown. */
export function isFiltered(search: ListSearch): boolean {
  const { page, ...filters } = search.show ? wantedOrders(search) : wantedTransactions(search);
  return Object.values(filters).some((value) => value !== undefined);
}
