import { lazy, useMemo, useState } from "react";
import type { Allocation } from "../../api/analytics";
import { DATES, ROW } from "../../charts/rows";
import { formatDay } from "../../lib/dates";
import { addAll, formatPercent, subtract } from "../../lib/money";
import { Pane } from "../../shell/Frame";
import { ChartOrTable } from "../../ui/ChartOrTable";
import { type Column, Table } from "../../ui/Table";

const SharesChart = lazy(() => import("../../charts/SharesChart"));

/** Less than this is a rest from rounding, and not another coin. */
const LEAST = 0.0005;

/** What part of your portfolio each coin was. */
export function MadeOf({ allocation }: { allocation: Allocation }) {
  const [picked, setPicked] = useState<number | null>(null);
  const { names, days, rows, highest } = useMemo(() => arrange(allocation), [allocation]);
  const shown = (picked === null ? undefined : allocation.days[picked]) ?? allocation.days.at(-1);
  if (!shown || names.length === 0) {
    return (
      <Pane aria-labelledby="made-of">
        <Heading />
        <p className="pt-2 text-muted">You had no coins in this period.</p>
      </Pane>
    );
  }
  const describe = (index: number) => {
    const day = allocation.days[index] ?? shown;
    const shares = sharesOf(day, names.length);
    return `${formatDay(day.day)}: ${names.map((name, row) => `${name} ${percent(shares[row])}`).join(", ")}`;
  };
  const shares = sharesOf(shown, names.length);
  const isOneDay = days.length < 2;
  const columns: Column<Allocation["days"][number]>[] = [
    { name: "Day", show: ({ day }) => formatDay(day) },
    ...names.map((name, row) => ({
      name,
      show: (day: Allocation["days"][number]) => percent(sharesOf(day, names.length)[row]),
    })),
  ];
  return (
    <Pane aria-labelledby="made-of">
      <ChartOrTable
        height="h-auto max-h-120 overflow-auto"
        controls={<Heading />}
        readout={<p className="text-muted">{formatDay(shown.day)}</p>}
        chart={
          <div className="flex gap-4" style={{ height: names.length * ROW + DATES }}>
            <dl>
              {names.map((name, row) => (
                <div
                  key={name}
                  className="flex flex-col justify-end pb-1.5"
                  style={{ height: ROW }}
                >
                  <dt className="text-small text-muted">{name}</dt>
                  <dd>{percent(shares[row])}</dd>
                </div>
              ))}
            </dl>
            {isOneDay ? null : (
              <div className="min-w-0 grow">
                <SharesChart
                  label="What your portfolio was made of, by day"
                  days={days}
                  rows={rows}
                  highest={highest}
                  describe={describe}
                  picked={picked}
                  onPick={setPicked}
                />
              </div>
            )}
          </div>
        }
        chartNote={
          isOneDay
            ? undefined
            : `Every row goes from 0 to ${percent(`${highest}`, 0)} of your portfolio, so you can compare their heights.`
        }
        tableLabel="The shares of every day"
        table={
          <Table columns={columns} rows={allocation.days.toReversed()} keyOf={({ day }) => day} />
        }
      />
    </Pane>
  );
}

function Heading() {
  return (
    <h2 id="made-of" className="font-semibold">
      What your portfolio was made of
    </h2>
  );
}

function percent(share = "0", decimals = 1): string {
  return formatPercent(share, { decimals });
}

/** One for each coin with a row of its own, and one for all the others if there are any. */
function sharesOf({ shares }: Allocation["days"][number], count: number): string[] {
  return count > shares.length ? [...shares, restOf(shares)] : shares;
}

/** A day without any value has no parts, so it has no rest either. */
function restOf(shares: string[]): string {
  const known = addAll(shares);
  return Number(known) === 0 ? "0" : subtract("1", known);
}

function arrange({ coins, days }: Allocation) {
  const hasOthers = days.some(({ shares }) => Number(restOf(shares)) >= LEAST);
  const names = hasOthers ? [...coins, "Others"] : coins;
  const all = days.map((day) => sharesOf(day, names.length).map(Number));
  const largest = all.flat().reduce((most, share) => Math.max(most, share), 0);
  return {
    names,
    days: days.map(({ day }) => day),
    rows: names.map((_, row) => all.map((shares) => shares[row] ?? 0)),
    // Up to the next 10%, which is easy to read.
    highest: Math.min(1, Math.ceil(largest * 10) / 10 || 1),
  };
}
