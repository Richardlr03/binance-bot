import type { Difference, OpenRecord, Portfolio } from "../../api/portfolio";
import { formatMoment } from "../../lib/dates";
import { formatQuantity } from "../../lib/money";
import { Pane } from "../../shell/Frame";
import { type Column, Line, Table } from "../../ui/Table";

/** Every figure in this app comes from the history, so this says how far it can be trusted. */
export function Check({
  data,
  place,
  isReading,
  mayBeReset,
}: {
  data: Portfolio;
  /** Where the balance is, as in "your balance on Binance". */
  place: string;
  isReading: boolean;
  mayBeReset: boolean;
}) {
  const { compared_at: comparedAt, coins_that_add_up: right, differences } = data;
  return (
    <Pane aria-labelledby="check">
      <h2 id="check" className="pb-2 font-semibold">
        Does your history add up?
      </h2>
      {comparedAt === null ? (
        <p className="text-muted">This is checked when your history has been read.</p>
      ) : (
        <p>{verdict(right, right + differences.length, place)}</p>
      )}
      {differences.length > 0 ? (
        <>
          <WhatNow isReading={isReading} mayBeReset={mayBeReset} />
          <Differences rows={differences} place={place} />
        </>
      ) : null}
      {data.open_records.length > 0 ? <OpenRecords rows={data.open_records} /> : null}
    </Pane>
  );
}

export function verdict(right: number, all: number, place: string): string {
  if (all === 1) {
    return right === 1
      ? `Yes. The one coin in your history adds up exactly to your balance ${place}.`
      : `No. The one coin in your history does not add up to your balance ${place}.`;
  }
  if (right === all) {
    const coins = all === 2 ? "Both coins" : `All ${all} coins`;
    return `Yes. ${coins} in your history add up exactly to your balance ${place}.`;
  }
  const add = right === 1 ? "adds" : "add";
  return `${right} of the ${all} coins in your history ${add} up exactly to your balance ${place}.`;
}

function WhatNow({ isReading, mayBeReset }: { isReading: boolean; mayBeReset: boolean }) {
  if (isReading) {
    return (
      <p className="pt-2 text-muted">
        Your history is being read right now, so this can still change.
      </p>
    );
  }
  return mayBeReset ? (
    <p className="max-w-prose pt-2">
      Did you reset your virtual funds on Binance? That leaves no record, so your history has to
      start again. You can do that under “Where your history begins”.
    </p>
  ) : null;
}

function Differences({ rows, place }: { rows: Difference[]; place: string }) {
  const columns: Column<Difference>[] = [
    { name: "Coin", show: ({ asset }) => asset },
    { name: `Balance ${place}`, show: (row) => formatQuantity(row.binance_amount) },
    { name: "In your history", show: (row) => formatQuantity(row.ledger_amount) },
    {
      name: "Difference",
      show: (row) => <span className="text-attention">{signed(row.difference)}</span>,
    },
    {
      name: "Why",
      isText: true,
      show: (row) => <span className="text-small text-muted">{row.explanation}</span>,
    },
  ];
  return (
    <div className="pt-3">
      <Table
        columns={columns}
        rows={rows}
        keyOf={({ asset }) => asset}
        narrow={(row) => (
          <>
            <Line
              left={<span className="font-medium">{row.asset}</span>}
              right={<span className="text-attention">{signed(row.difference)}</span>}
            />
            <p className="text-small text-muted">
              {formatQuantity(row.binance_amount)} {place}, {formatQuantity(row.ledger_amount)} in
              your history. {row.explanation}
            </p>
          </>
        )}
      />
    </div>
  );
}

/** All digits, because even the smallest difference matters here. */
export function signed(difference: string): string {
  const text = formatQuantity(difference);
  return /^[1-9]|^0\.0*[1-9]/.test(text) ? `+${text}` : text;
}

function OpenRecords({ rows }: { rows: OpenRecord[] }) {
  return (
    <>
      <h3 className="pt-5 pb-2 font-medium">Not in your history yet</h3>
      <ul>
        {rows.map((row) => (
          <li
            key={`${row.title} ${row.occurred_at} ${row.reason}`}
            className="border-t border-rule py-2"
          >
            <p className={row.needs_attention ? "text-attention" : ""}>{row.reason}</p>
            <p className="text-small text-muted">{formatMoment(row.occurred_at)}</p>
          </li>
        ))}
      </ul>
    </>
  );
}
