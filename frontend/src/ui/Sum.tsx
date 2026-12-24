import type { ReactNode } from "react";
import { addAll, directionOf, formatMoney, isZero, roundToAddUp, subtract } from "../lib/money";
import { Change } from "./Amount";

export interface Part {
  name: string;
  value: string;
  /** Hidden while it is zero, because most accounts never need it. */
  isOptional?: boolean;
  /** Money that came in or went out. It is no gain or loss, so it has no colour. */
  isMoved?: boolean;
}

interface SumProps {
  /** Null while nothing is known. Then the names are shown without any figures. */
  start: string | null;
  startName: string;
  parts: Part[];
  end: string;
  endName: string;
}

/** Goes from one amount to another, line by line. What is missing in between gets its own line. */
export function Sum({ start, startName, parts, end, endName }: SumProps) {
  const isKnown = start !== null;
  const unexplained = subtract(end, addAll([start ?? "0", ...parts.map((part) => part.value)]));
  // The server rounds every amount to 8 decimals, so a tiny rest only comes from rounding.
  const isExplained = directionOf(unexplained) === "flat";
  const [first = "0", ...shown] = roundToAddUp([
    isExplained ? addAll([start ?? "0", unexplained]) : (start ?? "0"),
    ...parts.map((part) => part.value),
    ...(isExplained ? [] : [unexplained]),
  ]);
  return (
    <dl>
      <Row name={startName}>{isKnown ? formatMoney(first) : <Unknown />}</Row>
      {parts.map((part, index) =>
        part.isOptional && isZero(part.value) ? null : (
          <Row key={part.name} name={part.name}>
            {!isKnown ? (
              <Unknown />
            ) : part.isMoved ? (
              formatMoney(shown[index] ?? "0", { signed: true })
            ) : (
              <Change value={shown[index] ?? "0"} />
            )}
          </Row>
        ),
      )}
      {isExplained ? null : (
        <Row name={<span className="text-attention">Not explained</span>}>
          {formatMoney(shown.at(-1) ?? "0", { signed: true })}
        </Row>
      )}
      {/* A line above and two below is how accountants mark a final total. */}
      <div className="mt-1.5 flex justify-between gap-4 border-t border-t-muted border-b-3 border-b-muted py-2 font-semibold [border-bottom-style:double]">
        <dt>{endName}</dt>
        <dd>{isKnown ? formatMoney(end) : <Unknown />}</dd>
      </div>
    </dl>
  );
}

export function Row({ name, children }: { name: ReactNode; children: ReactNode }) {
  return (
    <div className="flex justify-between gap-4 py-1.5">
      <dt className="text-muted">{name}</dt>
      <dd className="text-right">{children}</dd>
    </div>
  );
}

export function Unknown({ meaning = "Not known yet" }: { meaning?: string }) {
  return (
    <span className="text-muted">
      <span aria-hidden="true">–</span>
      <span className="sr-only">{meaning}</span>
    </span>
  );
}
