import type { Order } from "../../api/transactions";
import { formatMoment } from "../../lib/dates";
import { formatQuantity, formatUsdt, isZero } from "../../lib/money";
import { Change } from "../../ui/Amount";
import { Unknown } from "../../ui/Sum";
import { type Column, Line, Table } from "../../ui/Table";
import { price, typeInWords } from "../portfolio/OpenOrders";
import { priceOf } from "./amounts";
import { SIDES } from "./search";

const STATUS: Record<string, string> = {
  NEW: "Open",
  PARTIALLY_FILLED: "Partly filled",
  FILLED: "Filled",
  CANCELED: "Cancelled",
  REJECTED: "Rejected",
  EXPIRED: "Expired",
  // Your own order would have been on the other side.
  EXPIRED_IN_MATCH: "Expired",
};

/** Binance can add a status that is not known here yet. */
export function statusOf(status: string): string {
  return STATUS[status] ?? inWords(status);
}

function inWords(name: string): string {
  return name.toLowerCase().replaceAll("_", " ");
}

const COLUMNS: Column<Order>[] = [
  {
    name: "Placed",
    show: ({ placed_at: at }) => (
      <span className="font-normal whitespace-nowrap text-muted">{formatMoment(at)}</span>
    ),
  },
  {
    name: "Type",
    isText: true,
    show: (order) => (
      <>
        <span className="font-medium">{sideOf(order)}</span>
        <span className="block text-small text-muted">{typeInWords(order.type)}</span>
      </>
    ),
  },
  { name: "Coin", isText: true, show: coinOf },
  { name: "Status", isText: true, show: ({ status }) => statusOf(status) },
  { name: "Price", show: paid },
  { name: "Filled", show: filled },
  {
    name: "Fee",
    show: ({ fees }) =>
      fees === null || isZero(fees) ? (
        <Unknown meaning="None" />
      ) : (
        <>
          {formatUsdt(fees)} <span className="text-muted">USDT</span>
        </>
      ),
  },
  {
    name: "Profit",
    show: ({ profit }) =>
      profit === null ? <Unknown meaning="None" /> : <Change value={profit} />,
  },
];

export function OrderList({ orders }: { orders: Order[] }) {
  return (
    <Table
      columns={COLUMNS}
      rows={orders}
      keyOf={(order) => `${order.symbol} ${order.order_id}`}
      wideFrom="xl"
      narrow={(order) => (
        <>
          <Line
            left={
              <>
                <span className="font-medium">{sideOf(order)}</span> {coinOf(order)}
              </>
            }
            right={statusOf(order.status)}
          />
          <Line
            isSmall
            left={`${filled(order)} at ${paid(order)}`}
            right={order.profit === null ? "" : <Change value={order.profit} />}
          />
          <p className="text-small text-muted">
            {formatMoment(order.placed_at)}, {typeInWords(order.type)}
          </p>
        </>
      )}
    />
  );
}

function sideOf({ side }: Order): string {
  return side === "BUY" || side === "SELL" ? SIDES[side] : inWords(side);
}

function coinOf({ coin, symbol }: Order): string {
  return coin ?? symbol;
}

/** The average that it got, or the price that it waits for. */
export function paid(order: Pick<Order, "average_price" | "price_in" | "price" | "stop_price">) {
  return priceOf({ price: order.average_price, price_in: order.price_in }) ?? price(order);
}

/** "0.5", or "0.2 of 0.5" when it was not filled completely. */
function filled({ executed_quantity: done, quantity }: Order): string {
  const all = formatQuantity(quantity);
  return formatQuantity(done) === all ? all : `${formatQuantity(done)} of ${all}`;
}
