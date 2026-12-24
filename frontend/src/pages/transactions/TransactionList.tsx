import type { Transaction } from "../../api/transactions";
import { formatMoment } from "../../lib/dates";
import { formatMoney, formatQuantity } from "../../lib/money";
import { Change } from "../../ui/Amount";
import { Unknown } from "../../ui/Sum";
import { type Column, Table } from "../../ui/Table";
import { type CoinAmount, sidesOf, valueIn, worthOf } from "./amounts";
import { TYPES } from "./search";

const COLUMNS: Column<Transaction>[] = [
  {
    name: "When",
    show: ({ occurred_at: at }) => (
      <span className="font-normal whitespace-nowrap text-muted">{formatMoment(at)}</span>
    ),
  },
  {
    name: "What",
    isText: true,
    show: (row) => (
      <>
        <Name of={row} />
        <span className="block text-small text-muted">{moreAbout(row)}</span>
      </>
    ),
  },
  { name: "In", show: (row) => <Amounts of={sidesOf(row).received} /> },
  { name: "Out", show: (row) => <Amounts of={sidesOf(row).given} /> },
  { name: "Fee", show: (row) => <Fee of={row} /> },
  { name: "Worth", show: (row) => <Worth value={worthOf(row)} /> },
  {
    name: "Profit",
    show: ({ profit }) =>
      profit === null ? <Unknown meaning="None" /> : <Change value={profit} />,
  },
];

export function TransactionList({ transactions }: { transactions: Transaction[] }) {
  return (
    <Table
      columns={COLUMNS}
      rows={transactions}
      keyOf={({ id }) => id}
      wideFrom="xl"
      narrow={(row) => <Short row={row} />}
    />
  );
}

/** The same in a list, for a window without room for the table. */
function Short({ row }: { row: Transaction }) {
  const { received, given, fees } = sidesOf(row);
  const more = moreAbout(row);
  const worth = worthOf(row);
  const saysWorth = [...received, ...given].some(({ asset }) => asset === "USDT");
  const amounts = [
    ...received.map((amount) => `+${written(amount)}`),
    ...given.map((amount) => `\u2212${written(amount)}`),
  ];
  return (
    <div className="flex justify-between gap-4 text-small text-muted">
      <div className="min-w-0">
        <p className="text-body text-ink">
          <Name of={row} />
        </p>
        <p>{formatMoment(row.occurred_at)}</p>
        <p className="wrap-anywhere">{more}</p>
      </div>
      <div className="shrink-0 text-right">
        {amounts.map((amount) => (
          <p key={amount} className="text-body text-ink">
            {amount}
          </p>
        ))}
        {worth === null || saysWorth ? null : <p>Worth {formatMoney(worth)}</p>}
        {fees.length > 0 ? <p>Fee {fees.map(written).join(", ")}</p> : null}
        {row.profit === null ? null : (
          <p>
            Profit <Change value={row.profit} />
          </p>
        )}
      </div>
    </div>
  );
}

function Name({ of: { type, symbol } }: { of: Transaction }) {
  return (
    <>
      <span className="font-medium">{TYPES[type]}</span> {symbol}
    </>
  );
}

/** What else is known about it: the number of the order, or a note. */
function moreAbout({ order_id: order, note, by_hand: isByHand }: Transaction): string {
  return [order ? `Order ${order}` : "", isByHand ? "Added by you" : "", note ?? ""]
    .filter(Boolean)
    .join(". ");
}

function written({ asset, amount, wallet }: CoinAmount): string {
  return `${formatQuantity(amount)} ${asset}${wallet ? ` (${wallet})` : ""}`;
}

function Amounts({ of: amounts }: { of: CoinAmount[] }) {
  if (amounts.length === 0) return <Unknown meaning="Nothing" />;
  return amounts.map((amount) => (
    <span key={written(amount)} className="block">
      {formatQuantity(amount.amount)} <span className="text-muted">{amount.asset}</span>
      {amount.wallet ? <span className="block text-small text-muted">{amount.wallet}</span> : null}
    </span>
  ));
}

function Fee({ of: row }: { of: Transaction }) {
  const { fees } = sidesOf(row);
  const value = valueIn(row.amounts, "fee");
  if (fees.length === 0) return <Unknown meaning="None" />;
  return (
    <>
      <Amounts of={fees} />
      {value !== null && fees.some(({ asset }) => asset !== "USDT") ? (
        <span className="block text-small text-muted">{formatMoney(value)} USDT</span>
      ) : null}
    </>
  );
}

function Worth({ value }: { value: string | null }) {
  return value === null ? <Unknown meaning="Not known, or nothing changed" /> : formatMoney(value);
}
