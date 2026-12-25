import type { OpenPosition } from "../../api/bot";
import { formatMoment } from "../../lib/dates";
import { addAll, divide, formatMoney, formatPrice, formatQuantity, isZero } from "../../lib/money";
import { Pane } from "../../shell/Frame";
import { Change, ChangePercent } from "../../ui/Amount";
import { Unknown } from "../../ui/Sum";
import { type Column, Line, Table } from "../../ui/Table";
import { RunLink } from "../bot/Last";
import { countOpen, PROTECTIONS } from "../bot/words";
import { Side } from "./Side";

const COLUMNS: Column<OpenPosition>[] = [
  { name: "Position", show: (position) => <Name of={position} /> },
  { name: "Amount", show: amountOf },
  { name: "Entry price", show: ({ entry_price: price }) => formatPrice(price) },
  { name: "Price now", show: ({ price }) => (price ? formatPrice(price) : <Unknown />) },
  { name: "Worth now", show: ({ value }) => (value ? formatMoney(value) : <Unknown />) },
  { name: "Unrealised P&L", show: (position) => <Result of={position} /> },
  { name: "Stop-loss", show: ({ stop_loss: price }) => <Exit price={price} /> },
  { name: "Take-profit", show: ({ take_profit: price }) => <Exit price={price} /> },
];

/** Every long and every short on its own. A short never closes a long. */
export function Open({ positions }: { positions: OpenPosition[] }) {
  const together = unrealisedOf(positions);
  return (
    <Pane aria-labelledby="open">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 pb-2">
        <h2 id="open" className="font-semibold">
          {headingOf(positions)}
        </h2>
        {positions.length > 1 && together !== null ? (
          <p className="text-muted">
            <Change value={together} /> USDT unrealised in total
          </p>
        ) : null}
      </div>
      {positions.length === 0 ? (
        <p className="max-w-prose text-muted">
          Every long and every short gets its own row here, with its own result, stop-loss and
          take-profit, also when there are several of one coin.
        </p>
      ) : (
        <>
          <Table
            columns={COLUMNS}
            rows={positions}
            keyOf={({ id }) => id}
            wideFrom="xl"
            narrow={(position) => <OnPhone position={position} />}
          />
          <p className="max-w-prose pt-3 text-small text-muted">
            The unrealised P&L is what closing it at this price would bring. The fee for opening it
            is already taken off, the one for closing it is not.
          </p>
        </>
      )}
    </Pane>
  );
}

/** "1 long and 2 shorts" */
export function headingOf(positions: Pick<OpenPosition, "side">[]): string {
  const longs = positions.filter(({ side }) => side === "long").length;
  return countOpen(longs, positions.length - longs) || "Nothing is open at the moment";
}

/** Null while a price is missing. */
export function unrealisedOf(positions: Pick<OpenPosition, "unrealised">[]): string | null {
  const known = positions.map(({ unrealised }) => unrealised).filter((value) => value !== null);
  return known.length < positions.length ? null : addAll(known);
}

/** "0.5", or "0.2 of 0.5" when a part was closed already. */
export function amountOf({
  remaining,
  quantity,
}: Pick<OpenPosition, "remaining" | "quantity">): string {
  const left = formatQuantity(remaining);
  const all = formatQuantity(quantity);
  return left === all ? all : `${left} of ${all}`;
}

function Name({ of: position }: { of: OpenPosition }) {
  const note = position.protection_note ?? PROTECTIONS[position.protection];
  return (
    <span className="whitespace-normal">
      <Side of={position.side} coin={position.coin} />
      <span className="block text-small font-normal text-muted">
        {position.strategy},{" "}
        <RunLink run={position.run_id}>{formatMoment(position.opened_at)}</RunLink>
      </span>
      {note ? (
        <span className="block max-w-88 text-small font-normal text-attention">{note}</span>
      ) : null}
    </span>
  );
}

function Result({ of: { unrealised, realised, entry } }: { of: OpenPosition }) {
  return (
    <>
      {unrealised === null ? (
        <Unknown />
      ) : (
        <>
          <Change value={unrealised} />
          {isZero(entry) ? null : (
            <span className="block text-small">
              <ChangePercent ratio={divide(unrealised, entry)} />
            </span>
          )}
        </>
      )}
      {isZero(realised) ? null : (
        <span className="block text-small text-muted">
          <Change value={realised} /> from the part that closed
        </span>
      )}
    </>
  );
}

function Exit({ price }: { price: string | null }) {
  return price ? formatPrice(price) : <Unknown meaning="None" />;
}

function OnPhone({ position }: { position: OpenPosition }) {
  const { entry_price: entry, price, value, stop_loss: stop, take_profit: take } = position;
  return (
    <>
      <Line left={<Name of={position} />} right={<Result of={position} />} />
      <div className="pt-1">
        <Line
          isSmall
          left={`Entry ${formatPrice(entry)}`}
          right={price ? `Now ${formatPrice(price)}` : null}
        />
        <Line
          isSmall
          left={amountOf(position)}
          right={value ? `${formatMoney(value)} USDT` : <Unknown />}
        />
        <Line
          isSmall
          left={stop ? `Stop-loss ${formatPrice(stop)}` : "No stop-loss"}
          right={take ? `Take-profit ${formatPrice(take)}` : "No take-profit"}
        />
      </div>
    </>
  );
}
