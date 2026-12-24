export interface Shade {
  time: number;
  /** The lower of the two lines. The shading starts here. */
  low: number;
  gain: number;
  loss: number;
}

/** The space between a line and the one it is compared with: a gain above it, a loss below. */
export function shadeGap(times: number[], line: number[], compared: number[]): Shade[] {
  const shades: Shade[] = [];
  for (const [index, time] of times.entries()) {
    const here = line[index] ?? 0;
    const other = compared[index] ?? 0;
    const lastTime = times[index - 1];
    if (lastTime !== undefined) {
      const last = line[index - 1] ?? 0;
      const before = last - (compared[index - 1] ?? 0);
      const after = here - other;
      if (before * after < 0) {
        // The lines cross between these days. Without a point there, both shadings would overlap.
        const part = before / (before - after);
        shades.push({
          time: lastTime + part * (time - lastTime),
          low: last + part * (here - last),
          gain: 0,
          loss: 0,
        });
      }
    }
    shades.push({
      time,
      low: Math.min(here, other),
      gain: Math.max(0, here - other),
      loss: Math.max(0, other - here),
    });
  }
  return shades;
}

/** The index of the closest time. */
export function nearest(times: number[], time: number): number {
  let low = 0;
  let high = times.length - 1;
  while (low < high) {
    const middle = Math.floor((low + high) / 2);
    const here = times[middle];
    const next = times[middle + 1];
    if (here === undefined || next === undefined || time - here < next - time) high = middle;
    else low = middle + 1;
  }
  return low;
}
