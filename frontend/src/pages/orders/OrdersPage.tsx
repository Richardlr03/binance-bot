import { keepPreviousData, useQuery, useSuspenseQuery } from "@tanstack/react-query";
import { useNavigate, useSearch } from "@tanstack/react-router";
import { type Entry, entriesQuery } from "../../api/bot";
import { strategiesQuery } from "../../api/strategies";
import { formatMoment } from "../../lib/dates";
import { formatMoney, formatPrice, isZero } from "../../lib/money";
import { Page, Pane } from "../../shell/Frame";
import { Change } from "../../ui/Amount";
import { Button } from "../../ui/Button";
import { DayField } from "../../ui/DayField";
import { Pick } from "../../ui/Filters";
import { Failure } from "../../ui/Notice";
import { Pages } from "../../ui/Pages";
import { Unknown } from "../../ui/Sum";
import { type Column, Line, Table } from "../../ui/Table";
import { Result, RunLink, Told } from "../bot/Last";
import { filled, outcomeOfEntry, PURPOSES } from "../bot/words";
import { NothingYet } from "../NothingYet";
import { countOf } from "../transactions/TransactionsPage";
import {
  type EntrySearch,
  isFiltered,
  KINDS,
  OUTCOMES,
  readEntries,
  wantedEntries,
} from "./search";

export function OrdersPage() {
  const search = useSearch({ from: "/signed-in/orders" });
  const navigate = useNavigate({ from: "/orders" });
  const { data, error, isPlaceholderData } = useQuery({
    ...entriesQuery(wantedEntries(search)),
    placeholderData: keepPreviousData,
  });
  const change = (part: EntrySearch) =>
    void navigate({ search: (now) => ({ ...now, page: undefined, ...part }), replace: true });
  if (data === null) {
    return (
      <Page title="Order history">
        <Pane className="grow">
          <NothingYet data={null} />
        </Pane>
      </Page>
    );
  }
  const hasFilters = isFiltered(search);
  return (
    <Page title="Order history">
      <Pane aria-label="What to show" className="py-3!">
        <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
          <Filters search={search} onChange={change} />
        </div>
      </Pane>
      <div className="flex grow flex-col" aria-busy={isPlaceholderData}>
        <Pane aria-label="Orders of the bot" className="grow">
          <Failure error={error} />
          {data ? (
            <>
              <div className="flex flex-wrap items-baseline justify-between gap-x-6 pb-2">
                <p>
                  {data.total === 0 && !hasFilters
                    ? "The bot has not wanted to buy or sell anything yet."
                    : countOf(data.total, "order", hasFilters && !isPlaceholderData)}
                </p>
                {hasFilters ? (
                  <Button className="-my-1" onClick={() => change(readEntries({}))}>
                    Show everything
                  </Button>
                ) : null}
              </div>
              {data.total > 0 ? (
                <Table
                  columns={COLUMNS}
                  rows={data.rows}
                  keyOf={({ run_id: run, purpose, at }) => `${run} ${purpose} ${at}`}
                  wideFrom="xl"
                  narrow={(entry) => <OnPhone entry={entry} />}
                />
              ) : null}
              <Pages
                page={search.page ?? 1}
                size={data.page_size}
                total={data.total}
                onChoose={(page) => change({ page: page > 1 ? page : undefined })}
              />
            </>
          ) : null}
        </Pane>
      </div>
      <Pane>
        <p className="max-w-prose text-muted">
          Orders that you place on Binance yourself are in the transaction history. A signal that
          your limits did not allow is in this list too, although it never became an order.
        </p>
      </Pane>
    </Page>
  );
}

