import { expect, it } from "vitest";
import type { StreamProgress } from "../../api/binance";
import { overallProgress, percent } from "./progress";

const stream = (
  status: StreamProgress["status"],
  steps_done: number,
  steps_total: number | null,
): StreamProgress => ({
  name: "x",
  title: "X",
  note: null,
  status,
  steps_done,
  steps_total,
  records: 0,
  read_at: null,
  error: null,
});

it("adds up the steps of every kind of record", () => {
  expect(overallProgress([stream("running", 30, 100), stream("finished", 100, 100)])).toBe(0.65);
  expect(overallProgress([stream("waiting", 0, null), stream("finished", 1, 1)])).toBe(0.5);
  expect(overallProgress([])).toBe(0);
});

it("counts what has finished as done, also when it had nothing to do", () => {
  expect(overallProgress([stream("finished", 0, 0), stream("finished", 0, null)])).toBe(1);
});

it("never says 100% too early", () => {
  expect(percent(0.9999)).toBe("99%");
  expect(percent(1)).toBe("100%");
});
