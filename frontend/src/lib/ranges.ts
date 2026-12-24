import { toTimestamp } from "./dates";

export const RANGES = [
  { value: "1W", name: "1W", label: "One week", days: 7 },
  { value: "1M", name: "1M", label: "One month", days: 30 },
  { value: "3M", name: "3M", label: "Three months", days: 91 },
  { value: "1Y", name: "1Y", label: "One year", days: 365 },
  { value: "All", name: "All", label: "Everything", days: null },
] as const;

export type Range = (typeof RANGES)[number]["value"];

const DAY = 24 * 60 * 60 * 1000;

/** The day on which a range begins that ends on this day. Null for the whole history. */
export function firstDayOf(range: Range, last: string): string | null {
  const length = RANGES.find(({ value }) => value === range)?.days ?? null;
  if (length === null) return null;
  return new Date(toTimestamp(last) - length * DAY).toISOString().slice(0, 10);
}
