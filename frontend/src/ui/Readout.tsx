import { formatMoney, formatPercent, formatPrice, formatQuantity } from "../lib/money";
import { Change, ChangePercent } from "./Amount";
import { Unknown } from "./Sum";

const WRITE = {
  amount: (value: string) => formatMoney(value),
  /** A gain or a loss, with its sign and colour. */
  change: (value: string) => formatMoney(value, { signed: true }),
  growth: (value: string) => formatPercent(value, { signed: true }),
  quantity: (value: string) => formatQuantity(value),
  price: formatPrice,
};

export interface Figure {
  name: string;
  /** Null when nobody knows. */
  value: string | null;
  kind: keyof typeof WRITE;
}

/** The figures of the day or period that is pointed at, above its chart. */
export function Readout({ title, figures }: { title: string; figures: Figure[] }) {
  return (
    <dl className="flex flex-wrap gap-x-6 gap-y-0.5 pb-2 text-muted">
      <div>
        <dt className="sr-only">When</dt>
        <dd>{title}</dd>
      </div>
      {figures.map((figure) => (
        <div key={figure.name} className="flex gap-2">
          <dt>{figure.name}</dt>
          <dd className="text-ink">
            <Shown figure={figure} />
          </dd>
        </div>
      ))}
    </dl>
  );
}

function Shown({ figure: { value, kind } }: { figure: Figure }) {
  if (value === null) return <Unknown />;
  if (kind === "change") return <Change value={value} />;
  if (kind === "growth") return <ChangePercent ratio={value} />;
  return WRITE[kind](value);
}

/** The same in words, for people who cannot see the chart. */
export function say(title: string, figures: Figure[]): string {
  const parts = figures.map(
    ({ name, value, kind }) => `${name} ${value === null ? "not known" : WRITE[kind](value)}`,
  );
  return `${title}: ${parts.join(", ")}`;
}
