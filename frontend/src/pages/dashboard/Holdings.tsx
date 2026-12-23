import type { DashboardData, Holding } from "../../api/dashboard";
import { formatMoney, formatPercent, formatPrice, formatQuantity } from "../../lib/money";
import { Pane } from "../../shell/Frame";
import { Change } from "../../ui/Amount";

const NUMBER = "py-2 pl-6 text-right whitespace-nowrap";

export function Holdings({
  data,
  isConnected,
}: {
  data: DashboardData | null;
  isConnected: boolean;
}) {
  const holdings = data?.holdings ?? [];
  return (
    <Pane aria-labelledby="holdings" className="grow">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 pb-2">
        <h2 id="holdings" className="font-semibold">
          Holdings
        </h2>
        {data ? (
          <p className="text-muted">
            <span className="text-ink">{formatMoney(data.available)}</span> USDT available to trade
          </p>
        ) : null}
      </div>
      {holdings.length === 0 ? (
        <p className="border-t border-rule py-3 text-muted">
          {data === null && isConnected
            ? "Your coins and their value appear here in the next phase."
            : "There are no holdings to show yet."}
        </p>
      ) : (
        <>
          <WideTable holdings={holdings} />
          <NarrowList holdings={holdings} />
        </>
      )}
    </Pane>
  );
}

function WideTable({ holdings }: { holdings: Holding[] }) {
  return (
    <table className="hidden w-full md:table">
      <thead className="text-small text-muted">
        <tr>
          <th className="py-2 text-left font-normal">Coin</th>
          <th className={`${NUMBER} font-normal`}>Amount</th>
          <th className={`${NUMBER} font-normal`}>Price</th>
          <th className={`${NUMBER} font-normal`}>Value</th>
          <th className={`${NUMBER} font-normal`}>Unrealised P&L</th>
          <th className="w-1/4 py-2 pl-10 text-left font-normal">Share of portfolio</th>
        </tr>
      </thead>
      <tbody>
        {holdings.map((holding) => (
          <tr key={holding.symbol} className="border-t border-rule hover:bg-raised/40">
            <th scope="row" className="py-2 text-left font-medium whitespace-nowrap">
              {holding.symbol} <span className="ml-1 font-normal text-muted">{holding.name}</span>
            </th>
            <td className={NUMBER}>{formatQuantity(holding.quantity)}</td>
            <td className={NUMBER}>{formatPrice(holding.price)}</td>
            <td className={NUMBER}>{formatMoney(holding.value)}</td>
            <td className={NUMBER}>
              <Change value={holding.unrealised} />
            </td>
            <td className="py-2 pl-10">
              <Share ratio={holding.share} />
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function NarrowList({ holdings }: { holdings: Holding[] }) {
  return (
    <ul className="md:hidden">
      {holdings.map((holding) => (
        <li key={holding.symbol} className="border-t border-rule py-2.5">
          <div className="flex justify-between gap-4">
            <span className="font-medium">{holding.symbol}</span>
            <span>{formatMoney(holding.value)}</span>
          </div>
          <div className="flex justify-between gap-4 text-small text-muted">
            <span>
              {formatQuantity(holding.quantity)} at {formatPrice(holding.price)}
            </span>
            <Change value={holding.unrealised} />
          </div>
          <div className="pt-1.5 text-small">
            <Share ratio={holding.share} />
          </div>
        </li>
      ))}
    </ul>
  );
}

function Share({ ratio }: { ratio: string }) {
  return (
    <div className="flex items-center gap-3">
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
