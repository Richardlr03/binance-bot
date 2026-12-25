import { LineChart } from "echarts/charts";
import { GridComponent, MarkLineComponent } from "echarts/components";
import { use } from "echarts/core";
import { SVGRenderer } from "echarts/renderers";
import { useCallback, useMemo } from "react";
import { toTimestamp } from "../lib/dates";
import { axisDates } from "./axisDates";
import { colour, lettering, Plot } from "./Plot";
import { ROW } from "./rows";
import { nearest } from "./shading";
import type { SliderProps } from "./slider";

use([LineChart, GridComponent, MarkLineComponent, SVGRenderer]);

const RIGHT = 22;

interface Props extends Omit<SliderProps, "count"> {
  days: string[];
  /** One for each row, with the share of every day. 0.4 is 40%. */
  rows: number[][];
  /** What the top of every row stands for, so that their heights can be compared. */
  highest: number;
}

/** The same small chart below each other, one for each part of the portfolio. */
export default function SharesChart({ days, rows, highest, ...plot }: Props) {
  const times = useMemo(() => days.map(toTimestamp), [days]);

  const draw = useCallback(
    (width: number) => {
      const dates = axisDates(times.at(0) ?? 0, times.at(-1) ?? 0, width - RIGHT);
      const each = <Part,>(make: (index: number) => Part) => rows.map((_, index) => make(index));
      return {
        useUTC: true,
        grid: each((index) => ({
          left: 0,
          right: RIGHT,
          top: index * ROW + 8,
          height: ROW - 8,
          // Only the last row has dates. Making room for them must not move it out of line.
          outerBoundsMode: "none",
        })),
        xAxis: each((index) => ({
          type: "time",
          gridIndex: index,
          boundaryGap: false,
          axisLine: { onZero: false, lineStyle: { color: colour("rule"), width: 1 } },
          axisTick: { show: false },
          axisLabel: {
            ...lettering(),
            show: index === rows.length - 1,
            hideOverlap: true,
            alignMinLabel: dates.at(0)?.time === times.at(0) ? "left" : null,
            customValues: dates.map(({ time }) => time),
            formatter: (time: number) => dates.find((date) => date.time === time)?.text ?? "",
          },
        })),
        yAxis: each((index) => ({
          type: "value",
          gridIndex: index,
          min: 0,
          max: highest,
          show: false,
        })),
        series: rows.map((shares, index) => ({
          type: "line",
          xAxisIndex: index,
          yAxisIndex: index,
          symbol: "none",
          silent: true,
          lineStyle: { color: colour("accent"), width: 1.5, join: "round" },
          areaStyle: { color: colour("accent"), opacity: 0.18 },
          data: times.map((time, day) => [time, shares[day]]),
        })),
      };
    },
    [times, rows, highest],
  );

  const mark = useCallback(
    (index: number, isPicked: boolean) => {
      const time = times[index] ?? 0;
      return {
        series: rows.map((shares, row) => ({
          id: `mark ${row}`,
          type: "line",
          xAxisIndex: row,
          yAxisIndex: row,
          silent: true,
          z: 5,
          symbol: "circle",
          symbolSize: isPicked ? 7 : 0,
          itemStyle: { color: colour("accent"), borderColor: colour("pane"), borderWidth: 1.5 },
          data: [[time, shares[index] ?? 0]],
          markLine: {
            silent: true,
            symbol: "none",
            animation: false,
            label: { show: false },
            lineStyle: { color: colour("muted"), width: 1, type: "solid" },
            data: isPicked ? [{ xAxis: time }] : [],
          },
        })),
      };
    },
    [times, rows],
  );

  const findIndex = useCallback((time: number) => nearest(times, time), [times]);
  return <Plot {...plot} count={days.length} draw={draw} mark={mark} findIndex={findIndex} />;
}
