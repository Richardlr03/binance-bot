import { ChartLine, Table2 } from "lucide-react";
import { type ReactNode, Suspense, useState } from "react";
import { Button } from "./Button";

/** Stands where a line would be that has only one point. */
export const ONE_DAY = <p className="text-muted">A chart needs at least two days.</p>;

interface Props {
  /** What to choose from, on the left above the chart. */
  controls: ReactNode;
  /** What stands between the choices and the chart, such as the figures of one day. */
  readout?: ReactNode;
  chart: ReactNode;
  /** What someone must know to read the chart. */
  chartNote?: string | undefined;
  /** The same figures, in rows. */
  table: ReactNode;
  tableLabel: string;
  tableNote?: string;
  height?: string;
}

/** Everything that a chart shows can also be read as a table. */
export function ChartOrTable({
  controls,
  readout,
  chart,
  chartNote,
  table,
  tableLabel,
  tableNote,
  height = "h-72 xl:h-76",
}: Props) {
  const [isTable, setIsTable] = useState(false);
  const note = isTable ? tableNote : chartNote;
  return (
    <>
      <div className="flex items-center justify-between gap-4">
        {controls}
        <Button className="-mr-1.5 p-1.5" onClick={() => setIsTable(!isTable)}>
          {isTable ? (
            <ChartLine size={18} aria-label="Show as a chart" />
          ) : (
            <Table2 size={18} aria-label="Show as a table" />
          )}
        </Button>
      </div>
      {isTable ? null : readout}
      <div className={`pt-2 ${height}`}>
        {isTable ? (
          // biome-ignore lint/a11y/noNoninteractiveTabindex: a keyboard cannot scroll it otherwise.
          <section className="h-full overflow-auto" aria-label={tableLabel} tabIndex={0}>
            {table}
          </section>
        ) : (
          // The chart library is large, so it loads only when there is something to draw.
          <Suspense fallback={null}>{chart}</Suspense>
        )}
      </div>
      {note ? <p className="max-w-prose pt-2 text-small text-muted">{note}</p> : null}
    </>
  );
}
