import { Link } from "@tanstack/react-router";
import type { Dashboard, Holding } from "../../api/dashboard";
import {
  addAll,
  formatMoney,
  formatPercent,
  formatPrice,
  formatQuantity,
  isLess,
  isZero,
} from "../../lib/money";
import { Pane } from "../../shell/Frame";
import { Change } from "../../ui/Amount";
import { Unknown } from "../../ui/Sum";
import { type Column, Line, Table } from "../../ui/Table";

const NO_PRICE = "Binance has no price for it";
/** Accounts often have many leftovers. The Portfolio page lists them too. */
const LITTLE = "1";

export function Holdings({ data }: { data: Dashboard | null }) {
  const holdings = data?.holdings ?? [];
  const worthShowing = holdings.filter(
    ({ price, value, in_shorts: sold }) => price && (!isLess(value, LITTLE) || !isZero(sold)),
  );
  const others = holdings.filter((holding) => !worthShowing.includes(holding));
  return (
    <Pane aria-labelledby="holdings" className="grow">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 pb-2">
        <h2 id="holdings" className="font-semibold">
          Holdings
        </h2>
        {data?.today ? (
          <p className="text-muted">
            <span className="text-ink">{formatMoney(data.available)}</span> USDT available to trade
          </p>
        ) : null}
      </div>
      {holdings.length === 0 ? (
        <p className="border-t border-rule py-3 text-muted">There are no holdings to show yet.</p>
      ) : (
        <>
          <Table
            columns={COLUMNS}
            rows={worthShowing}
            keyOf={({ asset }) => asset}
            narrow={(holding) => <OnPhone holding={holding} />}
          />
          <Others holdings={others} />
        </>
      )}
    </Pane>
  );
}

const COLUMNS: Column<Holding>[] = [
  { name: "Coin", show: ({ asset }) => asset },
  {
    name: "Amount",
    show: (holding) => (
      <>
        {formatQuantity(holding.quantity)}
        <SoldByShorts of={holding} />
      </>
    ),
  },
  { name: "Price", show: (holding) => <Price of={holding} /> },
  { name: "Value", show: ({ value }) => formatMoney(value) },
  { name: "Unrealised P&L", show: ({ unrealised }) => <Change value={unrealised} /> },
  { name: "Share of portfolio", isText: true, show: ({ share }) => <Share ratio={share} /> },
];

function OnPhone({ holding }: { holding: Holding }) {
  return (
    <>
      <Line
        left={<span className="font-medium">{holding.asset}</span>}
        right={formatMoney(holding.value)}
      />
      <Line
        isSmall
        left={
          <>
            {formatQuantity(holding.quantity)} at <Price of={holding} />
          </>
        }
        right={<Change value={holding.unrealised} />}
      />
      <SoldByShorts of={holding} />
      <div className="pt-1.5 text-small">
        <Share ratio={holding.share} />
      </div>
    </>
  );
}

function SoldByShorts({ of: { in_shorts: coins } }: { of: Holding }) {
  if (isZero(coins)) return null;
  return (
    <span className="block text-small text-muted">
      {formatQuantity(coins)} more is sold by open shorts
    </span>
  );
}

function Price({ of: { price } }: { of: Holding }) {
  return price ? formatPrice(price) : <Unknown meaning={NO_PRICE} />;
}

function Share({ ratio }: { ratio: string }) {
  return (
    <div className="flex items-center gap-3 md:min-w-40">
      <div className="h-1.5 grow">
        <div
          className="h-full min-w-0.5 rounded-r-full bg-accent"
          style={{ width: `${Number(ratio) * 100}%` }}
        />
      </div>
      <span className="w-13 text-right">{formatPercent(ratio, { decimals: 1 })}</span>
    </div>
  );
}

function Others({ holdings }: { holdings: Holding[] }) {
  if (holdings.length === 0) return null;
  const value = addAll(holdings.map((holding) => holding.value));
  return (
    <p className="border-t border-rule py-2.5 text-muted">
      {holdings.length === 1 ? "1 more coin is" : `${holdings.length} more coins are`} worth less
      than {LITTLE} USDT{holdings.length === 1 ? "" : " each"}, {formatMoney(value)} in total.{" "}
      <Link to="/portfolio" className="text-ink underline underline-offset-4">
        Portfolio
      </Link>{" "}
      lists everything.
    </p>
  );
}
