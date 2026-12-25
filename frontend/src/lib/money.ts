// Amounts arrive from the server as text and stay exact. They only become rounded text here.
import { Decimal } from "decimal.js";

const Exact = Decimal.clone({ precision: 60, rounding: Decimal.ROUND_HALF_UP });

const MINUS = "\u2212";

export type Direction = "gain" | "loss" | "flat";

interface MoneyOptions {
  decimals?: number;
  /** Puts a plus in front of gains, so the sign never depends on colour alone. */
  signed?: boolean;
}

export function formatMoney(value: string, { decimals = 2, signed = false }: MoneyOptions = {}) {
  const rounded = new Exact(value).toDecimalPlaces(decimals);
  const text = groupThousands(rounded.abs().toFixed(decimals));
  if (rounded.isZero()) return text;
  if (rounded.isNegative()) return MINUS + text;
  return signed ? `+${text}` : text;
}

/** Shows every digit that matters, because rounding an amount of a coin could hide some of it. */
export function formatQuantity(value: string, minDecimals = 0): string {
  const exact = new Exact(value);
  const text = groupThousands(exact.abs().toFixed(Math.max(exact.decimalPlaces(), minDecimals)));
  return exact.isNegative() && !exact.isZero() ? MINUS + text : text;
}

/** Rounded to cents, but what would round to nothing keeps its first two digits. */
export function formatUsdt(value: string): string {
  const exact = new Exact(value);
  if (exact.isZero() || !exact.toDecimalPlaces(2).isZero()) return formatMoney(value);
  return formatQuantity(exact.toSignificantDigits(2).toFixed());
}

/** With six digits, because 5,000 coins at 1.00102 are not worth the same as at 1.00. */
export function formatPrice(value: string): string {
  const exact = new Exact(value);
  const beforePoint = exact.e + 1;
  return formatQuantity(exact.toDecimalPlaces(Math.max(2, 6 - beforePoint)).toFixed(), 2);
}

export function formatPercent(ratio: string, options: MoneyOptions = {}): string {
  return `${formatMoney(new Exact(ratio).times(100).toFixed(), options)}%`;
}

/** For the axis of a chart, where an ordinary number is exact enough. */
export function formatAxis(value: number): string {
  return value.toLocaleString("en-US").replace("-", MINUS);
}

export function formatAxisPercent(ratio: number): string {
  return `${formatAxis(ratio * 100)}%`;
}

/** Judged on the rounded figure, so a shown "0.00" is never green or red. */
export function directionOf(value: string, decimals = 2): Direction {
  const rounded = new Exact(value).toDecimalPlaces(decimals);
  if (rounded.isZero()) return "flat";
  return rounded.isNegative() ? "loss" : "gain";
}

export function addAll(values: string[]): string {
  return values.reduce((sum, value) => sum.plus(value), new Exact(0)).toFixed();
}

export function subtract(value: string, other: string): string {
  return new Exact(value).minus(other).toFixed();
}

export function divide(value: string, by: string): string {
  return new Exact(value).div(by).toFixed();
}

export function isZero(value: string): boolean {
  return new Exact(value).isZero();
}

export function isLess(value: string, limit: string): boolean {
  return new Exact(value).lessThan(limit);
}

/**
 * Rounds figures that are shown above their total, so that the shown figures add up exactly.
 * Rounding each one alone can leave the total a cent out. Every result is still within one cent.
 */
export function roundToAddUp(parts: string[], decimals = 2): string[] {
  const unit = new Exact(10).pow(-decimals);
  const inUnits = parts.map((part) => new Exact(part).div(unit));
  const rounded = inUnits.map((part) => part.floor());
  const total = new Exact(addAll(parts)).toDecimalPlaces(decimals).div(unit);
  const missing = total.minus(addAll(rounded.map((part) => part.toFixed()))).toNumber();
  const closestToRoundingUp = inUnits
    .map((part, index) => ({ index, left: part.minus(part.floor()) }))
    .sort((a, b) => b.left.comparedTo(a.left))
    .slice(0, missing);
  const roundUp = new Set(closestToRoundingUp.map(({ index }) => index));
  return rounded.map((part, index) =>
    part
      .plus(roundUp.has(index) ? 1 : 0)
      .times(unit)
      .toFixed(decimals),
  );
}

function groupThousands(plain: string): string {
  const [whole = "", fraction] = plain.split(".");
  const grouped = whole.replace(/\B(?=(\d{3})+$)/g, ",");
  return fraction === undefined ? grouped : `${grouped}.${fraction}`;
}
