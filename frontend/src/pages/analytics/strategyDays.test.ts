import { expect, it } from "vitest";
import type { PositionResults, StrategyDay, StrategyResult } from "../../api/analytics";
import { everyDay, rowsOf } from "./strategyDays";

const DAY: StrategyDay = {
  day: "2026-02-27",
  result: "5",
  realised: "5",
  unrealised: "0",
  fees: "1",
  opened: 1,
  closed: 1,
  value_open: "0",
};
const RESULTS: PositionResults = {
  result: "5",
  realised: "5",
  unrealised: "0",
  fees: "1",
  opened: 1,
  days: [DAY],
  trades: {
    closed: 1,
    wins: 1,
    losses: 0,
    win_rate: "1",
    average_win: "5",
    average_loss: null,
    profit_factor: null,
    average_holding_seconds: 60,
  },
};

it("shows longs and shorts below a strategy that had both", () => {
  const strategy: StrategyResult = {
    ...RESULTS,
    strategy_id: 1,
    name: "Averages",
    deleted: false,
    sides: [{ ...RESULTS, side: "long" }],
  };
  // Its only side would just repeat the same figures.
  expect(rowsOf([strategy]).map(({ side }) => side)).toEqual([null]);
  const both = rowsOf([
    { ...strategy, sides: [...strategy.sides, { ...RESULTS, side: "short", result: "-2" }] },
  ]);
  expect(both.map(({ key, side, results }) => [key, side, results.result])).toEqual([
    ["1", null, "5"],
    ["1 long", "long", "5"],
    ["1 short", "short", "-2"],
  ]);
});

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
