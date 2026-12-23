import { LineChart } from "echarts/charts";
import { GridComponent, MarkLineComponent } from "echarts/components";
import { type EChartsType, init, use } from "echarts/core";
import { LabelLayout } from "echarts/features";
import { SVGRenderer } from "echarts/renderers";
import { type KeyboardEvent, type PointerEvent, useEffect, useMemo, useRef, useState } from "react";
import type { DaySummary } from "../../api/dashboard";
import { formatDay } from "../../lib/dates";
import { formatMoney } from "../../lib/money";
import { axisDates } from "./axisDates";
import { nearest, type Point, shadeGap, toPoints } from "./shading";

use([LineChart, GridComponent, MarkLineComponent, LabelLayout, SVGRenderer]);

interface Props {
  days: DaySummary[];
  picked: DaySummary | null;
  onPick: (day: DaySummary | null) => void;
}

const WIDE = 640;
const STEPS: Record<string, number> = {
  ArrowLeft: -1,
  ArrowDown: -1,
  ArrowRight: 1,
  ArrowUp: 1,
  PageDown: -30,
  PageUp: 30,
};

export function ValueChart({ days, picked, onPick }: Props) {
  const box = useRef<HTMLDivElement>(null);
  const chart = useRef<EChartsType>(null);
  const [width, setWidth] = useState(0);
  const points = useMemo(() => toPoints(days), [days]);
  const index = picked ? days.indexOf(picked) : -1;
  const position = index >= 0 ? index : days.length - 1;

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
    if (width > 0) chart.current?.setOption(drawing(points, width), { notMerge: true });
  }, [points, width]);

  // Runs after every new drawing too, because that clears the marker.
  useEffect(() => {
    if (width > 0) chart.current?.setOption({ series: marker(points, position, index >= 0) });
  }, [points, position, index, width]);

  const point = (event: PointerEvent) => {
    if (!box.current || !chart.current || width === 0) return;
    const x = event.clientX - box.current.getBoundingClientRect().left;
    const time = Number(chart.current.convertFromPixel({ xAxisIndex: 0 }, x));
    onPick(days[nearest(points, time)] ?? null);
  };

  const press = (event: KeyboardEvent) => {
    const step = STEPS[event.key];
    let next: number;
    if (step !== undefined) next = position + step;
    else if (event.key === "Home") next = 0;
    else if (event.key === "End") next = days.length - 1;
    else if (event.key === "Escape") return onPick(null);
    else return;
    event.preventDefault();
    onPick(days[Math.min(Math.max(next, 0), days.length - 1)] ?? null);
  };

  const day = days[position];
  return (
    <div
      ref={box}
      role="slider"
      tabIndex={0}
      aria-label="Portfolio value by day"
      aria-valuemin={0}
      aria-valuemax={days.length - 1}
      aria-valuenow={position}
      aria-valuetext={
        day
          ? `${formatDay(day.day)}: value ${formatMoney(day.portfolio_value)}, net invested ${formatMoney(day.net_invested)} USDT`
          : ""
      }
      // Cuts off the old drawing when the window gets narrower, until the new one is there.
      className="h-full touch-pan-y overflow-hidden rounded"
      onPointerDown={point}
      onPointerMove={point}
      onPointerLeave={() => onPick(null)}
      onBlur={() => onPick(null)}
      onKeyDown={press}
    />
  );
}

function colour(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(`--color-${name}`).trim();
}

function drawing(points: Point[], width: number) {
  const isWide = width >= WIDE;
  // On the right there is room for the names of the lines, or for half of the last date.
  const grid = { left: 58, right: isWide ? 96 : 22, top: 12, bottom: 28 };
  const dates = axisDates(
    points.at(0)?.time ?? 0,
    points.at(-1)?.time ?? 0,
    width - grid.left - grid.right,
  );
  const shades = shadeGap(points);
  const label = { fontSize: 13, fontFamily: getComputedStyle(document.body).fontFamily };
  const hidden = { type: "line", symbol: "none", silent: true, lineStyle: { opacity: 0 } };
  const line = { type: "line", symbol: "none", silent: true };
  const named = (name: string, inkName: string) => ({
    endLabel: { show: isWide, formatter: name, distance: 10, ...label, color: colour(inkName) },
    labelLayout: { moveOverlap: "shiftY" },
  });
  return {
    animation: false,
    useUTC: true,
    grid,
    xAxis: {
      type: "time",
      boundaryGap: false,
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: {
        ...label,
        color: colour("muted"),
        hideOverlap: true,
        customValues: dates.map(({ time }) => time),
        formatter: (time: number) => dates.find((date) => date.time === time)?.text ?? "",
      },
    },
    yAxis: {
      type: "value",
      scale: true,
      splitNumber: 4,
      axisLabel: {
        ...label,
        color: colour("muted"),
        align: "left",
        margin: 58,
        formatter: thousands,
      },
      splitLine: { lineStyle: { color: colour("rule"), width: 1 } },
    },
    series: [
      { ...hidden, stack: "gap", data: shades.map(({ time, low }) => [time, low]) },
      {
        ...hidden,
        stack: "gap",
        areaStyle: { color: colour("gain"), opacity: 0.16 },
        data: shades.map(({ time, gain }) => [time, gain]),
      },
      {
        ...hidden,
        stack: "gap",
        areaStyle: { color: colour("loss"), opacity: 0.2 },
        data: shades.map(({ time, loss }) => [time, loss]),
      },
      {
        ...line,
        ...named("Net invested", "muted"),
        lineStyle: { color: colour("muted"), width: 1.5 },
        data: points.map(({ time, invested }) => [time, invested]),
      },
      {
        ...line,
        ...named("Value", "ink"),
        lineStyle: { color: colour("accent"), width: 2, join: "round", cap: "round" },
        data: points.map(({ time, value }) => [time, value]),
      },
    ],
  };
}

function marker(points: Point[], position: number, isPicked: boolean) {
  const point = points[position];
  return [
    {
      id: "marker",
      type: "line",
      silent: true,
      z: 5,
      symbol: "circle",
      symbolSize: 9,
      itemStyle: { color: colour("accent"), borderColor: colour("pane"), borderWidth: 2 },
      data: point ? [[point.time, point.value]] : [],
      markLine: {
        silent: true,
        symbol: "none",
        animation: false,
        label: { show: false },
        lineStyle: { color: colour("muted"), width: 1, type: "solid" },
        data: point && isPicked ? [{ xAxis: point.time }] : [],
      },
    },
  ];
}

function thousands(value: number): string {
  return value.toLocaleString("en-US");
}
