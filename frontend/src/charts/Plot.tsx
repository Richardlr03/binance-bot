import { type EChartsCoreOption, type EChartsType, init } from "echarts/core";
import { type PointerEvent, useEffect, useRef, useState } from "react";
import { asSlider, clamp, type SliderProps } from "./slider";

interface Drawing {
  /** Everything that only changes with the figures and the width. */
  draw: (width: number) => EChartsCoreOption;
  /** Shows which day or period is meant. */
  mark: (index: number, isPicked: boolean) => EChartsCoreOption;
  /** The one that belongs to a place on the horizontal axis. */
  findIndex: (place: number) => number;
}

/** A chart in which pointing, touching or the arrow keys pick one day or period. */
export function Plot({ draw, mark, findIndex, ...slider }: SliderProps & Drawing) {
  const box = useRef<HTMLDivElement>(null);
  const chart = useRef<EChartsType>(null);
  const [width, setWidth] = useState(0);
  const { count, picked, onPick } = slider;
  const position = clamp(picked ?? count - 1, count);

  useEffect(() => {
    if (!box.current) return;
    const made = init(box.current, null, { renderer: "svg" });
    chart.current = made;
    const observer = new ResizeObserver(([entry]) => {
      made.resize();
      if (entry) setWidth(entry.contentRect.width);
    });
    observer.observe(box.current);
    return () => {
      observer.disconnect();
      made.dispose();
    };
  }, []);

  useEffect(() => {
    if (width === 0) return;
    chart.current?.setOption({ animation: false, ...draw(width) }, { notMerge: true });
  }, [draw, width]);

  // Runs after every new drawing too, because that clears the mark.
  useEffect(() => {
    if (width === 0) return;
    chart.current?.setOption(mark(position, picked !== null));
  }, [mark, position, picked, width]);

  const point = (event: PointerEvent) => {
    if (!box.current || !chart.current || width === 0) return;
    const x = event.clientX - box.current.getBoundingClientRect().left;
    const place = Number(chart.current.convertFromPixel({ xAxisIndex: 0 }, x));
    onPick(clamp(findIndex(place), count));
  };

  return (
    <div
      ref={box}
      {...asSlider(slider)}
      // Cuts off the old drawing when the window gets narrower, until the new one is there.
      className="h-full touch-pan-y overflow-hidden rounded"
      onPointerDown={point}
      onPointerMove={point}
    />
  );
}

/** One of the colours in styles.css. */
export function colour(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(`--color-${name}`).trim();
}

/** How everything that is written in a chart looks. */
export function lettering(name = "muted") {
  const { fontFamily } = getComputedStyle(document.body);
  return { fontSize: 13, fontFamily, color: colour(name) };
}

const DIGIT = 7.8;

/** Figures on the left, with thin lines across. Also says how much room the figures need. */
export function valueAxis(values: number[], format: (value: number) => string) {
  const low = values.reduce((least, value) => Math.min(least, value), Number.POSITIVE_INFINITY);
  const high = values.reduce((most, value) => Math.max(most, value), Number.NEGATIVE_INFINITY);
  // The axis is labelled about four times, with round figures just outside the lowest and highest.
  const step = 10 ** Math.floor(Math.log10((high - low) / 4 || 1));
  const ends = [Math.floor(low / step) * step, Math.ceil(high / step) * step];
  const room = Math.ceil(Math.max(...ends.map((end) => format(end).length)) * DIGIT) + 12;
  return {
    room,
    axis: {
      type: "value",
      scale: true,
      splitNumber: 4,
      axisLabel: { ...lettering(), align: "left", margin: room, formatter: format },
      splitLine: { lineStyle: { color: colour("rule"), width: 1 } },
    },
  };
}
