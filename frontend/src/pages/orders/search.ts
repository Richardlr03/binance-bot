import type { EntryKind, Outcome, WantedEntries } from "../../api/bot";
import { beginningOf, readDay } from "../../lib/dates";

export const KINDS: Record<EntryKind, string> = {
  buy: "Buy",
  sell: "Sale by a signal",
  "stop-loss": "Stop-loss",
  "take-profit": "Take-profit",
};

export const OUTCOMES: Record<Outcome, string> = {
  open: "Not finished",
  filled: "Filled",
  "not filled": "Not filled",
  rejected: "Rejected",
};

/** Everything in the address of the order history. What is not there matches everything. */
export interface EntrySearch {
  strategy?: number | undefined;
  symbol?: string | undefined;
  kind?: EntryKind | undefined;
  outcome?: Outcome | undefined;
  from?: string | undefined;
  to?: string | undefined;
  page?: number | undefined;
}

/** Always sets everything, because the router keeps what the address says about the rest. */
export function readEntries(search: Record<string, unknown>): Required<EntrySearch> {
  return {
    strategy: numberIn(search.strategy, 1),
    symbol: typeof search.symbol === "string" && search.symbol ? search.symbol : undefined,
    kind: oneOf(KINDS, search.kind),
    outcome: oneOf(OUTCOMES, search.outcome),
    from: readDay(search.from),
    to: readDay(search.to),
    page: numberIn(search.page, 2),
  };
}

function numberIn(value: unknown, smallest: number): number | undefined {
  return Number.isInteger(value) && Number(value) >= smallest ? Number(value) : undefined;
}

function oneOf<Name extends string>(names: Record<Name, string>, value: unknown): Name | undefined {
  return typeof value === "string" && Object.hasOwn(names, value) ? (value as Name) : undefined;
}

/** The list shows times on your own clock, so your own days count here. */
export function wantedEntries({ from, to, ...rest }: EntrySearch): WantedEntries {
  return { ...rest, since: from && beginningOf(from), until: to && beginningOf(to, 1) };
}

export function isFiltered({ page, ...filters }: EntrySearch): boolean {
  return Object.values(filters).some((value) => value !== undefined);
}
