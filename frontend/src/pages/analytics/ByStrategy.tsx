import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { lazy, useMemo, useState } from "react";
import {
  type Span,
  type StrategyDay,
  type StrategyResult,
  strategyResultsQuery,
} from "../../api/analytics";
import { formatDay } from "../../lib/dates";
import { formatAxis, formatMoney } from "../../lib/money";
import { Pane } from "../../shell/Frame";
import { Change } from "../../ui/Amount";
import { ChartOrTable } from "../../ui/ChartOrTable";
import { Pick } from "../../ui/Filters";
import { Failure } from "../../ui/Notice";
import { type Figure, Readout, say } from "../../ui/Readout";
import { type Column, Line, Table } from "../../ui/Table";
import { To } from "../NothingYet";
import { barNames } from "./periods";
import { everyDay } from "./strategyDays";
import { WinRate } from "./WinRate";

const BarChart = lazy(() => import("../../charts/BarChart"));

/** What each strategy brought in the period, and one of them day by day. */
export function ByStrategy({ span, version }: { span: Span; version: string }) {
  const { data: results, error } = useQuery({
    ...strategyResultsQuery(span, version),
    placeholderData: keepPreviousData,
  });
  return (
    <div className="grid grow gap-px xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
      <Pane aria-labelledby="by-strategy">
        <h2 id="by-strategy" className="pb-2 font-semibold">
          Profit by strategy
        </h2>
        <Failure error={error} />
        {results?.length === 0 ? (
          <p className="max-w-prose text-muted">
            No strategy held or traded anything in this period. What each one does now is on the{" "}
            <To page="/bot">Trading bot page</To>.
          </p>
        ) : null}
        {results && results.length > 0 ? <Results results={results} /> : null}
      </Pane>
      {results && results.length > 0 ? (
        <OneStrategy results={results} />
      ) : (
        <Pane aria-hidden="true" className="hidden xl:block" />
      )}
    </div>
  );
}

const COLUMNS: Column<StrategyResult>[] = [
  { name: "Strategy", show: (row) => <Name of={row} /> },
  { name: "Realised", show: ({ realised }) => <Change value={realised} /> },
  { name: "Unrealised", show: ({ unrealised }) => <Change value={unrealised} /> },
  { name: "Profit", show: ({ result }) => <Change value={result} /> },
  { name: "Fees", from: "xl", show: ({ fees }) => formatMoney(fees) },
  { name: "Buys", show: ({ opened }) => opened.toLocaleString("en-US") },
  { name: "Win rate", show: ({ trades }) => <WinRate of={trades} /> },
];

function Results({ results }: { results: StrategyResult[] }) {
  return (
    <>
      <Table
        columns={COLUMNS}
        rows={results}
        keyOf={({ strategy_id: id }) => id}
        narrow={(row) => (
          <>
            <Line left={<Name of={row} />} right={<Change value={row.result} />} />
            <p className="text-small text-muted">
              Realised {formatMoney(row.realised, { signed: true })}, unrealised{" "}
              {formatMoney(row.unrealised, { signed: true })}, fees {formatMoney(row.fees)}
            </p>
          </>
        )}
      />
      <p className="max-w-prose pt-3 text-small text-muted">
        This is the result of the buys of each strategy, after fees. Coins that you bought yourself
        are not in it, also when a strategy sold them. The win rate counts buys that were closed.
      </p>
    </>
  );
}

function Name({ of: { strategy_id: id, name, deleted } }: { of: StrategyResult }) {
  if (deleted) {
    return (
      <span className="font-medium whitespace-normal">
        {name} <span className="font-normal text-muted">(deleted)</span>
      </span>
    );
  }
  return (
    <Link
      to="/strategies/$strategy"
      params={{ strategy: `${id}` }}
      className="font-medium whitespace-normal underline decoration-rule underline-offset-4 hover:decoration-ink"
    >
      {name}
    </Link>
  );
}

function OneStrategy({ results }: { results: StrategyResult[] }) {
  const [chosen, setChosen] = useState<number | null>(null);
  const [picked, setPicked] = useState<number | null>(null);
  // Until you choose, it is the one that brought the most.
  const strategy = results.find(({ strategy_id: id }) => id === chosen) ?? results[0];
  const days = useMemo(() => everyDay(strategy?.days ?? []), [strategy]);
  const values = useMemo(() => days.map(({ result }) => Number(result)), [days]);
  const names = useMemo(() => {
    const dates = days.map(({ day }) => day);
    return (barWidth: number) => barNames("day", dates, barWidth);
  }, [days]);
  const shown = (picked === null ? undefined : days[picked]) ?? days.at(-1);
  return (
    <Pane aria-labelledby="one-strategy">
      <h2 id="one-strategy" className="pb-2 font-semibold">
        One strategy day by day
      </h2>
      {strategy && shown ? (
        <ChartOrTable
          height="h-60"
          controls={
            <Pick
              label="Strategy"
              value={`${strategy.strategy_id}`}
              onPick={(id) => {
                setPicked(null);
                setChosen(Number(id));
              }}
            >
              {results.map(({ strategy_id: id, name }) => (
                <option key={id} value={id}>
                  {name}
                </option>
              ))}
            </Pick>
          }
          readout={
            <div className="pt-3">
              <Readout title={formatDay(shown.day)} figures={figures(shown)} />
            </div>
          }
          chart={
            <BarChart
              label={`Profit of ${strategy.name} by day`}
              values={values}
              names={names}
              format={formatAxis}
              describe={(index) => {
                const day = days[index] ?? shown;
                return say(formatDay(day.day), figures(day));
              }}
              picked={picked}
              onPick={setPicked}
            />
          }
          tableLabel={`Every day of ${strategy.name}`}
          table={<Table columns={DAYS} rows={days.toReversed()} keyOf={({ day }) => day} />}
        />
      ) : (
        <p className="text-muted">It has no days in this period.</p>
      )}
    </Pane>
  );
}

function figures({ result, realised, unrealised, fees }: StrategyDay): Figure[] {
  return [
    { name: "Profit", value: result, kind: "change" },
    { name: "Realised", value: realised, kind: "change" },
    { name: "Unrealised", value: unrealised, kind: "change" },
    { name: "Fees", value: fees, kind: "amount" },
  ];
}

const DAYS: Column<StrategyDay>[] = [
  { name: "Day", show: ({ day }) => formatDay(day) },
  { name: "Realised", from: "sm", show: ({ realised }) => <Change value={realised} /> },
  { name: "Unrealised", from: "sm", show: ({ unrealised }) => <Change value={unrealised} /> },
  { name: "Profit", show: ({ result }) => <Change value={result} /> },
  { name: "Fees", from: "sm", show: ({ fees }) => formatMoney(fees) },
  { name: "Bought", show: ({ opened }) => opened },
  { name: "Closed", show: ({ closed }) => closed },
];
