import { LineChart } from "echarts/charts";
import { GridComponent, MarkLineComponent } from "echarts/components";
import { use } from "echarts/core";
import { LabelLayout } from "echarts/features";
import { SVGRenderer } from "echarts/renderers";
import { useCallback, useMemo } from "react";
import { toTimestamp } from "../lib/dates";
import { axisDates } from "./axisDates";
import { colour, lettering, Plot, valueAxis } from "./Plot";
import { nearest, shadeGap } from "./shading";
import type { SliderProps } from "./slider";

use([LineChart, GridComponent, MarkLineComponent, LabelLayout, SVGRenderer]);

export interface Line {
  /** Empty for a line that needs no name, such as one at zero. */
  name: string;
  values: number[];
  isDashed?: boolean;
}

interface Props extends Omit<SliderProps, "count"> {
  days: string[];
  /** The first one is the one it is about. The others are there to compare it with. */
  lines: Line[];
  /** Colours the space between the first two lines, as a gain or a loss. */
  isShaded?: boolean;
  format: (value: number) => string;
}

const WIDE = 640;
const HIDDEN = { type: "line", symbol: "none", silent: true, lineStyle: { opacity: 0 } };

/** Lines with a point for every day. */
export default function TimeChart({ days, lines, isShaded = false, format, ...plot }: Props) {
  const times = useMemo(() => days.map(toTimestamp), [days]);

  const draw = useCallback(
    (width: number) => {
      const isWide = width >= WIDE;
      const { axis, room } = valueAxis(
        lines.flatMap((line) => line.values),
        format,
      );
      // On the right there is room for the names of the lines, or for half of the last date.
      const longest = Math.max(...lines.map((line) => line.name.length));
      const grid = { left: room, right: isWide ? 18 + longest * 7 : 22, top: 12, bottom: 28 };
      const dates = axisDates(times.at(0) ?? 0, times.at(-1) ?? 0, width - grid.left - grid.right);
      return {
        useUTC: true,
        grid,
        xAxis: {
          type: "time",
          boundaryGap: false,
          axisLine: { show: false },
          axisTick: { show: false },
          axisLabel: {
            ...lettering(),
            hideOverlap: true,
            customValues: dates.map(({ time }) => time),
            formatter: (time: number) => dates.find((date) => date.time === time)?.text ?? "",
          },
        },
        yAxis: axis,
        series: [
          ...(isShaded ? shades(times, lines) : []),
          // The first line is drawn last, on top of the others.
          ...lines.map((line, index) => drawLine(times, line, index === 0, isWide)).reverse(),
        ],
      };
    },
    [times, lines, isShaded, format],
  );

  const mark = useCallback(
    (index: number, isPicked: boolean) => {
      const time = times[index] ?? 0;
      return {
        series: {
          id: "mark",
          type: "line",
          silent: true,
          z: 5,
          symbol: "circle",
          symbolSize: 9,
          itemStyle: { color: colour("accent"), borderColor: colour("pane"), borderWidth: 2 },
          data: [[time, lines[0]?.values[index] ?? 0]],
          markLine: {
            silent: true,
            symbol: "none",
            animation: false,
            label: { show: false },
            lineStyle: { color: colour("muted"), width: 1, type: "solid" },
            data: isPicked ? [{ xAxis: time }] : [],
          },
        },
      };
    },
    [times, lines],
  );

  const findIndex = useCallback((time: number) => nearest(times, time), [times]);
  return (
    <div className="@container flex h-full flex-col">
      <Legend lines={lines} />
      <div className="min-h-0 grow">
        <Plot {...plot} count={days.length} draw={draw} mark={mark} findIndex={findIndex} />
      </div>
    </div>
  );
}

function drawLine(times: number[], line: Line, isFirst: boolean, isWide: boolean) {
  return {
    type: "line",
    symbol: "none",
    silent: true,
    lineStyle: {
      color: colour(isFirst ? "accent" : "muted"),
      width: isFirst ? 2 : 1.5,
      type: line.isDashed ? "dashed" : "solid",
      join: "round",
      cap: "round",
    },
    endLabel: {
      show: isWide && line.name !== "",
      formatter: line.name,
      distance: 10,
      ...lettering(isFirst ? "ink" : "muted"),
    },
    labelLayout: { moveOverlap: "shiftY" },
    data: times.map((time, index) => [time, line.values[index]]),
  };
}

function shades(times: number[], [line, compared]: Line[]) {
  const found = shadeGap(times, line?.values ?? [], compared?.values ?? []);
  // Below zero as well. Otherwise it only stacks what has the same sign.
  const stacked = { ...HIDDEN, stack: "gap", stackStrategy: "all" };
  const area = (name: "gain" | "loss", opacity: number) => ({
    ...stacked,
    areaStyle: { color: colour(name), opacity },
    data: found.map((shade) => [shade.time, shade[name]]),
  });
  return [
    { ...stacked, data: found.map(({ time, low }) => [time, low]) },
    area("gain", 0.16),
    area("loss", 0.2),
  ];
}

/** A narrow chart has no room for names at the end of its lines. */
function Legend({ lines }: { lines: Line[] }) {
  const named = lines.filter((line) => line.name);
  if (named.length < 2) return null;
  return (
    <ul className="flex gap-5 text-small text-muted @min-[640px]:hidden">
      {named.map((line) => (
        <li key={line.name} className="flex items-center gap-2">
          <span
            className={`w-4 border-t-2 ${line === lines[0] ? "border-accent" : "border-muted"} ${line.isDashed ? "border-dashed" : ""}`}
          />
          {line.name}
        </li>
      ))}
    </ul>
  );
}
