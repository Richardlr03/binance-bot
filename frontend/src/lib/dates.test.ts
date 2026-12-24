import { afterEach, expect, it, vi } from "vitest";
import { beginningOf, formatDays, formatDuration, readDay, startOfDay } from "./dates";
import { firstDayOf } from "./ranges";

afterEach(() => {
  vi.unstubAllEnvs();
});

it("says when a day begins on your own clock", () => {
  vi.stubEnv("TZ", "Asia/Tokyo");
  expect(startOfDay()).toBe("00:00 UTC, which is 09:00 on your clock");
  vi.stubEnv("TZ", "UTC");
  expect(startOfDay()).toBe("00:00 UTC");
});

it("knows when a day begins on your own clock", () => {
  vi.stubEnv("TZ", "Australia/Sydney");
  expect(beginningOf("2026-12-24")).toBe("2026-12-23T13:00:00.000Z");
  expect(beginningOf("2026-12-31", 1)).toBe("2026-12-31T13:00:00.000Z");
  // On this day the clocks go forward, so it has only 23 hours.
  expect(beginningOf("2026-10-04")).toBe("2026-10-03T14:00:00.000Z");
  expect(beginningOf("2026-10-04", 1)).toBe("2026-10-04T13:00:00.000Z");
});

it("writes a period as short as possible", () => {
  expect(formatDays("2026-03-02", "2026-03-08")).toBe("2–8 Mar 2026");
  expect(formatDays("2026-03-30", "2026-04-05")).toBe("30 Mar – 5 Apr 2026");
  expect(formatDays("2026-03-02", "2026-03-02")).toBe("2 Mar 2026");
});

it("only takes real days from an address", () => {
  expect(readDay("2026-02-28")).toBe("2026-02-28");
  for (const other of ["2026-02-30", "2026-13-01", "28 Feb 2026", "", 20260228, null, undefined]) {
    expect(readDay(other)).toBeUndefined();
  }
});

it("writes a length of time in its largest unit", () => {
  expect(formatDuration(12 * 86_400)).toBe("12 days");
  expect(formatDuration(86_400)).toBe("1 day");
  expect(formatDuration(2.5 * 86_400)).toBe("2.5 days");
  expect(formatDuration(5400)).toBe("1.5 hours");
  expect(formatDuration(2400)).toBe("40 minutes");
  expect(formatDuration(0)).toBe("0 seconds");
});

it("counts a range back from the last day", () => {
  expect(firstDayOf("1W", "2026-03-08")).toBe("2026-03-01");
  expect(firstDayOf("1Y", "2026-03-08")).toBe("2025-03-08");
  expect(firstDayOf("All", "2026-03-08")).toBeNull();
});
