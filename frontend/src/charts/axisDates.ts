export interface AxisDate {
  time: number;
  text: string;
}

const DAY = 24 * 60 * 60 * 1000;
const SHORTEST_MONTH = 28 * DAY;

// Pixels from the middle of one date to the middle of the next. "22 Dec" is wider than "Dec".
const ROOM_FOR_DAY = 66;
const ROOM_FOR_MONTH = 48;

const DAY_NAME = new Intl.DateTimeFormat("en-GB", {
  day: "numeric",
  month: "short",
  timeZone: "UTC",
});
const MONTH_NAME = new Intl.DateTimeFormat("en-GB", { month: "short", timeZone: "UTC" });

/** The dates to write below a chart: evenly spaced, and as many as fit in its width. */
export function axisDates(first: number, last: number, width: number): AxisDate[] {
  const pixels = (time: number) => (time / Math.max(last - first, DAY)) * width;

  const days = [1, 2, 7, 14].find((step) => pixels(step * DAY) >= ROOM_FOR_DAY);
  if (days) {
    // Counted back from the last day, so today always has its date.
    const count = Math.floor((last - first) / (days * DAY)) + 1;
    const times = Array.from({ length: count }, (_, steps) => last - steps * days * DAY);
    return times.reverse().map((time) => ({ time, text: DAY_NAME.format(time) }));
  }

  const months = [1, 2, 3, 6].find((step) => pixels(step * SHORTEST_MONTH) >= ROOM_FOR_MONTH) ?? 12;
  const start = new Date(first);
  const dates: AxisDate[] = [];
  for (let month = start.getUTCMonth(); ; month++) {
    const time = Date.UTC(start.getUTCFullYear(), month);
    if (time > last) return dates;
    if (time < first || month % months !== 0) continue;
    // January carries the year, which places all the months after it.
    const text = month % 12 === 0 ? `${new Date(time).getUTCFullYear()}` : MONTH_NAME.format(time);
    dates.push({ time, text });
  }
}
