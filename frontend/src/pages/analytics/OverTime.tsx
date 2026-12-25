import { lazy, useMemo, useState } from "react";
import type { DayInPeriod } from "../../api/analytics";
import type { Line } from "../../charts/TimeChart";
import { formatDay } from "../../lib/dates";
import { formatAxis, formatAxisPercent, formatMoney } from "../../lib/money";
import { Pane } from "../../shell/Frame";
import { Change, ChangePercent } from "../../ui/Amount";
import { ChartOrTable, ONE_DAY } from "../../ui/ChartOrTable";
import { Choices } from "../../ui/Choices";
import { type Figure, Readout, say } from "../../ui/Readout";
import { type Column, Table } from "../../ui/Table";

const TimeChart = lazy(() => import("../../charts/TimeChart"));

interface View {
  value: string;
  name: string;
  lines: (days: DayInPeriod[]) => Line[];
  /** Whether the space between the first two lines is a gain or a loss. */
  isShaded: boolean;
  format: (value: number) => string;
  figures: (day: DayInPeriod) => Figure[];
  note: string;
}

const VIEWS = [
  {
    value: "value",
    name: "Value",
    lines: (days) => [
      { name: "Value", values: days.map((day) => Number(day.portfolio_value)) },
      { name: "Net invested", values: days.map((day) => Number(day.net_invested)) },
    ],
    isShaded: true,
    format: formatAxis,
    figures: (day) => [
      { name: "Value", value: day.portfolio_value, kind: "amount" },
      { name: "Net invested", value: day.net_invested, kind: "amount" },
    ],
    note: "The space between the lines is what you gained or lost since your history began.",
  },
  {
    value: "growth",
    name: "Growth",
    lines: (days) => [
      { name: "Growth", values: days.map((day) => Number(day.growth)) },
      zero(days),
    ],
    isShaded: true,
    format: formatAxisPercent,
    figures: (day) => [{ name: "Growth", value: day.growth, kind: "growth" }],
    note: "How well your money did in this period, however much of it there was. The return on the Dashboard is something else: your whole profit, compared with all the money you put in.",
  },
  {
    value: "profit",
    name: "Profit",
    lines: (days) => [
      { name: "Realised", values: days.map((day) => Number(day.realised)) },
      { name: "Unrealised", values: days.map((day) => Number(day.unrealised)), isDashed: true },
      zero(days),
    ],
    isShaded: false,
    format: formatAxis,
    figures: (day) => [
      { name: "Realised", value: day.realised, kind: "change" },
      { name: "Unrealised", value: day.unrealised, kind: "change" },
      { name: "All profit", value: day.profit, kind: "change" },
    ],
    note: "In USDT since the period began. All profit includes interest, airdrops and withdrawals too.",
  },
] as const satisfies View[];

function zero(days: DayInPeriod[]): Line {
  return { name: "", values: days.map(() => 0) };
}

/** Growth and profit are counted from the start of the period, and the value is what it was. */
export function OverTime({ days }: { days: DayInPeriod[] }) {
  const [chosen, setChosen] = useState<(typeof VIEWS)[number]["value"]>("value");
  const [picked, setPicked] = useState<number | null>(null);
  const view: View = VIEWS.find(({ value }) => value === chosen) ?? VIEWS[0];
  const names = useMemo(() => days.map(({ day }) => day), [days]);
  const lines = useMemo(() => view.lines(days), [view, days]);
  const shown = (picked === null ? undefined : days[picked]) ?? days.at(-1);
  if (!shown) return null;
  const describe = (index: number) => {
    const day = days[index] ?? shown;
    return say(formatDay(day.day), view.figures(day));
  };
  return (
    <Pane aria-label="Over time" className="flex flex-col">
      <ChartOrTable
        // On a wide screen it becomes as high as the figures next to it.
        height="h-72 xl:h-auto xl:min-h-76 xl:grow xl:basis-0"
        controls={
          <Choices label="What to show" options={VIEWS} chosen={chosen} onChoose={setChosen} />
        }
        readout={
          <div className="pt-3">
            <Readout title={formatDay(shown.day)} figures={view.figures(shown)} />
          </div>
        }
        chart={
          days.length < 2 ? (
            ONE_DAY
          ) : (
            <TimeChart
              label={`${view.name} over time`}
              days={names}
              lines={lines}
              isShaded={view.isShaded}
              format={view.format}
              describe={describe}
              picked={picked}
              onPick={setPicked}
            />
          )
        }
        chartNote={days.length < 2 ? undefined : view.note}
        tableLabel="Every day of this period"
        tableNote="Profit and growth count from the start of the period."
        table={<Table columns={COLUMNS} rows={days.toReversed()} keyOf={({ day }) => day} />}
      />
    </Pane>
  );
}

const COLUMNS: Column<DayInPeriod>[] = [
  { name: "Day", show: ({ day }) => formatDay(day) },
  { name: "Net invested", from: "sm", show: (day) => formatMoney(day.net_invested) },
  { name: "Value", show: (day) => formatMoney(day.portfolio_value) },
  { name: "Realised", from: "sm", show: ({ realised }) => <Change value={realised} /> },
  { name: "Unrealised", from: "sm", show: ({ unrealised }) => <Change value={unrealised} /> },
  { name: "All profit", show: ({ profit }) => <Change value={profit} /> },
  { name: "Growth", show: ({ growth }) => <ChangePercent ratio={growth} /> },
];
