import type { Span, Unit } from "../../api/analytics";
import { readDay, toTimestamp } from "../../lib/dates";
import { firstDayOf, RANGES, type Range } from "../../lib/ranges";

/** The part of the address that says which period this page is about. */
export interface PeriodSearch {
  /** Counted back from the last day, so that a bookmark moves along with it. */
  range?: Range | undefined;
  from?: string | undefined;
  to?: string | undefined;
}

/** Always sets everything, because the router keeps what the address says about the rest. */
export function readPeriod(search: Record<string, unknown>): PeriodSearch {
  const range = RANGES.find(({ value }) => value === search.range)?.value;
  return range
    ? { range, from: undefined, to: undefined }
    : { range: undefined, from: readDay(search.from), to: readDay(search.to) };
}

/** Without anything in the address it is the whole history. */
export function spanOf({ range, from, to }: PeriodSearch, lastDay: string): Span {
  return { from: (range ? firstDayOf(range, lastDay) : from) ?? null, to: to ?? null };
}

/** The button that belongs to a period. None when you chose the days yourself. */
export function rangeOf({ range, from, to }: PeriodSearch): Range | null {
  return range ?? (from || to ? null : "All");
}

/** Few enough bars to compare, and more than one or two. */
export function unitFor(days: number): Unit {
  if (days <= 31) return "day";
  if (days <= 182) return "week";
  return days <= 3 * 366 ? "month" : "year";
}

const DAY_NAME = new Intl.DateTimeFormat("en-GB", {
  day: "numeric",
  month: "short",
  timeZone: "UTC",
});
const MONTH_NAME = new Intl.DateTimeFormat("en-GB", { month: "short", timeZone: "UTC" });

// Pixels from the middle of one name to the middle of the next.
const ROOM_FOR_DAY = 60;
const ROOM_FOR_MONTH = 48;

/** How many bars there can be from one name to the next. */
const STEPS: Record<Unit, number[]> = {
  day: [1, 2, 7],
  week: [1, 2, 4],
  month: [],
  year: [1, 2, 5, 10],
};
const BARS_IN_MONTH: Record<Unit, number> = { day: 28, week: 4, month: 1, year: 1 / 12 };

/** What is written below each bar. Empty where there is no room, but always evenly spaced. */
export function barNames(unit: Unit, firstDays: string[], barWidth: number): string[] {
  const dates = firstDays.map((day) => new Date(toTimestamp(day)));
  const step = STEPS[unit].find((bars) => bars * barWidth >= ROOM_FOR_DAY);
  if (step === undefined) return monthNames(unit, dates, barWidth);
  // Counted back from the last bar, so that this one always has its name.
  return dates.map((date, index) => {
    if ((dates.length - 1 - index) % step !== 0) return "";
    return unit === "year" ? `${date.getUTCFullYear()}` : DAY_NAME.format(date);
  });
}

function monthNames(unit: Unit, dates: Date[], barWidth: number): string[] {
  const perMonth = BARS_IN_MONTH[unit] * barWidth;
  const step = [1, 2, 3, 6].find((months) => months * perMonth >= ROOM_FOR_MONTH) ?? 12;
  return dates.map((date, index) => {
    const month = date.getUTCMonth();
    // The first bar may be in the middle of its month.
    const isNewMonth = unit === "month" || (index > 0 && dates[index - 1]?.getUTCMonth() !== month);
    if (!isNewMonth || month % step !== 0) return "";
    // January carries the year, which places all the months after it.
    return month === 0 ? `${date.getUTCFullYear()}` : MONTH_NAME.format(date);
  });
}
