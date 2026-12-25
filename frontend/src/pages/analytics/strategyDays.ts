import type { PositionResults, StrategyDay, StrategyResult } from "../../api/analytics";
import type { PositionSide } from "../../api/bot";
import { toTimestamp } from "../../lib/dates";

const DAY = 86_400_000;

/** A strategy, or only its longs or its shorts. */
export interface ResultRow {
  key: string;
  strategy: StrategyResult;
  side: PositionSide | null;
  results: PositionResults;
}

/** Every strategy, with its longs and its shorts below it when it had both. */
export function rowsOf(strategies: StrategyResult[]): ResultRow[] {
  return strategies.flatMap((strategy) => {
    const id = `${strategy.strategy_id}`;
    const sides = strategy.sides.length > 1 ? strategy.sides : [];
    return [
      { key: id, strategy, side: null, results: strategy },
      ...sides.map((results) => ({
        key: `${id} ${results.side}`,
        strategy,
        side: results.side,
        results,
      })),
    ];
  });
}

/** Also the days in between on which nothing was open, so that every bar is one day wide. */
export function everyDay(days: StrategyDay[]): StrategyDay[] {
  const known = new Map(days.map((day) => [day.day, day]));
  const [first, last] = [days[0], days.at(-1)];
  if (!first || !last) return [];
  const all: StrategyDay[] = [];
  for (let time = toTimestamp(first.day); time <= toTimestamp(last.day); time += DAY) {
    const day = new Date(time).toISOString().slice(0, 10);
    all.push(known.get(day) ?? { ...NOTHING, day });
  }
  return all;
}

const NOTHING: Omit<StrategyDay, "day"> = {
  result: "0",
  realised: "0",
  unrealised: "0",
  fees: "0",
  opened: 0,
  closed: 0,
  value_open: "0",
};
