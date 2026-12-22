// Daily figures are for UTC days, like Binance's own daily statistics.
const DAY = new Intl.DateTimeFormat("en-GB", {
  day: "numeric",
  month: "short",
  year: "numeric",
  timeZone: "UTC",
});

/** "2026-10-14" becomes "14 Oct 2026". */
export function formatDay(day: string): string {
  return DAY.format(toTimestamp(day));
}

export function toTimestamp(day: string): number {
  return Date.parse(`${day}T00:00:00Z`);
}
