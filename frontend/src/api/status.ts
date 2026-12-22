import { queryOptions } from "@tanstack/react-query";
import { request } from "./client";

export type Environment = "paper" | "live";

export interface Status {
  environment: Environment;
  binance: "not connected";
}

export const statusQuery = queryOptions({
  queryKey: ["status"],
  queryFn: () => request<Status>("GET", "/api/status"),
});
