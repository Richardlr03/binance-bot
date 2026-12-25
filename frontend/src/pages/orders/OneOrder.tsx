import type { OrderDetail, PositionSide } from "../../api/bot";
import { formatExactly } from "../../lib/dates";
import { formatMoney, formatPrice, formatQuantity, isZero } from "../../lib/money";
import { Change } from "../../ui/Amount";
import { Row } from "../../ui/Sum";
import { type Column, Line, Table } from "../../ui/Table";
import { filled, outcomeOfOrder, STATUSES } from "../bot/words";

type Step = OrderDetail["steps"][number];
type Trade = OrderDetail["trades"][number];

const ENDED_BY = { bot: "By the bot", you: "By you", Binance: "By Binance" };

/** Everything about one order: what was asked for, each step on its way, and how it was filled. */
export function OneOrder({ order, of: side }: { order: OrderDetail; of: PositionSide | null }) {
  const { text, more, needsYou } = outcomeOfOrder(order, { purpose: order.purpose, side });
  return (
    <div className="grid gap-x-8 gap-y-5 xl:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
      <div>
        <p className={needsYou ? "text-attention" : ""}>{text}</p>
        {more ? <p className="max-w-prose text-muted">{more}</p> : null}
        <dl className="pt-2">
          <Row name="Amount">{filled(order)}</Row>
          {order.stop_price ? (
            <Row name={order.side === "buy" ? "Buys at or above" : "Sells at or below"}>
              {formatPrice(order.stop_price)}
            </Row>
          ) : null}
          {order.limit_price ? (
            <Row name={order.side === "buy" ? "Highest price" : "Lowest price"}>
              {formatPrice(order.limit_price)}
            </Row>
          ) : null}
          {order.average_price ? (
            <Row name="Average price">{formatPrice(order.average_price)}</Row>
          ) : null}
          {isZero(order.value) ? null : (
            <>
              <Row name="Worth">{formatMoney(order.value)} USDT</Row>
              <Row name="Fees">{formatMoney(order.fees, { decimals: 4 })} USDT</Row>
            </>
          )}
          {order.result === null ? null : (
            <Row name="Result, after fees">
              <Change value={order.result} />
            </Row>
          )}
          {order.balance_before === null ? null : (
            <Row name="Your USDT before">{formatMoney(order.balance_before)}</Row>
          )}
          {order.balance_after === null ? null : (
            <Row name="Your USDT after">{formatMoney(order.balance_after)}</Row>
          )}
          {order.ended_by ? <Row name="Ended">{ENDED_BY[order.ended_by]}</Row> : null}
          <Row name="Number on Binance">{order.binance_order_id ?? "None"}</Row>
          <Row name="Number from the bot">
            <span className="break-all">{order.client_order_id}</span>
          </Row>
        </dl>
      </div>
      <div className="grid content-start gap-5">
        <Steps steps={order.steps} />
        {order.trades.length > 0 ? <Trades trades={order.trades} /> : null}
      </div>
    </div>
  );
}

function Steps({ steps }: { steps: Step[] }) {
  return (
    <div>
      <h4 className="pb-1 text-small text-muted">Step by step</h4>
      <ol>
        {steps.map((step) => (
          <li
            key={`${step.at} ${step.status}`}
            className="grid grid-cols-[8.5rem_minmax(0,1fr)] gap-4 border-t border-rule py-1.5"
          >
            <span className="text-muted">{formatExactly(step.at)}</span>
            <span>
              {STATUSES[step.status]}
              {step.note ? <span className="block text-small text-muted">{step.note}</span> : null}
            </span>
          </li>
        ))}
      </ol>
    </div>
  );
}

const TRADES: Column<Trade>[] = [
  { name: "Time", show: ({ at }) => <span className="font-normal">{formatExactly(at)}</span> },
  { name: "Price", show: ({ price }) => formatPrice(price) },
  { name: "Amount", show: ({ quantity }) => formatQuantity(quantity) },
  { name: "Worth", show: ({ value }) => formatMoney(value) },
  { name: "Fee", show: feeOf },
];

function feeOf({ fee, fee_asset: coin }: Trade): string {
  return `${formatQuantity(fee)} ${coin}`;
}

function Trades({ trades }: { trades: Trade[] }) {
  return (
    <div>
      <h4 className="pb-1 text-small text-muted">
        {trades.length === 1 ? "Filled in one trade" : `Filled in ${trades.length} trades`}
      </h4>
      <Table
        columns={TRADES}
        rows={trades}
        keyOf={({ number }) => number}
        narrow={(trade) => (
          <>
            <Line
              left={`${formatQuantity(trade.quantity)} at ${formatPrice(trade.price)}`}
              right={formatMoney(trade.value)}
            />
            <Line isSmall left={formatExactly(trade.at)} right={`Fee ${feeOf(trade)}`} />
          </>
        )}
      />
    </div>
  );
}
