import { Link } from "@tanstack/react-router";
import type { ReactNode } from "react";
import type { Entry, Run } from "../../api/bot";
import { formatMoment } from "../../lib/dates";
import { formatMoney, formatPrice } from "../../lib/money";
import { Pane } from "../../shell/Frame";
import { Change } from "../../ui/Amount";
import { Unknown } from "../../ui/Sum";
import { type Column, Line, Table } from "../../ui/Table";
import { To } from "../NothingYet";
import { filled, type Outcome, outcomeOfRun, PURPOSES, SIGNALS } from "./words";

/** Leads to everything about one run: the signal, every check and what became of it. */
export function RunLink({ run, children }: { run: number; children: ReactNode }) {
  return (
    <Link
      to="/orders/$run"
      params={{ run: `${run}` }}
      className="underline decoration-rule underline-offset-4 hover:decoration-ink"
    >
      {children}
    </Link>
  );
}

/** What came of it, and why. */
export function Told({ outcome: { text, more, needsYou } }: { outcome: Outcome }) {
  return (
    <>
      <span className={needsYou ? "text-attention" : ""}>{text}</span>
      {more ? <span className="block max-w-prose text-small text-muted">{more}</span> : null}
    </>
  );
}

const SIGNAL_COLUMNS: Column<Run>[] = [
  {
    name: "When",
    show: (run) => (
      <span className="font-normal">
        <RunLink run={run.id}>{formatMoment(run.scheduled_at)}</RunLink>
      </span>
    ),
  },
  { name: "Signal", isText: true, show: (run) => <Signal of={run} /> },
  { name: "Strategy", isText: true, show: ({ strategy }) => strategy },
  { name: "What came of it", isText: true, show: (run) => <Told outcome={outcomeOfRun(run)} /> },
];

export function LastSignals({ runs }: { runs: Run[] }) {
  return (
    <Pane aria-labelledby="signals">
      <h2 id="signals" className="pb-2 font-semibold">
        Last signals
      </h2>
      {runs.length === 0 ? (
        <p className="text-muted">
          No strategy has wanted to buy or sell yet. Runs with nothing to do are on the page of each
          strategy.
        </p>
      ) : (
        <Table
          columns={SIGNAL_COLUMNS}
          rows={runs}
          keyOf={({ id }) => id}
          narrow={(run) => <RunOnPhone run={run} />}
        />
      )}
    </Pane>
  );
}

export function RunOnPhone({ run }: { run: Run }) {
  return (
    <>
      <Signal of={run} />
      <div className="py-1">
        <Told outcome={outcomeOfRun(run)} />
      </div>
      <Line
        isSmall
        left={run.strategy}
        right={<RunLink run={run.id}>{formatMoment(run.scheduled_at)}</RunLink>}
      />
    </>
  );
}

export function Signal({ of: { signal, symbol, reason } }: { of: Run }) {
  return (
    <>
      {signal ? `${SIGNALS[signal]} ` : ""}
      <span className="font-medium">{symbol}</span>
      {reason ? <span className="block max-w-prose text-small text-muted">{reason}</span> : null}
    </>
  );
}

const ORDER_COLUMNS: Column<Entry>[] = [
  {
    name: "When",
    show: (entry) => (
      <span className="font-normal">
        <RunLink run={entry.run_id}>{formatMoment(entry.order?.finished_at ?? entry.at)}</RunLink>
      </span>
    ),
  },
  { name: "Order", isText: true, show: (entry) => <What of={entry} /> },
  { name: "Amount", show: ({ order }) => (order ? filled(order) : <Unknown />) },
  {
    name: "Average price",
    show: ({ order }) => (order?.average_price ? formatPrice(order.average_price) : <Unknown />),
  },
  { name: "Worth", show: ({ order }) => (order ? formatMoney(order.value) : <Unknown />) },
  { name: "Result", show: ({ order }) => <Result value={order?.result ?? null} /> },
];

export function LastOrders({ entries }: { entries: Entry[] }) {
  return (
    <Pane aria-labelledby="last-orders" className="grow">
      <h2 id="last-orders" className="pb-2 font-semibold">
        Last trades
      </h2>
      {entries.length === 0 ? (
        <p className="text-muted">The bot has not bought or sold anything yet.</p>
      ) : (
        <>
          <Table
            columns={ORDER_COLUMNS}
            rows={entries}
            keyOf={({ run_id: run, purpose, at }) => `${run} ${purpose} ${at}`}
            narrow={(entry) => (
              <>
                <Line
                  left={<What of={entry} />}
                  right={entry.order ? formatMoney(entry.order.value) : null}
                />
                <Line
                  isSmall
                  left={
                    <RunLink run={entry.run_id}>
                      {formatMoment(entry.order?.finished_at ?? entry.at)}
                    </RunLink>
                  }
                  right={entry.order?.result ? <Change value={entry.order.result} /> : null}
                />
              </>
            )}
          />
          <p className="pt-3 text-muted">
            Every order, and every signal that was not allowed, is in the{" "}
            <To page="/orders">order history</To>.
          </p>
        </>
      )}
    </Pane>
  );
}

function What({ of: { purpose, symbol, strategy } }: { of: Entry }) {
  return (
    <>
      {PURPOSES[purpose]} <span className="font-medium">{symbol}</span>
      <span className="block text-small text-muted">{strategy}</span>
    </>
  );
}

export function Result({ value }: { value: string | null }) {
  return value === null ? <Unknown meaning="None" /> : <Change value={value} />;
}
