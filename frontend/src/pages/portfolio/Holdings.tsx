import type { Holding } from "../../api/portfolio";
import { formatQuantity, isZero } from "../../lib/money";
import { Pane } from "../../shell/Frame";

const NUMBER = "py-2 pl-6 text-right whitespace-nowrap";

interface HoldingsProps {
  holdings: Holding[];
  /** Demo Trading has no other wallets, so there is nothing to tell apart or to add up. */
  onlySpot: boolean;
}

export function Holdings({ holdings, onlySpot }: HoldingsProps) {
  return (
    <Pane aria-labelledby="holdings">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 pb-2">
        <h2 id="holdings" className="font-semibold">
          Your coins
        </h2>
        <p className="text-muted">What they cost and are worth comes in the next phase.</p>
      </div>
      {holdings.length === 0 ? (
        <p className="border-t border-rule py-3 text-muted">There is nothing in this account.</p>
      ) : (
        <>
          <WideTable holdings={holdings} onlySpot={onlySpot} />
          <NarrowList holdings={holdings} onlySpot={onlySpot} />
        </>
      )}
    </Pane>
  );
}

function WideTable({ holdings, onlySpot }: HoldingsProps) {
  // On a wide screen, only three columns would be far apart and hard to follow.
  const width = onlySpot ? "max-w-3xl" : "";
  return (
    <table className={`hidden w-full md:table ${width}`}>
      <thead className="text-small text-muted">
        <tr>
          <th className="py-2 text-left font-normal">Coin</th>
          <th className={`${NUMBER} font-normal`}>{onlySpot ? "Amount" : "Spot"}</th>
          <th className={`${NUMBER} font-normal`}>Of that, in open orders</th>
          {onlySpot ? null : (
            <>
              <th className={`${NUMBER} font-normal`}>Funding</th>
              <th className={`${NUMBER} font-normal`}>Simple Earn</th>
              <th className={`${NUMBER} font-normal`}>Total</th>
            </>
          )}
        </tr>
      </thead>
      <tbody>
        {holdings.map((holding) => (
          <tr key={holding.asset} className="border-t border-rule hover:bg-raised/40">
            <th scope="row" className="py-2 text-left font-medium">
              {holding.asset}
            </th>
            <Amount value={holding.spot} />
            <Amount value={holding.in_orders} />
            {onlySpot ? null : (
              <>
                <Amount value={holding.funding} />
                <Amount value={holding.earn} />
                <td className={NUMBER}>{formatQuantity(holding.total)}</td>
              </>
            )}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** Zeros step back, so that the wallets with something in them stand out. */
function Amount({ value }: { value: string }) {
  return (
    <td className={`${NUMBER} ${isZero(value) ? "text-muted" : ""}`}>{formatQuantity(value)}</td>
  );
}

function NarrowList({ holdings, onlySpot }: HoldingsProps) {
  return (
    <ul className="md:hidden">
      {holdings.map((holding) => (
        <li key={holding.asset} className="border-t border-rule py-2.5">
          <div className="flex justify-between gap-4">
            <span className="font-medium">{holding.asset}</span>
            <span>{formatQuantity(holding.total)}</span>
          </div>
          <p className="text-small text-muted">
            {onlySpot ? inOrders(holding) : describe(holding)}
          </p>
        </li>
      ))}
    </ul>
  );
}

/** "0.1 in open orders", or nothing. */
export function inOrders({ in_orders: locked }: Holding): string {
  return isZero(locked) ? "" : `${formatQuantity(locked)} in open orders`;
}

/** "Spot 0.5 (0.1 in open orders), Simple Earn 2" */
export function describe(holding: Holding): string {
  const locked = inOrders(holding);
  return [
    ["Spot", holding.spot, locked && ` (${locked})`],
    ["Funding", holding.funding, ""],
    ["Simple Earn", holding.earn, ""],
  ]
    .filter(([, amount]) => !isZero(amount as string))
    .map(([wallet, amount, more]) => `${wallet} ${formatQuantity(amount as string)}${more}`)
    .join(", ");
}
