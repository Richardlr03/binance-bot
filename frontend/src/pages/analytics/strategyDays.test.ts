import { expect, it } from "vitest";
import type { StrategyDay } from "../../api/analytics";
import { everyDay } from "./strategyDays";

const DAY: StrategyDay = {
  day: "2026-02-27",
  result: "5",
  realised: "5",
  unrealised: "0",
  fees: "1",
  opened: 1,
  closed: 1,
  value_held: "0",
};

it("fills the days in between, on which nothing happened", () => {
  const days = everyDay([DAY, { ...DAY, day: "2026-03-02", result: "-3" }]);
  expect(days.map(({ day, result }) => [day, result])).toEqual([
    ["2026-02-27", "5"],
    ["2026-02-28", "0"],
    ["2026-03-01", "0"],
    ["2026-03-02", "-3"],
  ]);
});

it("has nothing to fill without any days", () => {
  expect(everyDay([])).toEqual([]);
  expect(everyDay([DAY])).toEqual([DAY]);
});
