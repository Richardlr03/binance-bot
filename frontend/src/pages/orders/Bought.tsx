import type { Close, RunDetail } from "../../api/bot";
import { formatMoment } from "../../lib/dates";
import { formatMoney, formatPrice, formatQuantity } from "../../lib/money";
import { Pane } from "../../shell/Frame";
import { Change } from "../../ui/Amount";
import { Attention } from "../../ui/Notice";
import { Row } from "../../ui/Sum";
import { type Column, Line, Table } from "../../ui/Table";
import { RunLink } from "../bot/Last";
import { CLOSES, PROTECTIONS } from "../bot/words";
import { stateOf } from "./outcome";

/** What was bought, and what became of it since. */
export function Bought({ run }: { run: RunDetail & { buy: NonNullable<RunDetail["buy"]> } }) {
  const { buy, closes } = run;
  const note = buy.protection_note ?? PROTECTIONS[buy.protection];
  return (
    <Pane aria-labelledby="bought">
      <h2 id="bought" className="pb-2 font-semibold">
        What became of the buy
      </h2>
      <p>{stateOf(buy)}</p>
      {note && !buy.closed_at ? <Attention>{note}</Attention> : null}
      <div className="grid gap-x-8 gap-y-5 xl:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
        <dl className="pt-2">
          <Row name="Arrived">{formatQuantity(buy.quantity)}</Row>
          <Row name="Still there">{formatQuantity(buy.remaining)}</Row>
          <Row name="Price per coin">{formatPrice(buy.price)}</Row>
          <Row name="Cost, with the fee">{formatMoney(buy.cost)} USDT</Row>
          <Row name="Stop-loss">{buy.stop_loss ? formatPrice(buy.stop_loss) : "None"}</Row>
          <Row name="Take-profit">{buy.take_profit ? formatPrice(buy.take_profit) : "None"}</Row>
          <Row name="Result so far, after fees">
            <Change value={buy.result} />
          </Row>
        </dl>
        {closes.length > 0 ? <Closes closes={closes} from="buy" /> : null}
      </div>
    </Pane>
  );
}

/** Which buys a sale closed. */
export function Sold({ closes }: { closes: Close[] }) {
  return (
    <Pane aria-labelledby="sold">
      <h2 id="sold" className="pb-2 font-semibold">
        The buys that it closed
      </h2>
      <Closes closes={closes} from="sale" />
    </Pane>
  );
}

function Closes({ closes, from }: { closes: Close[]; from: "buy" | "sale" }) {
  const columns: Column<Close>[] = [
    { name: from === "buy" ? "How it was closed" : "Buy", show: (close) => name(close, from) },
    { name: "Amount", show: ({ quantity }) => formatQuantity(quantity) },
    { name: "Cost", show: ({ cost }) => formatMoney(cost) },
    { name: "Sold for", show: ({ proceeds }) => formatMoney(proceeds) },
    { name: "Fee", show: ({ fee }) => formatMoney(fee, { decimals: 4 }) },
    { name: "Result", show: ({ result }) => <Change value={result} /> },
  ];
  return (
    <div className="pt-3">
      <Table
        columns={columns}
        rows={closes}
        keyOf={({ closed_at: at, kind, bought_by: run, quantity }) =>
          `${at} ${kind} ${run} ${quantity}`
        }
        narrow={(close) => (
          <>
            <Line left={name(close, from)} right={<Change value={close.result} />} />
            <Line
              isSmall
              left={`${formatQuantity(close.quantity)} for ${formatMoney(close.proceeds)}`}
              right={`Cost ${formatMoney(close.cost)}`}
            />
          </>
        )}
      />
    </div>
  );
}

function name(close: Close, from: "buy" | "sale") {
  const when = formatMoment(close.closed_at);
  if (from === "sale") {
    return <RunLink run={close.bought_by}>{`Buy number ${close.bought_by}`}</RunLink>;
  }
  return (
    <span className="font-normal whitespace-normal">
      {CLOSES[close.kind]}
      <span className="block text-small text-muted">
        {close.sold_by === null ? when : <RunLink run={close.sold_by}>{when}</RunLink>}
      </span>
    </span>
  );
}
