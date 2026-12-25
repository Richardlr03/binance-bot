import { lazy, useMemo, useState } from "react";
import type { DaySummary } from "../../api/dashboard";
import { formatDay, startOfDay } from "../../lib/dates";
import { formatAxis, formatMoney, subtract } from "../../lib/money";
import { firstDayOf, RANGES, type Range } from "../../lib/ranges";
import { Change } from "../../ui/Amount";
import { ChartOrTable } from "../../ui/ChartOrTable";
import { Choices } from "../../ui/Choices";
import { type Column, Table } from "../../ui/Table";

const TimeChart = lazy(() => import("../../charts/TimeChart"));

interface Props {
  days: DaySummary[];
  /** The name of a day, such as "2026-10-14". */
  picked: string | null;
  onPick: (day: string | null) => void;
}

/** The value over time, as a chart or as a table with the same figures. */
export function ValueHistory({ days, picked, onPick }: Props) {
  const [range, setRange] = useState<Range>("1Y");
  const visible = useMemo(() => within(days, range), [days, range]);
  const lines = useMemo(
    () => [
      { name: "Value", values: visible.map((day) => Number(day.portfolio_value)) },
      { name: "Net invested", values: visible.map((day) => Number(day.net_invested)) },
    ],
    [visible],
  );
  const names = useMemo(() => visible.map((day) => day.day), [visible]);
  if (days.length < 2) {
    return (
      <p className="max-w-prose pt-4 text-muted">
        The chart needs at least two days. A day ends at {startOfDay()}.
      </p>
    );
  }
  const describe = (index: number) => {
    const day = visible[index];
    return day
      ? `${formatDay(day.day)}: value ${formatMoney(day.portfolio_value)}, net invested ${formatMoney(day.net_invested)} USDT`
      : "";
  };
  const position = picked ? names.indexOf(picked) : -1;
  return (
    <div className="pt-4">
      <ChartOrTable
        controls={<Choices label="Period" options={RANGES} chosen={range} onChoose={setRange} />}
        tableLabel="Portfolio value by day"
        table={<Table columns={COLUMNS} rows={visible.toReversed()} keyOf={({ day }) => day} />}
        chart={
          <TimeChart
            label="Portfolio value by day"
            days={names}
            lines={lines}
            isShaded
            format={formatAxis}
            describe={describe}
            picked={position < 0 ? null : position}
            onPick={(index) => onPick(index === null ? null : (names[index] ?? null))}
          />
        }
      />
    </div>
  );
}

function within(days: DaySummary[], range: Range): DaySummary[] {
  const first = firstDayOf(range, days.at(-1)?.day ?? "");
  return first === null ? days : days.filter(({ day }) => day >= first);
}

const COLUMNS: Column<DaySummary>[] = [
  { name: "Day", show: ({ day }) => formatDay(day) },
  // A phone has no room for this one. Value minus profit gives the same figure.
  { name: "Net invested", from: "sm", show: (day) => formatMoney(day.net_invested) },
  {
    name: "Profit",
    show: (day) => <Change value={subtract(day.portfolio_value, day.net_invested)} />,
  },
  { name: "Value", show: (day) => formatMoney(day.portfolio_value) },
];
