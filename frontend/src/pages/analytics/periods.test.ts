import { describe, expect, it } from "vitest";
import { barNames, rangeOf, readPeriod, spanOf, unitFor } from "./periods";

describe("the period in the address", () => {
  it("is everything when nothing is given", () => {
    const search = readPeriod({});
    expect(spanOf(search, "2026-12-24")).toEqual({ from: null, to: null });
    expect(rangeOf(search)).toBe("All");
  });

  it("counts a range back from the last day", () => {
    const search = readPeriod({ range: "1M", from: "2026-01-01", to: "2026-01-31" });
    expect(search).toEqual({ range: "1M" });
    expect(spanOf(search, "2026-12-24")).toEqual({ from: "2026-11-24", to: null });
    expect(rangeOf(search)).toBe("1M");
  });

  it("can be any days", () => {
    const search = readPeriod({ from: "2026-02-01", to: "2026-02-28" });
    expect(spanOf(search, "2026-12-24")).toEqual({ from: "2026-02-01", to: "2026-02-28" });
    expect(rangeOf(search)).toBeNull();
  });

  it("ignores what makes no sense", () => {
    const search = readPeriod({ range: "2W", from: "yesterday", to: 20261224 });
    expect(spanOf(search, "2026-12-24")).toEqual({ from: null, to: null });
  });
});

it("chooses bars that can be compared", () => {
  expect([1, 31, 32, 182, 183, 1098, 1099].map(unitFor)).toEqual([
    "day",
    "day",
    "week",
    "week",
    "month",
    "month",
    "year",
  ]);
});

describe("the names below the bars", () => {
  const days = Array.from({ length: 70 }, (_, index) =>
    new Date(Date.UTC(2026, 11, 1 + index)).toISOString().slice(0, 10),
  );
  const shown = (names: string[]) => names.filter(Boolean);

  it("name every bar when there is room", () => {
    expect(barNames("day", days.slice(0, 3), 80)).toEqual(["1 Dec", "2 Dec", "3 Dec"]);
    expect(barNames("month", ["2026-11-14", "2026-12-01", "2027-01-01"], 80)).toEqual([
      "Nov",
      "Dec",
      "2027",
    ]);
    expect(barNames("year", ["2025-06-01", "2026-01-01"], 200)).toEqual(["2025", "2026"]);
  });

  it("leave some out when there is less room, but never the last one", () => {
    expect(shown(barNames("day", days.slice(0, 16), 10))).toEqual(["2 Dec", "9 Dec", "16 Dec"]);
    const names = barNames("day", days.slice(0, 6), 30);
    expect(names).toEqual(["", "2 Dec", "", "4 Dec", "", "6 Dec"]);
  });

  it("only name the months of narrow bars", () => {
    const names = barNames("day", days, 3);
    expect(shown(names)).toEqual(["2027", "Feb"]);
    expect(names.indexOf("2027")).toBe(31);
    // A week that begins in one month and ends in the next belongs to the first.
    const weeks = ["2026-12-21", "2026-12-28", "2027-01-04", "2027-01-11"];
    expect(barNames("week", weeks, 14)).toEqual(["", "", "2027", ""]);
  });

  it("keep to the same months every year", () => {
    const months = Array.from({ length: 30 }, (_, index) =>
      new Date(Date.UTC(2025, 1 + index)).toISOString().slice(0, 10),
    );
    expect(shown(barNames("month", months, 20))).toEqual([
      "Apr",
      "Jul",
      "Oct",
      "2026",
      "Apr",
      "Jul",
      "Oct",
      "2027",
      "Apr",
      "Jul",
    ]);
  });
});
