import type { KeyboardEvent } from "react";

export interface SliderProps {
  /** What it shows, for people who cannot see it. */
  label: string;
  /** How many days or periods there are to point at. */
  count: number;
  /** The one that is pointed at. The last one is described when there is none. */
  picked: number | null;
  onPick: (index: number | null) => void;
  /** Says the figures of one of them. */
  describe: (index: number) => string;
}

const STEPS: Record<string, number> = {
  ArrowLeft: -1,
  ArrowDown: -1,
  ArrowRight: 1,
  ArrowUp: 1,
  PageDown: -30,
  PageUp: 30,
};

export function clamp(index: number, count: number): number {
  return Math.max(0, Math.min(index, count - 1));
}

/** Makes every chart a slider: the arrow keys pick a day, and it is read out loud. */
export function asSlider({ label, count, picked, onPick, describe }: SliderProps) {
  const position = clamp(picked ?? count - 1, count);
  const press = (event: KeyboardEvent) => {
    const step = STEPS[event.key];
    let next: number;
    if (step !== undefined) next = position + step;
    else if (event.key === "Home") next = 0;
    else if (event.key === "End") next = count - 1;
    else if (event.key === "Escape") return onPick(null);
    else return;
    event.preventDefault();
    onPick(clamp(next, count));
  };
  return {
    role: "slider",
    tabIndex: 0,
    "aria-label": label,
    "aria-valuemin": 0,
    "aria-valuemax": count - 1,
    "aria-valuenow": position,
    "aria-valuetext": describe(position),
    onKeyDown: press,
    onBlur: () => onPick(null),
    onPointerLeave: () => onPick(null),
  } as const;
}
