import { keepPreviousData, useQuery, useSuspenseQuery } from "@tanstack/react-query";
import { useNavigate, useSearch } from "@tanstack/react-router";
import type { ReactNode } from "react";
import { portfolioQuery } from "../../api/portfolio";
import {
  type Choices as Available,
  choicesQuery,
  type List,
  ordersQuery,
  type TransactionsFound,
  transactionsQuery,
} from "../../api/transactions";
import { formatMoment } from "../../lib/dates";
import { formatMoney, isZero } from "../../lib/money";
import { Page, Pane } from "../../shell/Frame";
import { Button } from "../../ui/Button";
import { Choices } from "../../ui/Choices";
import { DayField } from "../../ui/DayField";
import { Pick, SearchField, Tick } from "../../ui/Filters";
import { Failure } from "../../ui/Notice";
import { NothingYet } from "../NothingYet";
import { Gaps } from "../portfolio/Gaps";
import { OrderList } from "./OrderList";
import {
  isFiltered,
  type ListSearch,
  readList,
  SIDES,
  STATES,
  TYPES,
  wantedOrders,
  wantedTransactions,
} from "./search";
import { TransactionList } from "./TransactionList";

const LISTS = [
  { value: "transactions", name: "Transactions" },
  { value: "orders", name: "Orders" },
] as const;

export function TransactionsPage() {
  const { data: available } = useSuspenseQuery(choicesQuery);
  const search = useSearch({ from: "/signed-in/transactions" });
  const navigate = useNavigate({ from: "/transactions" });
  // Another filter begins at the first page again. It joins what is in the address by then, because
  // a search only begins a moment after you typed it.
  const change = (part: ListSearch) =>
    navigate({ search: (now) => ({ ...now, page: undefined, ...part }), replace: true });
  if (available === null) {
    return (
      <Page title="Transaction history">
        <Pane className="grow">
          <NothingYet data={null} />
        </Pane>
      </Page>
    );
  }
  return (
    <Page title="Transaction history">
      <Pane aria-label="What to show" className="py-3!">
        <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3 pb-3">
          <Choices
            label="List"
            options={LISTS}
            chosen={search.show ?? "transactions"}
            onChoose={(list) => change({ show: list === "orders" ? list : undefined })}
          />
          <SearchField
            label={
              search.show ? "Search a pair or number" : "Search a coin, note, number or address"
            }
            value={search.search ?? ""}
            onSearch={(words) => change({ search: words || undefined })}
          />
        </div>
        <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
          <Filters search={search} available={available} onChange={change} />
        </div>
      </Pane>
      {search.show ? (
        <Orders search={search} onChange={change} />
      ) : (
        <Transactions search={search} onChange={change} />
      )}
      <Unavailable />
    </Page>
  );
}

interface FilterProps {
  search: ListSearch;
  onChange: (part: ListSearch) => void;
}

function Filters({ search, available, onChange }: FilterProps & { available: Available }) {
  // An old bookmark can have a coin that is not in your history any more.
  const coins = [...new Set([...available.coins, ...(search.coin ? [search.coin] : [])])];
  const pick = (part: Record<string, unknown>) => onChange(readOnly(part));
  return (
    <>
      {search.show ? (
        <>
          <Pick label="Status" value={search.state ?? ""} onPick={(state) => pick({ state })}>
            <option value="">Any</option>
            <Options of={STATES} />
          </Pick>
          <Pick label="Side" value={search.side ?? ""} onPick={(side) => pick({ side })}>
            <option value="">Both</option>
            <Options of={SIDES} />
          </Pick>
        </>
      ) : (
        <Pick label="Type" value={search.type ?? ""} onPick={(type) => pick({ type })}>
          <option value="">All</option>
          {available.types.map(({ type, count }) => (
            <option key={type} value={type}>
              {TYPES[type]} ({count.toLocaleString("en-US")})
            </option>
          ))}
        </Pick>
      )}
      <Pick label="Coin" value={search.coin ?? ""} onPick={(coin) => pick({ coin })}>
        <option value="">All</option>
        {coins.map((coin) => (
          <option key={coin}>{coin}</option>
        ))}
      </Pick>
      <DayField label="From" day={search.from ?? ""} onChoose={(from) => onChange({ from })} />
      <DayField label="To" day={search.to ?? ""} onChoose={(to) => onChange({ to })} />
      {search.show ? null : (
        <Tick
          label="Only with a fee"
          isOn={search.with_fee === true}
          onChange={(isOn) => onChange({ with_fee: isOn || undefined })}
        />
      )}
    </>
  );
}

/** Reads the choice the way it would be read from the address. Only what was chosen changes. */
function readOnly(part: Record<string, unknown>): ListSearch {
  const all: ListSearch = readList(part);
  return Object.fromEntries(Object.keys(part).map((name) => [name, all[name as keyof ListSearch]]));
}

