// Daily figures are for UTC days, like Binance's own daily statistics.
const DAY = new Intl.DateTimeFormat("en-GB", {
  day: "numeric",
  month: "short",
  year: "numeric",
  timeZone: "UTC",
});

// The moment something happened is shown on your own clock.
const MOMENT = new Intl.DateTimeFormat("en-GB", {
  day: "numeric",
  month: "short",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
});

/** "2026-10-14" becomes "14 Oct 2026". */
export function formatDay(day: string): string {
  return DAY.format(toTimestamp(day));
}

/** "2026-10-14T03:05:00Z" becomes "14 Oct 2026, 14:05" in Sydney. */
export function formatMoment(moment: string): string {
  return MOMENT.format(Date.parse(moment));
}

export function toTimestamp(day: string): number {
  return Date.parse(`${day}T00:00:00Z`);
}
