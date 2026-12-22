import type { DaySummary } from "../../api/dashboard";
import { toTimestamp } from "../../lib/dates";

export interface Point {
  time: number;
  value: number;
  invested: number;
}

export interface Shade {
  time: number;
  /** The lower of the two lines. The shading starts here. */
  low: number;
  gain: number;
  loss: number;
}

/** Charts work with ordinary numbers. Everything written as a figure uses the exact text. */
export function toPoints(days: DaySummary[]): Point[] {
  return days.map((day) => ({
    time: toTimestamp(day.day),
    value: Number(day.portfolio_value),
    invested: Number(day.net_invested),
  }));
}

/** The gap between the value and the money put in, which is the profit or the loss. */
export function shadeGap(points: Point[]): Shade[] {
  const shades: Shade[] = [];
  for (const [index, point] of points.entries()) {
    const previous = points[index - 1];
    if (previous) {
      const before = previous.value - previous.invested;
      const after = point.value - point.invested;
      if (before * after < 0) {
        // The lines cross between these days. Without a point there, both shadings would overlap.
        const part = before / (before - after);
        shades.push({
          time: previous.time + part * (point.time - previous.time),
          low: previous.value + part * (point.value - previous.value),
          gain: 0,
          loss: 0,
        });
      }
    }
    shades.push({
      time: point.time,
      low: Math.min(point.value, point.invested),
      gain: Math.max(0, point.value - point.invested),
      loss: Math.max(0, point.invested - point.value),
    });
  }
  return shades;
}

/** The index of the point closest in time. */
export function nearest(points: Point[], time: number): number {
  let low = 0;
  let high = points.length - 1;
  while (low < high) {
    const middle = Math.floor((low + high) / 2);
    const here = points[middle];
    const next = points[middle + 1];
    if (!here || !next || time - here.time < next.time - time) high = middle;
    else low = middle + 1;
  }
  return low;
}
