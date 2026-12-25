import { keepPreviousData, useQuery, useSuspenseQuery } from "@tanstack/react-query";
import { useNavigate, useSearch } from "@tanstack/react-router";
import { type ClosedPosition, closedPositionsQuery } from "../../api/bot";
import { strategiesQuery } from "../../api/strategies";
import { formatDuration, formatMoment } from "../../lib/dates";
import { divide, formatMoney, formatPrice, formatQuantity, isZero } from "../../lib/money";
import { Pane } from "../../shell/Frame";
import { Change, ChangePercent } from "../../ui/Amount";
import { Choices } from "../../ui/Choices";
import { Pick } from "../../ui/Filters";
import { Failure } from "../../ui/Notice";
import { Pages } from "../../ui/Pages";
import { Unknown } from "../../ui/Sum";
import { type Column, Line, Table } from "../../ui/Table";
import { RunLink } from "../bot/Last";
import { CLOSES } from "../bot/words";
import { countOf } from "../transactions/TransactionsPage";
import { Side } from "./Side";
import type { ClosedSearch } from "./search";

const SIDES = [
  { value: "all", name: "All" },
  { value: "long", name: "Longs" },
  { value: "short", name: "Shorts" },
] as const;

const COLUMNS: Column<ClosedPosition>[] = [
  {
    name: "Closed",
    show: (position) => (
      <span className="font-normal">
        <RunLink run={position.run_id}>{formatMoment(position.closed_at)}</RunLink>
        <span className="block text-small text-muted">after {timeOpen(position)}</span>
      </span>
    ),
  },
  {
    name: "Position",
    isText: true,
    show: ({ side, coin, strategy }) => (
      <>
        <Side of={side} coin={coin} />
        <span className="block text-small text-muted">{strategy}</span>
      </>
    ),
  },
  { name: "Amount", show: ({ quantity }) => formatQuantity(quantity) },
  { name: "Entry price", show: ({ entry_price: price }) => formatPrice(price) },
  {
    name: "Exit price",
    show: ({ exit_price: price }) => (price ? formatPrice(price) : <Unknown meaning="None" />),
  },
  { name: "Fees", show: ({ fees }) => formatMoney(fees) },
  { name: "Profit", show: (position) => <Profit of={position} /> },
  { name: "Closed by", isText: true, show: endOf },
];

/** What each long and each short brought from its entry to its exit. */
export function Closed() {
  const search = useSearch({ from: "/signed-in/positions" });
  const navigate = useNavigate({ from: "/positions" });
  const {
    data: { strategies },
  } = useSuspenseQuery(strategiesQuery);
  const { data, error, isPlaceholderData } = useQuery({
    ...closedPositionsQuery(search),
    placeholderData: keepPreviousData,
  });
  const change = (part: ClosedSearch) =>
    void navigate({ search: (now) => ({ ...now, page: undefined, ...part }), replace: true });
  const { side, strategy, page = 1 } = search;
  const isKnown = strategies.some(({ id }) => id === strategy);
  const hasFilters = side !== undefined || strategy !== undefined;
  return (
    <Pane aria-labelledby="closed" aria-busy={isPlaceholderData}>
      <div className="flex flex-wrap items-center gap-x-6 gap-y-2 pb-2">
        <h2 id="closed" className="mr-auto font-semibold">
          Closed positions
        </h2>
        <Choices
          label="Which positions"
          options={SIDES}
          chosen={side ?? "all"}
          onChoose={(chosen) => change({ side: chosen === "all" ? undefined : chosen })}
        />
        {strategies.length > 1 || strategy !== undefined ? (
          <Pick
            label="Strategy"
            value={`${strategy ?? ""}`}
            onPick={(id) => change({ strategy: id ? Number(id) : undefined })}
          >
            <option value="">All</option>
            {strategies.map(({ id, name }) => (
              <option key={id} value={id}>
                {name}
              </option>
            ))}
            {strategy === undefined || isKnown ? null : (
              <option value={strategy}>A deleted one</option>
            )}
          </Pick>
        ) : null}
      </div>
      <Failure error={error} />
      {data ? (
        <>
          <p className={data.total === 0 ? "text-muted" : "pb-2"}>
            {data.total === 0 && !hasFilters
              ? "None yet. Each one gets its own row here, with its entry price, its exit price and what it brought."
              : countOf(data.total, "position", hasFilters && !isPlaceholderData)}
          </p>
          {data.total > 0 ? (
            <Table
              columns={COLUMNS}
              rows={data.rows}
              keyOf={({ id }) => id}
              wideFrom="xl"
              narrow={(position) => <OnPhone position={position} />}
            />
          ) : null}
          <Pages
            page={page}
            size={data.page_size}
            total={data.total}
            onChoose={(chosen) => change({ page: chosen > 1 ? chosen : undefined })}
            isFurtherDown
          />
        </>
      ) : null}
    </Pane>
  );
}

function timeOpen({ opened_at: from, closed_at: to }: ClosedPosition): string {
  return formatDuration(Math.max(1, (Date.parse(to) - Date.parse(from)) / 1000));
}

/** "Take-profit", or several when it closed in parts. */
export function endOf({ ended_by: kinds }: Pick<ClosedPosition, "ended_by">): string {
  return kinds.map((kind) => CLOSES[kind]).join(", ");
}

function Profit({ of: { result, entry } }: { of: ClosedPosition }) {
  return (
    <>
      <Change value={result} />
      {isZero(entry) ? null : (
        <span className="block text-small">
          <ChangePercent ratio={divide(result, entry)} />
        </span>
      )}
    </>
  );
}

function OnPhone({ position }: { position: ClosedPosition }) {
  const { side, coin, strategy, quantity, entry_price: entry, exit_price: exit, run_id } = position;
  return (
    <>
      <Line
        left={
          <>
            <Side of={side} coin={coin} />
            <span className="block text-small text-muted">{strategy}</span>
          </>
        }
        right={<Profit of={position} />}
      />
      <Line
        isSmall
        left={`${formatPrice(entry)} to ${exit ? formatPrice(exit) : "nothing"}`}
        right={formatQuantity(quantity)}
      />
      <Line
        isSmall
        left={<RunLink run={run_id}>{formatMoment(position.closed_at)}</RunLink>}
        right={endOf(position)}
      />
    </>
  );
}
