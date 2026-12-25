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

const EXACT = new Intl.DateTimeFormat("en-GB", {
  day: "numeric",
  month: "short",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
});

/** "14 Oct, 14:05:09", for prices, and for things that follow each other within seconds. */
export function formatExactly(moment: string): string {
  return EXACT.format(Date.parse(moment));
}

/** When a day begins: "00:00 UTC, which is 11:00 on your clock" in Sydney. */
export function startOfDay(): string {
  const clock = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit" });
  const here = clock.format(new Date().setUTCHours(0, 0, 0, 0));
  return here === "00:00" ? "00:00 UTC" : `00:00 UTC, which is ${here} on your clock`;
}

/** The moment at which a day, or a later one, begins on your own clock. */
export function beginningOf(day: string, daysLater = 0): string {
  const beginning = new Date(`${day}T00:00`);
  beginning.setDate(beginning.getDate() + daysLater);
  return beginning.toISOString();
}

export function toTimestamp(day: string): number {
  return Date.parse(`${day}T00:00:00Z`);
}

/** "2–8 Mar 2026", "30 Mar – 5 Apr 2026", or just the day when both are the same. */
export function formatDays(first: string, last: string): string {
  // Browsers do not agree on the spaces around the dash.
  const [start = "", end] = DAY.formatRange(toTimestamp(first), toTimestamp(last)).split(/\s*–\s*/);
  if (end === undefined) return start;
  return start.includes(" ") ? `${start} – ${end}` : `${start}–${end}`;
}

/** Only a real day in the form "2026-10-14". Anything else in an address counts as not given. */
export function readDay(value: unknown): string | undefined {
  if (typeof value !== "string" || !/^\d{4}-\d\d-\d\d$/.test(value)) return undefined;
  const time = toTimestamp(value);
  // The browser turns 31 June into 1 July, which is not what was asked for.
  return Number.isNaN(time) || new Date(time).toISOString().slice(0, 10) !== value
    ? undefined
    : value;
}

const DURATIONS = [
  { unit: "day", seconds: 86_400 },
  { unit: "hour", seconds: 3600 },
  { unit: "minute", seconds: 60 },
];

/** "12 days", "2.5 days" or "40 minutes" */
export function formatDuration(seconds: number): string {
  const { unit, seconds: length } = DURATIONS.find((each) => seconds >= each.seconds) ?? {
    unit: "second",
    seconds: 1,
  };
  const count = seconds / length;
  return new Intl.NumberFormat("en-GB", {
    style: "unit",
    unit,
    unitDisplay: "long",
    maximumFractionDigits: count < 10 ? 1 : 0,
  }).format(count);
}
