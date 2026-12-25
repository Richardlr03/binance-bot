import { Link } from "@tanstack/react-router";
import type { HeldCoin } from "../../api/bot";
import { formatMoney, formatPrice, formatQuantity, isZero } from "../../lib/money";
import { Pane } from "../../shell/Frame";
import { type Column, Line, Table } from "../../ui/Table";
import { To } from "../NothingYet";

const COLUMNS: Column<HeldCoin>[] = [
  { name: "Coin", show: ({ coin }) => coin },
  { name: "You own", show: ({ owned }) => formatQuantity(owned) },
  { name: "Bought by longs", show: ({ in_longs: coins }) => formatQuantity(coins) },
  { name: "The rest, for shorts", show: ({ yours }) => formatQuantity(yours) },
  { name: "Shorts will buy back", show: ({ in_shorts: coins }) => formatQuantity(coins) },
  { name: "Price now", show: ({ price }) => formatPrice(price) },
  { name: "Value", show: ({ value }) => formatMoney(value) },
];

export function Coins({ coins }: { coins: HeldCoin[] }) {
  return (
    <Pane aria-labelledby="coins" className="grow">
      <h2 id="coins" className="pb-2 font-semibold">
        Coins that your strategies trade
      </h2>
      <p className="max-w-prose pb-3 text-muted">
        A long needs free USDT, and a short needs coins that no long bought. When the short closes,
        it buys them back. Amounts that you protect on the{" "}
        <To page="/risk">Risk management page</To> are never sold. All your other coins are on the{" "}
        <To page="/portfolio">Portfolio page</To>.
      </p>
      {coins.length === 0 ? (
        <p className="text-muted">
          There are none.{" "}
          <Link
            to="/strategies"
            className="underline decoration-rule underline-offset-4 hover:decoration-ink"
          >
            See your strategies
          </Link>
        </p>
      ) : (
        <Table
          columns={COLUMNS}
          rows={coins}
          keyOf={({ symbol }) => symbol}
          wideFrom="xl"
          narrow={(coin) => (
            <>
              <Line
                left={<span className="font-medium">{coin.coin}</span>}
                right={`${formatMoney(coin.value)} USDT`}
              />
              <p className="text-small text-muted">{sharesOf(coin)}</p>
            </>
          )}
        />
      )}
    </Pane>
  );
}

/** "0.7 at 50,000.00, of which longs bought 0.5. Shorts will buy back 0.1." */
export function sharesOf({ owned, price, in_longs: longs, in_shorts: shorts }: HeldCoin): string {
  const bought = isZero(longs) ? "" : `, of which longs bought ${formatQuantity(longs)}`;
  const sold = isZero(shorts) ? "" : ` Shorts will buy back ${formatQuantity(shorts)}.`;
  return `${formatQuantity(owned)} at ${formatPrice(price)}${bought}.${sold}`;
}
