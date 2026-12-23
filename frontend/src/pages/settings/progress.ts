import type { StreamProgress } from "../../api/binance";

/** From 0 to 1. Counts every step the same, although some take longer. */
export function overallProgress(streams: StreamProgress[]): number {
  let done = 0;
  let total = 0;
  for (const stream of streams) {
    // One that has not started has an unknown number of steps, so it counts as one step to do.
    total += stream.steps_total ?? 1;
    done += stream.status === "finished" ? (stream.steps_total ?? 1) : stream.steps_done;
  }
  return total === 0 ? 0 : done / total;
}

/** Rounded down, so that it never says 100% before it is done. */
export function percent(ratio: number): string {
  return `${Math.floor(ratio * 100)}%`;
}