function Filters({
  search,
  onChange,
}: {
  search: EntrySearch;
  onChange: (part: EntrySearch) => void;
}) {
  const {
    data: { strategies },
  } = useSuspenseQuery(strategiesQuery);
  const pairs = new Set(strategies.flatMap((each) => each.pairs.map(({ symbol }) => symbol)));
  // Its strategy may have been deleted since, but the address still asks for it.
  if (search.symbol) pairs.add(search.symbol);
  const isGone =
    search.strategy !== undefined && strategies.every(({ id }) => id !== search.strategy);
  const pick = (part: Record<string, unknown>) => {
    const read = readEntries(part);
    const names = Object.keys(part) as (keyof EntrySearch)[];
    onChange(Object.fromEntries(names.map((name) => [name, read[name]])));
  };
  return (
    <>
      <Pick
        label="Strategy"
        value={`${search.strategy ?? ""}`}
        onPick={(id) => pick({ strategy: Number(id) })}
      >
        <option value="">All</option>
        {strategies.map(({ id, name }) => (
          <option key={id} value={id}>
            {name}
          </option>
        ))}
        {isGone ? <option value={search.strategy}>A deleted one</option> : null}
      </Pick>
      <Pick label="Pair" value={search.symbol ?? ""} onPick={(symbol) => pick({ symbol })}>
        <option value="">All</option>
        {[...pairs].toSorted().map((symbol) => (
          <option key={symbol}>{symbol}</option>
        ))}
      </Pick>
      <Pick label="Kind" value={search.kind ?? ""} onPick={(kind) => pick({ kind })}>
        <option value="">All</option>
        <Options of={KINDS} />
      </Pick>
      <Pick label="Outcome" value={search.outcome ?? ""} onPick={(outcome) => pick({ outcome })}>
        <option value="">Any</option>
        <Options of={OUTCOMES} />
      </Pick>
      <DayField label="From" day={search.from ?? ""} onChoose={(from) => onChange({ from })} />
      <DayField label="To" day={search.to ?? ""} onChoose={(to) => onChange({ to })} />
    </>
  );
}

function Options({ of }: { of: Record<string, string> }) {
  return Object.entries(of).map(([value, name]) => (
    <option key={value} value={value}>
      {name}
    </option>
  ));
}

const COLUMNS: Column<Entry>[] = [
  {
    name: "When",
    show: (entry) => (
      <span className="font-normal">
        <RunLink run={entry.run_id}>{formatMoment(entry.at)}</RunLink>
      </span>
    ),
  },
  { name: "Order", isText: true, show: (entry) => <What of={entry} /> },
  {
    name: "What came of it",
    isText: true,
    show: (entry) => <Told outcome={outcomeOfEntry(entry)} />,
  },
  { name: "Amount", show: ({ order }) => (order ? filled(order) : <Unknown meaning="None" />) },
  {
    name: "Average price",
    show: ({ order }) =>
      order?.average_price ? formatPrice(order.average_price) : <Unknown meaning="None" />,
  },
  { name: "Worth", show: (entry) => <Worth of={entry} /> },
  { name: "Result", show: ({ order }) => <Result value={order?.result ?? null} /> },
];

function What({ of: { purpose, symbol, strategy, reason } }: { of: Entry }) {
  return (
    <>
      {PURPOSES[purpose]} <span className="font-medium">{symbol}</span>
      <span className="block max-w-prose text-small text-muted">
        {strategy}
        {reason ? `: ${reason}` : ""}
      </span>
    </>
  );
}

function Worth({ of: { order, fees } }: { of: Entry }) {
  if (!order || isZero(order.value)) return <Unknown meaning="None" />;
  return (
    <>
      {formatMoney(order.value)}
      {fees ? (
        <span className="block text-small text-muted">{formatMoney(fees)} in fees</span>
      ) : null}
    </>
  );
}

function OnPhone({ entry }: { entry: Entry }) {
  const { order } = entry;
  const isTraded = order !== null && !isZero(order.value);
  return (
    <>
      <Line
        left={<What of={entry} />}
        right={
          isTraded ? (
            <>
              {formatMoney(order.value)}
              {order.result ? (
                <span className="block text-small">
                  <Change value={order.result} />
                </span>
              ) : null}
            </>
          ) : null
        }
      />
      <div className="py-1">
        <Told outcome={outcomeOfEntry(entry)} />
      </div>
      <Line
        isSmall
        left={<RunLink run={entry.run_id}>{formatMoment(entry.at)}</RunLink>}
        right={
          order
            ? `${filled(order)}${order.average_price ? ` at ${formatPrice(order.average_price)}` : ""}`
            : null
        }
      />
    </>
  );
}
