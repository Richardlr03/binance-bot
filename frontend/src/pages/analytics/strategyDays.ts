import type { StrategyDay } from "../../api/analytics";
import { toTimestamp } from "../../lib/dates";

const DAY = 86_400_000;

/** Also the days in between on which it held nothing, so that every bar is one day wide. */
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
  value_held: "0",
};
