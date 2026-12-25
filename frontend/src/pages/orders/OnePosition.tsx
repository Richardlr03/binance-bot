import { useId } from "react";
import type { Close, PositionDetail, PositionSide } from "../../api/bot";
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

/** What the two amounts of a position are. A long is bought first, a short is sold first. */
const AMOUNTS = {
  long: { entry: "Cost, with the fee", in: "Cost", out: "Sold for" },
  short: { entry: "Sold for, after the fee", in: "Sold for", out: "Bought back for" },
};

/** The position that a signal opened or closed, and how each part of it was closed. */
export function OnePosition({
  position,
  closes,
  isOpenedHere,
}: {
  position: PositionDetail;
  closes: Close[];
  /** By this signal. Then these are all its closes, and otherwise only those of the signal. */
  isOpenedHere: boolean;
}) {
  const id = useId();
  const { side, opened_by: run, stop_loss: stop, take_profit: take } = position;
  const note = position.protection_note ?? PROTECTIONS[position.protection];
  return (
    <Pane aria-labelledby={id}>
      <h2 id={id} className="pb-2 font-semibold">
        {isOpenedHere ? `What became of the ${side}` : `The ${side} that it was about`}
      </h2>
      <p>{stateOf(position)}</p>
      {note && !position.closed_at ? <Attention>{note}</Attention> : null}
      <div className="grid gap-x-8 gap-y-5 xl:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
        <dl className="pt-2">
          <Row name="Number">{position.id}</Row>
          <Row name="Opened">
            {isOpenedHere || run === null ? (
              formatMoment(position.opened_at)
            ) : (
              <RunLink run={run}>{formatMoment(position.opened_at)}</RunLink>
            )}
          </Row>
          <Row name="Amount">{formatQuantity(position.quantity)}</Row>
          <Row name="Still open">{formatQuantity(position.remaining)}</Row>
          <Row name="Entry price">{formatPrice(position.entry_price)}</Row>
          <Row name={AMOUNTS[side].entry}>{formatMoney(position.entry)} USDT</Row>
          <Row name="Stop-loss">{stop ? formatPrice(stop) : "None"}</Row>
          <Row name="Take-profit">{take ? formatPrice(take) : "None"}</Row>
          <Row name="Fees so far">{formatMoney(position.fees, { decimals: 4 })} USDT</Row>
          <Row name={position.closed_at ? "Result, after fees" : "Result so far, after fees"}>
            <Change value={position.result} />
          </Row>
        </dl>
        {closes.length > 0 ? <Closes closes={closes} side={side} /> : null}
      </div>
    </Pane>
  );
}

function Closes({ closes, side }: { closes: Close[]; side: PositionSide }) {
  const names = AMOUNTS[side];
  const columns: Column<Close>[] = [
    { name: "Closed by", show: (close) => <By close={close} /> },
    { name: "Amount", show: ({ quantity }) => formatQuantity(quantity) },
    { name: names.in, show: ({ entry }) => formatMoney(entry) },
    { name: names.out, show: ({ exit }) => formatMoney(exit) },
    { name: "Fee", show: ({ fee }) => formatMoney(fee, { decimals: 4 }) },
    { name: "Result", show: ({ result }) => <Change value={result} /> },
  ];
  return (
    <div className="pt-3">
      <Table
        columns={columns}
        rows={closes}
        keyOf={({ closed_at: at, kind, quantity, entry }) => `${at} ${kind} ${quantity} ${entry}`}
        narrow={(close) => (
          <>
            <Line left={<By close={close} />} right={<Change value={close.result} />} />
            <Line
              isSmall
              left={`${names.in} ${formatMoney(close.entry)}`}
              right={`${names.out} ${formatMoney(close.exit)}`}
            />
          </>
        )}
      />
    </div>
  );
}

function By({ close: { kind, closed_at: at, closed_by: run } }: { close: Close }) {
  const when = formatMoment(at);
  return (
    <span className="font-normal whitespace-normal">
      {CLOSES[kind]}
      <span className="block text-small text-muted">
        {run === null ? when : <RunLink run={run}>{when}</RunLink>}
      </span>
    </span>
  );
}
