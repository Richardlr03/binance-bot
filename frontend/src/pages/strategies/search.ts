/** What the address of a strategy's page says about its runs. */
export interface RunSearch {
  kind?: "signals" | "problems" | undefined;
  symbol?: string | undefined;
  page?: number | undefined;
}

/** Always sets everything, because the router keeps what the address says about the rest. */
export function readRuns(search: Record<string, unknown>): RunSearch {
  const { kind, symbol, page } = search;
  return {
    kind: kind === "signals" || kind === "problems" ? kind : undefined,
    symbol: typeof symbol === "string" && symbol ? symbol : undefined,
    page: Number.isInteger(page) && Number(page) > 1 ? Number(page) : undefined,
  };
}
