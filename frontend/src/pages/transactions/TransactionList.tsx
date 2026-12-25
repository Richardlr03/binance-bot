import type { Transaction } from "../../api/transactions";
import { formatMoment } from "../../lib/dates";
import { Change } from "../../ui/Amount";
import { Unknown } from "../../ui/Sum";
import { type Column, Table } from "../../ui/Table";
import { type CoinAmount, priceOf, sidesOf, sizeOf } from "./amounts";
import { TYPES } from "./search";

const COLUMNS: Column<Transaction>[] = [
  {
    name: "When",
    show: ({ occurred_at: at }) => (
      <span className="font-normal whitespace-nowrap text-muted">{formatMoment(at)}</span>
    ),
  },
  {
    name: "Type",
    isText: true,
    show: (row) => (
      <>
        <span className="font-medium">{TYPES[row.type]}</span>
        <span className="block text-small text-muted">{moreAbout(row)}</span>
      </>
    ),
  },
  { name: "Coin", isText: true, show: ({ coin }) => coin ?? <Unknown meaning="None" /> },
  { name: "Price", show: (row) => priceOf(row) ?? <Unknown meaning="None" /> },
  { name: "In", show: (row) => <Amounts of={sidesOf(row).received} /> },
  { name: "Out", show: (row) => <Amounts of={sidesOf(row).given} /> },
  { name: "Fee", show: (row) => <Amounts of={sidesOf(row).fees} /> },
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
  const price = priceOf(row);
  const amounts = [
    ...received.map((amount) => `+${written(amount)}`),
    ...given.map((amount) => `\u2212${written(amount)}`),
  ];
  return (
    <div className="flex justify-between gap-4 text-small text-muted">
      <div className="min-w-0">
        <p className="text-body text-ink">
          <span className="font-medium">{TYPES[row.type]}</span> {row.coin}
        </p>
        {price === null ? null : <p>at {price}</p>}
        <p>{formatMoment(row.occurred_at)}</p>
        <p className="wrap-anywhere">{moreAbout(row)}</p>
      </div>
      <div className="shrink-0 text-right">
        {amounts.map((amount) => (
          <p key={amount} className="text-body text-ink">
            {amount}
          </p>
        ))}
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

/** A note, and whether it comes from you instead of from Binance. */
function moreAbout({ note, by_hand: isByHand }: Transaction): string {
  return [isByHand ? "Added by you" : "", note ?? ""].filter(Boolean).join(". ");
}

function written(amount: CoinAmount): string {
  return `${sizeOf(amount)} ${amount.asset}${amount.wallet ? ` (${amount.wallet})` : ""}`;
}

function Amounts({ of: amounts }: { of: CoinAmount[] }) {
  if (amounts.length === 0) return <Unknown meaning="None" />;
  return amounts.map((amount) => (
    <span key={written(amount)} className="block">
      {sizeOf(amount)} <span className="text-muted">{amount.asset}</span>
      {amount.wallet ? <span className="block text-small text-muted">{amount.wallet}</span> : null}
    </span>
  ));
}
