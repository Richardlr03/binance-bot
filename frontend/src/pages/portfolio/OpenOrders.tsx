import type { OpenOrder } from "../../api/portfolio";
import { formatMoment } from "../../lib/dates";
import { formatPrice, formatQuantity, isZero } from "../../lib/money";
import { Pane } from "../../shell/Frame";

const NUMBER = "py-2 pl-6 text-right whitespace-nowrap";

export function OpenOrders({ orders, place }: { orders: OpenOrder[]; place: string }) {
  return (
    <Pane aria-labelledby="open-orders" className="grow">
      <h2 id="open-orders" className="pb-2 font-semibold">
        Open orders
      </h2>
      {orders.length === 0 ? (
        <p className="text-muted">You have none {place}.</p>
      ) : (
        <>
          <table className="hidden w-full md:table">
            <thead className="text-small text-muted">
              <tr>
                <th className="py-2 text-left font-normal">Order</th>
                <th className={`${NUMBER} font-normal`}>Price</th>
                <th className={`${NUMBER} font-normal`}>Amount</th>
                <th className={`${NUMBER} font-normal`}>Filled</th>
                <th className={`${NUMBER} font-normal`}>Placed</th>
              </tr>
            </thead>
            <tbody>
              {orders.map((order) => (
                <tr key={identity(order)} className="border-t border-rule">
                  <th scope="row" className="py-2 text-left font-normal">
                    <span className="font-medium">{order.symbol}</span> {kind(order)}
                  </th>
                  <td className={NUMBER}>{price(order)}</td>
                  <td className={NUMBER}>{formatQuantity(order.quantity)}</td>
                  <td className={NUMBER}>{formatQuantity(order.executed_quantity)}</td>
                  <td className={`${NUMBER} text-muted`}>{formatMoment(order.placed_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <ul className="md:hidden">
            {orders.map((order) => (
              <li key={identity(order)} className="border-t border-rule py-2.5">
                <div className="flex justify-between gap-4">
                  <span>
                    <span className="font-medium">{order.symbol}</span> {kind(order)}
                  </span>
                  <span>{price(order)}</span>
                </div>
                <p className="text-small text-muted">
                  {formatQuantity(order.executed_quantity)} of {formatQuantity(order.quantity)}{" "}
                  filled, placed {formatMoment(order.placed_at)}
                </p>
              </li>
            ))}
          </ul>
        </>
      )}
    </Pane>
  );
}

function identity(order: OpenOrder): string {
  return [order.symbol, order.placed_at, order.side, order.price, order.quantity].join(" ");
}

/** "Buy, stop loss limit", from Binance's "BUY" and "STOP_LOSS_LIMIT". */
export function kind({ side, type }: Pick<OpenOrder, "side" | "type">): string {
  const words = type.toLowerCase().replaceAll("_", " ");
  return `${side.charAt(0)}${side.slice(1).toLowerCase()}, ${words}`;
}

/** A market order has no price of its own, and a stop order has one more. */
export function price({ price: limit, stop_price: stop }: OpenOrder): string {
  const parts = [];
  if (!isZero(limit)) parts.push(formatPrice(limit));
  if (!isZero(stop)) parts.push(`stop at ${formatPrice(stop)}`);
  return parts.join(", ") || "Market price";
}
