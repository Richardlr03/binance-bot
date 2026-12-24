import { describe, expect, it } from "vitest";
import { nearest, shadeGap } from "./shading";

describe("shadeGap", () => {
  it("separates gains from losses", () => {
    expect(shadeGap([0, 1], [120, 110], [100, 100])).toEqual([
      { time: 0, low: 100, gain: 20, loss: 0 },
      { time: 1, low: 100, gain: 10, loss: 0 },
    ]);
  });

  it("adds a point where the lines cross", () => {
    expect(shadeGap([0, 4], [130, 90], [100, 100])).toEqual([
      { time: 0, low: 100, gain: 30, loss: 0 },
      { time: 3, low: 100, gain: 0, loss: 0 },
      { time: 4, low: 90, gain: 0, loss: 10 },
    ]);
  });

  it("adds no point when the lines only touch", () => {
    expect(shadeGap([0, 1, 2], [110, 100, 90], [100, 100, 100])).toHaveLength(3);
  });
});

it("finds the closest day", () => {
  const times = [0, 10, 20];
  expect([-5, 4, 6, 14, 16, 99].map((time) => nearest(times, time))).toEqual([0, 0, 1, 1, 2, 2]);
});
