import type { OpenOrder } from "../../api/portfolio";
import { formatMoment } from "../../lib/dates";
import { formatQuantity, isZero } from "../../lib/money";
import { Pane } from "../../shell/Frame";
import { type Column, Line, Table } from "../../ui/Table";

const COLUMNS: Column<OpenOrder>[] = [
  { name: "Order", show: (order) => <Name order={order} /> },
  { name: "Price", show: price },
  { name: "Amount", show: ({ quantity }) => formatQuantity(quantity) },
  { name: "Filled", show: ({ executed_quantity: filled }) => formatQuantity(filled) },
  {
    name: "Placed",
    show: ({ placed_at: at }) => <span className="text-muted">{formatMoment(at)}</span>,
  },
];

export function OpenOrders({ orders, place }: { orders: OpenOrder[]; place: string }) {
  return (
    <Pane aria-labelledby="open-orders" className="grow">
      <h2 id="open-orders" className="pb-2 font-semibold">
        Open orders
      </h2>
      {orders.length === 0 ? (
        <p className="text-muted">You have none {place}.</p>
      ) : (
        <Table
          columns={COLUMNS}
          rows={orders}
          keyOf={identity}
          narrow={(order) => (
            <>
              <Line
                left={
                  <span className="font-medium">
                    <Name order={order} />
                  </span>
                }
                right={price(order)}
              />
              <p className="text-small text-muted">
                {formatQuantity(order.executed_quantity)} of {formatQuantity(order.quantity)}{" "}
                filled, placed {formatMoment(order.placed_at)}
              </p>
            </>
          )}
        />
      )}
    </Pane>
  );
}

function Name({ order }: { order: OpenOrder }) {
  return (
    <>
      {order.symbol} <span className="font-normal">{kind(order)}</span>
    </>
  );
}

function identity(order: OpenOrder): string {
  return [order.symbol, order.placed_at, order.side, order.price, order.quantity].join(" ");
}

/** "Buy, stop loss limit", from Binance's "BUY" and "STOP_LOSS_LIMIT". */
export function kind({ side, type }: Pick<OpenOrder, "side" | "type">): string {
  return `${side.charAt(0)}${side.slice(1).toLowerCase()}, ${typeInWords(type)}`;
}

/** A "limit maker" is a limit order that only waits, such as every take-profit of the bot. */
export function typeInWords(type: string): string {
  return type === "LIMIT_MAKER" ? "limit" : type.toLowerCase().replaceAll("_", " ");
}

interface Prices {
  price: string | null;
  stop_price: string | null;
}

/** A market order has no price of its own, and a stop order has one more. */
export function price({ price: limit, stop_price: stop }: Prices): string {
  const parts = [];
  if (limit && !isZero(limit)) parts.push(formatQuantity(limit, 2));
  if (stop && !isZero(stop)) parts.push(`stop at ${formatQuantity(stop, 2)}`);
  return parts.join(", ") || "Market price";
}
