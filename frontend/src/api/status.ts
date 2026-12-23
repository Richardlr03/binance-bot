import { queryOptions, useSuspenseQuery } from "@tanstack/react-query";
import type { ConnectionStatus } from "./binance";
import { request } from "./client";

export interface Status {
  environment: "paper" | "live";
  /** The settings of this app decide this. There is no switch for it on any page. */
  binance_account: "demo" | "real";
  binance: ConnectionStatus;
}

export const statusQuery = queryOptions({
  queryKey: ["status"],
  queryFn: () => request<Status>("GET", "/api/status"),
});

/** Demo Trading is Binance's own practice environment. It only has trades and a Spot balance. */
export function useIsDemo(): boolean {
  return useSuspenseQuery(statusQuery).data.binance_account === "demo";
}
