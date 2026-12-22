import { directionOf, formatMoney, formatPercent } from "../lib/money";

const COLOURS = { gain: "text-gain", loss: "text-loss", flat: "text-muted" };

/** A gain or loss, with a sign as well as a colour. */
export function Change({ value }: { value: string }) {
  return (
    <span className={COLOURS[directionOf(value)]}>{formatMoney(value, { signed: true })}</span>
  );
}

export function ChangePercent({ ratio }: { ratio: string }) {
  return (
    <span className={COLOURS[directionOf(ratio, 4)]}>{formatPercent(ratio, { signed: true })}</span>
  );
}
