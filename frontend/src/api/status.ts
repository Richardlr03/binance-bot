import { queryOptions, useSuspenseQuery } from "@tanstack/react-query";
import type { ConnectionStatus } from "./binance";
import { request } from "./client";

export interface Status {
  environment: "paper" | "live";
  /** The settings of this app decide this. There is no switch for it on any page. */
  binance_account: "demo" | "real";
  binance: ConnectionStatus;
  /** Another one as soon as any page could have something new to show. */
  changed: string;
}

const EVERY_TWO_SECONDS = 2_000;

export const statusQuery = queryOptions({
  queryKey: ["status"],
  queryFn: () => request<Status>("GET", "/api/status"),
  // A small question. Only when its answer changes, the page asks for everything else again.
  refetchInterval: EVERY_TWO_SECONDS,
});

/** Demo Trading is Binance's own practice environment. It only has trades and a Spot balance. */
export function useIsDemo(): boolean {
  return useSuspenseQuery(statusQuery).data.binance_account === "demo";
}
