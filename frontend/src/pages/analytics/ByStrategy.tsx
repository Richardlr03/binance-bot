import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { lazy, useMemo, useState } from "react";
import {
  type Span,
  type StrategyDay,
  type StrategyResult,
  strategyResultsQuery,
} from "../../api/analytics";
import type { PositionSide } from "../../api/bot";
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
import { everyDay, type ResultRow, rowsOf } from "./strategyDays";
import { WinRate } from "./WinRate";

const BarChart = lazy(() => import("../../charts/BarChart"));

const SIDES: Record<PositionSide, string> = { long: "Longs", short: "Shorts" };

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
            No strategy had anything open in this period. What each one does now is on the{" "}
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

const COLUMNS: Column<ResultRow>[] = [
  { name: "Strategy", show: (row) => <Name of={row} /> },
  { name: "Realised", show: ({ results }) => <Change value={results.realised} /> },
  { name: "Unrealised", show: ({ results }) => <Change value={results.unrealised} /> },
  { name: "Profit", show: ({ results }) => <Change value={results.result} /> },
  { name: "Fees", from: "xl", show: ({ results }) => formatMoney(results.fees) },
  { name: "Opened", show: ({ results }) => results.opened.toLocaleString("en-US") },
  { name: "Win rate", show: ({ results }) => <WinRate of={results.trades} /> },
];

function Results({ results }: { results: StrategyResult[] }) {
  return (
    <>
      <Table
        columns={COLUMNS}
        rows={rowsOf(results)}
        keyOf={({ key }) => key}
        narrow={(row) => (
          <>
            <Line left={<Name of={row} />} right={<Change value={row.results.result} />} />
            <p className={`text-small text-muted ${row.side ? "pl-4" : ""}`}>
              Realised {formatMoney(row.results.realised, { signed: true })}, unrealised{" "}
              {formatMoney(row.results.unrealised, { signed: true })}, fees{" "}
              {formatMoney(row.results.fees)}
            </p>
          </>
        )}
      />
      <p className="max-w-prose pt-3 text-small text-muted">
        Every long and every short counts on its own, after fees. A short never closes a long. What
        your own coins won or lost is not in here. The win rate counts positions that were closed.
      </p>
    </>
  );
}

function Name({ of: { strategy, side } }: { of: ResultRow }) {
  if (side) return <span className="pl-4 font-normal text-muted">{SIDES[side]}</span>;
  const { strategy_id: id, name, deleted, sides } = strategy;
  // Without the two rows below it, it says here which one it had.
  const only = sides.length === 1 ? sides[0]?.side : undefined;
  return (
    <>
      <StrategyName id={id} name={name} isDeleted={deleted} />
      {only ? (
        <span className="block text-small font-normal text-muted">
          Only {SIDES[only].toLowerCase()}
        </span>
      ) : null}
    </>
  );
}

function StrategyName({ id, name, isDeleted }: { id: number; name: string; isDeleted: boolean }) {
  if (isDeleted) {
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
  const [side, setSide] = useState<PositionSide | null>(null);
  const [picked, setPicked] = useState<number | null>(null);
  // Until you choose, it is the one that brought the most.
  const strategy = results.find(({ strategy_id: id }) => id === chosen) ?? results[0];
  const rows = useMemo(() => rowsOf(strategy ? [strategy] : []), [strategy]);
  const row = rows.find((each) => each.side === side) ?? rows[0];
  const days = useMemo(() => everyDay(row?.results.days ?? []), [row]);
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
            <>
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
              {rows.length > 1 ? (
                <Pick
                  label="Positions"
                  value={row?.side ?? ""}
                  onPick={(wanted) => {
                    setPicked(null);
                    setSide(wanted === "long" || wanted === "short" ? wanted : null);
                  }}
                >
                  <option value="">All</option>
                  <option value="long">{SIDES.long}</option>
                  <option value="short">{SIDES.short}</option>
                </Pick>
              ) : null}
            </>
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
  { name: "Opened", show: ({ opened }) => opened },
  { name: "Closed", show: ({ closed }) => closed },
];
