import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { lazy, useMemo, useState } from "react";
import { type PeriodResult, periodsQuery, type Span, type Unit } from "../../api/analytics";
import { formatDays } from "../../lib/dates";
import { formatAxis, formatMoney } from "../../lib/money";
import { Pane } from "../../shell/Frame";
import { Change, ChangePercent } from "../../ui/Amount";
import { ChartOrTable } from "../../ui/ChartOrTable";
import { Choices } from "../../ui/Choices";
import { Failure } from "../../ui/Notice";
import { type Figure, Readout, say } from "../../ui/Readout";
import { type Column, Table } from "../../ui/Table";
import { barNames, unitFor } from "./periods";

const BarChart = lazy(() => import("../../charts/BarChart"));

const UNITS: { value: Unit; name: string }[] = [
  { value: "day", name: "Day" },
  { value: "week", name: "Week" },
  { value: "month", name: "Month" },
  { value: "year", name: "Year" },
];

/** What each day, week, month or year brought. */
export function ByTime({ span, days, version }: { span: Span; days: number; version: string }) {
  // Until you choose, it depends on how long the period is.
  const [chosen, setChosen] = useState<Unit | null>(null);
  const [picked, setPicked] = useState<number | null>(null);
  const unit = chosen ?? unitFor(days);
  const { data, error } = useQuery({
    ...periodsQuery(span, unit, version),
    placeholderData: keepPreviousData,
  });
  const values = useMemo(() => data?.results.map(({ profit }) => Number(profit)) ?? [], [data]);
  const names = useMemo(() => {
    const firstDays = data?.results.map(({ first }) => first) ?? [];
    return (barWidth: number) => barNames(data?.unit ?? "day", firstDays, barWidth);
  }, [data]);
  const shown = (picked === null ? undefined : data?.results[picked]) ?? data?.results.at(-1);
  return (
    <Pane aria-labelledby="by-time">
      <h2 id="by-time" className="pb-2 font-semibold">
        Profit by {data?.unit ?? unit}
      </h2>
      <Failure error={error} />
      {data && shown ? (
        <ChartOrTable
          height="h-60"
          controls={<Choices label="By" options={UNITS} chosen={unit} onChoose={setChosen} />}
          readout={
            <div className="pt-3">
              <Readout title={formatDays(shown.first, shown.last)} figures={figures(shown)} />
            </div>
          }
          chart={
            <BarChart
              label={`Profit by ${data.unit}`}
              values={values}
              names={names}
              format={formatAxis}
              describe={(index) => {
                const row = data.results[index] ?? shown;
                return say(formatDays(row.first, row.last), figures(row));
              }}
              picked={picked}
              onPick={setPicked}
            />
          }
          tableLabel={`Every ${data.unit}`}
          table={
            <Table
              columns={COLUMNS}
              rows={data.results.toReversed()}
              keyOf={({ first }) => first}
            />
          }
        />
      ) : null}
    </Pane>
  );
}

function figures({ profit, growth }: PeriodResult): Figure[] {
  return [
    { name: "Profit", value: profit, kind: "change" },
    { name: "Growth", value: growth, kind: "growth" },
  ];
}

const COLUMNS: Column<PeriodResult>[] = [
  { name: "When", show: ({ first, last }) => formatDays(first, last) },
  { name: "Realised", from: "sm", show: ({ realised }) => <Change value={realised} /> },
  { name: "Unrealised", from: "sm", show: ({ unrealised }) => <Change value={unrealised} /> },
  { name: "Profit", show: ({ profit }) => <Change value={profit} /> },
  { name: "Growth", show: ({ growth }) => <ChangePercent ratio={growth} /> },
  { name: "Trades", from: "xl", show: ({ trades }) => trades.toLocaleString("en-US") },
  { name: "Fees", from: "xl", show: ({ fees_paid: fees }) => formatMoney(fees) },
];
