import type { Order } from "../../api/transactions";
import { formatMoment } from "../../lib/dates";
import { formatMoney, formatPrice, formatQuantity, isZero } from "../../lib/money";
import { Change } from "../../ui/Amount";
import { Unknown } from "../../ui/Sum";
import { type Column, Line, Table } from "../../ui/Table";
import { kind, price } from "../portfolio/OpenOrders";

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
  return STATUS[status] ?? status.toLowerCase().replaceAll("_", " ");
}

const COLUMNS: Column<Order>[] = [
  {
    name: "Placed",
    show: ({ placed_at: at }) => (
      <span className="font-normal whitespace-nowrap text-muted">{formatMoment(at)}</span>
    ),
  },
  {
    name: "Order",
    isText: true,
    show: (order) => (
      <>
        <span className="font-medium">{order.symbol}</span> {kind(order)}
        <span className="block text-small text-muted">Number {order.order_id}</span>
      </>
    ),
  },
  { name: "Status", isText: true, show: ({ status }) => statusOf(status) },
  { name: "Price", show: price },
  {
    name: "Average price",
    show: ({ average_price: average }) => orNone(average, formatPrice),
  },
  { name: "Filled", show: filled },
  { name: "Worth", show: ({ value }) => orNone(value, formatMoney) },
  { name: "Fees", show: ({ fees }) => orNone(fees, formatMoney) },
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
                <span className="font-medium">{order.symbol}</span> {kind(order)}
              </>
            }
            right={statusOf(order.status)}
          />
          <Line
            isSmall
            left={`${filled(order)} at ${order.average_price ? formatPrice(order.average_price) : price(order)}`}
            right={order.profit === null ? "" : <Change value={order.profit} />}
          />
          <p className="text-small text-muted">
            {formatMoment(order.placed_at)}, number {order.order_id}
          </p>
        </>
      )}
    />
  );
}

/** "0.5", or "0.2 of 0.5" when it was not filled completely. */
function filled({ executed_quantity: done, quantity }: Order): string {
  const all = formatQuantity(quantity);
  return formatQuantity(done) === all ? all : `${formatQuantity(done)} of ${all}`;
}

function orNone(value: string | null, format: (value: string) => string) {
  return value === null || isZero(value) ? <Unknown meaning="None" /> : format(value);
}