function Options({ of }: { of: Record<string, string> }) {
  return Object.entries(of).map(([value, name]) => (
    <option key={value} value={value}>
      {name}
    </option>
  ));
}

function Transactions({ search, onChange }: FilterProps) {
  const { data, error, isPlaceholderData } = useQuery({
    ...transactionsQuery(wantedTransactions(search)),
    placeholderData: keepPreviousData,
  });
  return (
    <ListPane
      search={search}
      onChange={onChange}
      list={data}
      error={error}
      isOld={isPlaceholderData}
      one="transaction"
      note={data ? feesOf(data) : ""}
    >
      {data ? <TransactionList transactions={data.rows} /> : null}
    </ListPane>
  );
}

/** "12.50 USDT in fees". Nothing while no value is known, because 0 would be wrong. */
export function feesOf({ fees, fees_without_value: unknown }: TransactionsFound): string {
  if (unknown === 0) return `${formatMoney(fees)} USDT in fees`;
  if (isZero(fees)) return "";
  const those = unknown === 1 ? "1 fee" : `${unknown.toLocaleString("en-US")} fees`;
  return `${formatMoney(fees)} USDT in fees, not counting ${those} of unknown value`;
}

function Orders({ search, onChange }: FilterProps) {
  const { data, error, isPlaceholderData } = useQuery({
    ...ordersQuery(wantedOrders(search)),
    placeholderData: keepPreviousData,
  });
  return (
    <ListPane
      search={search}
      onChange={onChange}
      list={data}
      error={error}
      isOld={isPlaceholderData}
      one="order"
    >
      {data ? <OrderList orders={data.rows} /> : null}
    </ListPane>
  );
}

function ListPane({
  search,
  onChange,
  list,
  error,
  isOld,
  one,
  note,
  children,
}: FilterProps & {
  list: List<unknown> | undefined;
  error: Error | null;
  /** While the new one is on its way. */
  isOld: boolean;
  /** What one row is, as in "one order". */
  one: string;
  note?: string;
  children: ReactNode;
}) {
  const hasFilters = isFiltered(search);
  return (
    <div className="flex grow flex-col" aria-busy={isOld}>
      <Pane aria-label={`Your ${one}s`} className="grow">
        <Failure error={error} />
        {list ? (
          <>
            <div className="flex flex-wrap items-baseline justify-between gap-x-6 pb-2">
              <p>
                {countOf(list.total, one, hasFilters && !isOld)}
                {note && list.total > 0 ? <span className="text-muted">, {note}</span> : null}
              </p>
              {hasFilters ? (
                <Button className="-my-1" onClick={() => onChange(everything(search))}>
                  Show everything
                </Button>
              ) : null}
            </div>
            {list.total > 0 ? children : null}
            <Pages
              page={search.page ?? 1}
              size={list.page_size}
              total={list.total}
              onChoose={(page) => onChange({ page: page > 1 ? page : undefined })}
            />
          </>
        ) : null}
      </Pane>
    </div>
  );
}

/** "3 orders match", "1 order", or that there is none. */
export function countOf(total: number, one: string, hasFilters: boolean): string {
  if (total === 0) return hasFilters ? `No ${one} matches.` : `There are no ${one}s yet.`;
  const rows = `${total.toLocaleString("en-US")} ${one}${total === 1 ? "" : "s"}`;
  if (!hasFilters) return rows;
  return `${rows} ${total === 1 ? "matches" : "match"}`;
}

function everything({ show }: ListSearch): ListSearch {
  return { ...readList({}), show };
}

function Pages({
  page,
  size,
  total,
  onChoose,
}: {
  page: number;
  size: number;
  total: number;
  onChoose: (page: number) => void;
}) {
  const last = Math.max(1, Math.ceil(total / size));
  if (last === 1 && page === 1) return null;
  const go = (to: number) => {
    onChoose(to);
    window.scrollTo({ top: 0 });
  };
  return (
    <nav aria-label="More rows" className="flex items-center gap-3 border-t border-rule pt-3">
      <Button look="plain" disabled={page <= 1} onClick={() => go(Math.min(page - 1, last))}>
        Newer
      </Button>
      <Button look="plain" disabled={page >= last} onClick={() => go(page + 1)}>
        Older
      </Button>
      <p className="text-muted">
        Page {page.toLocaleString("en-US")} of {last.toLocaleString("en-US")}
      </p>
    </nav>
  );
}

/** What this list cannot have, and why. */
function Unavailable() {
  const { data } = useQuery(portfolioQuery);
  if (!data) return null;
  return (
    <>
      {data.history_from ? (
        <Pane aria-labelledby="begins">
          <h2 id="begins" className="pb-2 font-semibold">
            Where your history begins
          </h2>
          <p className="max-w-prose text-muted">
            On {formatMoment(data.history_from)}, with the virtual coins you had at that moment.
            What you did before is not in this list.
          </p>
        </Pane>
      ) : null}
      {data.gaps.length > 0 ? <Gaps gaps={data.gaps} /> : null}
    </>
  );
}
