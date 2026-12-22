import { describe, expect, it } from "vitest";
import { nearest, shadeGap } from "./shading";

describe("shadeGap", () => {
  it("separates gains from losses", () => {
    expect(
      shadeGap([
        { time: 0, value: 120, invested: 100 },
        { time: 1, value: 110, invested: 100 },
      ]),
    ).toEqual([
      { time: 0, low: 100, gain: 20, loss: 0 },
      { time: 1, low: 100, gain: 10, loss: 0 },
    ]);
  });

  it("adds a point where the lines cross", () => {
    expect(
      shadeGap([
        { time: 0, value: 130, invested: 100 },
        { time: 4, value: 90, invested: 100 },
      ]),
    ).toEqual([
      { time: 0, low: 100, gain: 30, loss: 0 },
      { time: 3, low: 100, gain: 0, loss: 0 },
      { time: 4, low: 90, gain: 0, loss: 10 },
    ]);
  });

  it("adds no point when the lines only touch", () => {
    const touching = [
      { time: 0, value: 110, invested: 100 },
      { time: 1, value: 100, invested: 100 },
      { time: 2, value: 90, invested: 100 },
    ];
    expect(shadeGap(touching)).toHaveLength(3);
  });
});

it("finds the closest day", () => {
  const points = [0, 10, 20].map((time) => ({ time, value: 0, invested: 0 }));
  expect([-5, 4, 6, 14, 16, 99].map((time) => nearest(points, time))).toEqual([0, 0, 1, 1, 2, 2]);
});
