import { expect, it } from "vitest";
import { axisDates } from "./axisDates";

const DAY = 24 * 60 * 60 * 1000;
const TODAY = Date.UTC(2026, 11, 22);

const texts = (days: number, width: number) =>
  axisDates(TODAY - days * DAY, TODAY, width).map(({ text }) => text);

it("counts back from the last day in even steps", () => {
  expect(texts(3, 700)).toEqual(["19 Dec", "20 Dec", "21 Dec", "22 Dec"]);
  expect(texts(30, 700)).toEqual(["24 Nov", "1 Dec", "8 Dec", "15 Dec", "22 Dec"]);
});

it("names months once days no longer fit, with the year in January", () => {
  expect(texts(91, 300)).toEqual(["Oct", "Nov", "Dec"]);
  expect(texts(365, 300)).toEqual(["2026", "Apr", "Jul", "Oct"]);
  expect(texts(400, 600)).toEqual(["2026", "Mar", "May", "Jul", "Sept", "Nov"]);
  expect(texts(5 * 365, 300)).toEqual(["2022", "2023", "2024", "2025", "2026"]);
});

it("shows the date of a single day", () => {
  expect(texts(0, 700)).toEqual(["22 Dec"]);
});

it("always leaves room between two dates, and never leaves the chart", () => {
  for (let days = 1; days < 1500; days += 13) {
    for (const width of [250, 300, 500, 700, 1150, 2000]) {
      const first = TODAY - days * DAY;
      const times = axisDates(first, TODAY, width).map(({ time }) => time);
      const steps = times.slice(1).map((time, index) => time - (times[index] ?? 0));
      const where = `${days} days in ${width} pixels`;
      expect(
        times.every((time) => time >= first && time <= TODAY),
        where,
      ).toBe(true);
      expect((Math.min(...steps) / (days * DAY)) * width, where).toBeGreaterThanOrEqual(48);
      // Months differ by up to three days, and steps of several months by a little more.
      expect(Math.max(...steps) - Math.min(...steps, Number.MAX_VALUE), where).toBeLessThan(
        5 * DAY,
      );
    }
  }
});
