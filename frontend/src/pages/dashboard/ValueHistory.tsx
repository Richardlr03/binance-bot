import { ChartLine, Table2 } from "lucide-react";
import { useMemo, useState } from "react";
import type { DaySummary } from "../../api/dashboard";
import { formatDay, toTimestamp } from "../../lib/dates";
import { formatMoney, subtract } from "../../lib/money";
import { Change } from "../../ui/Amount";
import { Button } from "../../ui/Button";
import { ValueChart } from "./ValueChart";

const RANGES = [
  { name: "1W", label: "One week", days: 7 },
  { name: "1M", label: "One month", days: 30 },
  { name: "3M", label: "Three months", days: 91 },
  { name: "1Y", label: "One year", days: 365 },
  { name: "All", label: "Everything", days: Number.POSITIVE_INFINITY },
];
const DAY = 24 * 60 * 60 * 1000;

interface Props {
  days: DaySummary[];
  picked: DaySummary | null;
  onPick: (day: DaySummary | null) => void;
}

/** The value over time, as a chart or as a table with the same figures. */
export default function ValueHistory({ days, picked, onPick }: Props) {
  const [range, setRange] = useState("1Y");
  const [isTable, setIsTable] = useState(false);
  const visible = useMemo(() => within(days, range), [days, range]);
  return (
    <>
      <div className="-mx-2.5 flex items-center gap-0.5 pt-4 text-small">
        {RANGES.map(({ name, label }) => (
          <Button
            key={name}
            aria-label={label}
            aria-pressed={name === range}
            onClick={() => setRange(name)}
          >
            {name}
          </Button>
        ))}
        <Button className="ml-auto p-1.5" onClick={() => setIsTable(!isTable)}>
          {isTable ? (
            <ChartLine size={18} aria-label="Show as a chart" />
          ) : (
            <Table2 size={18} aria-label="Show as a table" />
          )}
        </Button>
      </div>
      {isTable ? null : (
        <ul className="flex gap-5 pt-2 text-small text-muted sm:hidden">
          <li className="flex items-center gap-2">
            <span className="h-0.5 w-4 bg-accent" />
            Value
          </li>
          <li className="flex items-center gap-2">
            <span className="h-0.5 w-4 bg-muted" />
            Net invested
          </li>
        </ul>
      )}
      <div className="h-72 pt-2 xl:h-76">
        {isTable ? (
          <DayTable days={visible} />
        ) : (
          <ValueChart days={visible} picked={picked} onPick={onPick} />
        )}
      </div>
    </>
  );
}

export function within(days: DaySummary[], range: string): DaySummary[] {
  const last = days.at(-1);
  const length = RANGES.find(({ name }) => name === range)?.days ?? Number.POSITIVE_INFINITY;
  if (!last) return days;
  const start = toTimestamp(last.day) - length * DAY;
  return days.filter((day) => toTimestamp(day.day) >= start);
}

// A phone has no room for this column. Value minus profit gives the same figure.
const ROOMY = "hidden sm:table-cell";

function DayTable({ days }: { days: DaySummary[] }) {
  return (
    // biome-ignore lint/a11y/noNoninteractiveTabindex: a keyboard has no other way to scroll it.
    <section className="h-full overflow-y-auto" aria-label="Portfolio value by day" tabIndex={0}>
      <table className="w-full">
        <thead className="sticky top-0 bg-pane text-small text-muted">
          <tr>
            <th className="py-1.5 text-left font-normal">Day</th>
            <th className={`py-1.5 pl-4 text-right font-normal ${ROOMY}`}>Net invested</th>
            <th className="py-1.5 pl-4 text-right font-normal">Profit</th>
            <th className="py-1.5 pr-3 pl-4 text-right font-normal">Value</th>
          </tr>
        </thead>
        <tbody>
          {days.toReversed().map((day) => (
            <tr key={day.day} className="border-t border-rule">
              <td className="py-1.5 whitespace-nowrap">{formatDay(day.day)}</td>
              <td className={`py-1.5 pl-4 text-right ${ROOMY}`}>{formatMoney(day.net_invested)}</td>
              <td className="py-1.5 pl-4 text-right">
                <Change value={subtract(day.portfolio_value, day.net_invested)} />
              </td>
              <td className="py-1.5 pr-3 pl-4 text-right">{formatMoney(day.portfolio_value)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
