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
import {
  type Answer,
  answersOf,
  filled,
  nameOfOrder,
  nameOfSignal,
  type Outcome,
  outcomeOfSignal,
} from "./words";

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

const WHEN: Column<Answer> = {
  name: "When",
  show: ({ run }) => (
    <span className="font-normal">
      <RunLink run={run.id}>{formatMoment(run.scheduled_at)}</RunLink>
    </span>
  ),
};
const SIGNAL: Column<Answer> = {
  name: "Signal",
  isText: true,
  show: (answer) => <Signal of={answer} />,
};
const OUTCOME: Column<Answer> = {
  name: "What came of it",
  isText: true,
  show: ({ run, signal }) => <Told outcome={outcomeOfSignal(signal, run.error)} />,
};
const STRATEGY: Column<Answer> = {
  name: "Strategy",
  isText: true,
  show: ({ run }) => run.strategy,
};

/** Every signal of these runs. */
export function Signals({ runs, ofOneStrategy = false }: { runs: Run[]; ofOneStrategy?: boolean }) {
  return (
    <Table
      columns={[WHEN, SIGNAL, ...(ofOneStrategy ? [] : [STRATEGY]), OUTCOME]}
      rows={answersOf(runs)}
      keyOf={({ key }) => key}
      narrow={(answer) => <SignalOnPhone answer={answer} />}
    />
  );
}

export function LastSignals({ runs }: { runs: Run[] }) {
  return (
    <Pane aria-labelledby="signals">
      <h2 id="signals" className="pb-2 font-semibold">
        Last signals
      </h2>
      {runs.length === 0 ? (
        <p className="text-muted">
          No strategy has wanted to open or close anything yet. Runs with nothing to do are on the
          page of each strategy.
        </p>
      ) : (
        <Signals runs={runs} />
      )}
    </Pane>
  );
}

function SignalOnPhone({ answer }: { answer: Answer }) {
  const { run, signal } = answer;
  return (
    <>
      <Signal of={answer} />
      <div className="py-1">
        <Told outcome={outcomeOfSignal(signal, run.error)} />
      </div>
      <Line
        isSmall
        left={run.strategy}
        right={<RunLink run={run.id}>{formatMoment(run.scheduled_at)}</RunLink>}
      />
    </>
  );
}

function Signal({ of: { run, signal } }: { of: Answer }) {
  return (
    <>
      {signal ? `${nameOfSignal(signal)} ` : ""}
      <span className="font-medium">{run.symbol}</span>
      {signal ? (
        <span className="block max-w-prose text-small text-muted">{signal.reason}</span>
      ) : null}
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
        <p className="text-muted">The bot has not opened or closed anything yet.</p>
      ) : (
        <>
          <Table
            columns={ORDER_COLUMNS}
            rows={entries}
            keyOf={({ id }) => id}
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

function What({ of: entry }: { of: Entry }) {
  return (
    <>
      {nameOfOrder(entry)} <span className="font-medium">{entry.symbol}</span>
      <span className="block text-small text-muted">{entry.strategy}</span>
    </>
  );
}

export function Result({ value }: { value: string | null }) {
  return value === null ? <Unknown meaning="None" /> : <Change value={value} />;
}
