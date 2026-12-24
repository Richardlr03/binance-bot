import { BarChart as Bars } from "echarts/charts";
import { GridComponent } from "echarts/components";
import { use } from "echarts/core";
import { SVGRenderer } from "echarts/renderers";
import { useCallback } from "react";
import { colour, lettering, Plot, valueAxis } from "./Plot";
import type { SliderProps } from "./slider";

use([Bars, GridComponent, SVGRenderer]);

interface Props extends Omit<SliderProps, "count"> {
  values: number[];
  /** What to write below each bar, when it has this many pixels. */
  names: (barWidth: number) => string[];
  format: (value: number) => string;
}

const WIDEST = 48;
const ROUNDING = 3;
const RIGHT = 8;

/** One bar for each period: gains go up, losses go down. */
export default function BarChart({ values, names, format, ...plot }: Props) {
  const draw = useCallback(
    (width: number) => {
      const { axis, room } = valueAxis([0, ...values], format);
      return {
        grid: { left: room, right: RIGHT, top: 12, bottom: 28 },
        xAxis: {
          type: "category",
          position: "bottom",
          data: names((width - room - RIGHT) / values.length),
          axisLine: { onZero: true, lineStyle: { color: colour("muted"), width: 1 } },
          axisTick: { show: false },
          // Below the chart, and not at the zero line, where the losses are.
          axisLabel: { ...lettering(), interval: 0, onZero: false },
        },
        yAxis: { ...axis, scale: false },
      };
    },
    [values, names, format],
  );

  const mark = useCallback(
    (index: number, isPicked: boolean) => ({
      series: {
        id: "bars",
        type: "bar",
        silent: true,
        barMaxWidth: WIDEST,
        barCategoryGap: "20%",
        data: values.map((value, position) => ({
          value,
          itemStyle: {
            color: colour(value < 0 ? "loss" : "gain"),
            opacity: isPicked && position !== index ? 0.35 : 1,
            borderRadius: value < 0 ? [0, 0, ROUNDING, ROUNDING] : [ROUNDING, ROUNDING, 0, 0],
          },
        })),
      },
    }),
    [values],
  );

  return <Plot {...plot} count={values.length} draw={draw} mark={mark} findIndex={Math.round} />;
}
