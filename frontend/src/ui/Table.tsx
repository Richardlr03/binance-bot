import type { ReactNode } from "react";

export interface Column<Row> {
  name: string;
  show: (row: Row) => ReactNode;
  /** Words begin on the left. Figures end on the right, so that their digits line up. */
  isText?: boolean;
  /** Only there from this width of the window on. */
  from?: "sm" | "xl";
}

interface TableProps<Row> {
  /** The first one says what a row is about. */
  columns: Column<Row>[];
  rows: Row[];
  keyOf: (row: Row) => string | number;
  /** The same row on a phone, where a table has no room. Without it the table stays a table. */
  narrow?: (row: Row) => ReactNode;
  /** From this width of the window on, the table has the room that it needs. */
  wideFrom?: "md" | "xl";
}

const FROM = { sm: "hidden sm:table-cell", xl: "hidden xl:table-cell" };
const WIDE = { md: "hidden md:table", xl: "hidden xl:table" };
const NARROW = { md: "md:hidden", xl: "xl:hidden" };

export function Table<Row>({ columns, rows, keyOf, narrow, wideFrom = "md" }: TableProps<Row>) {
  return (
    <>
      <table className={`w-full ${narrow ? WIDE[wideFrom] : ""}`}>
        <thead className="sticky top-0 bg-pane text-small text-muted">
          <tr>
            {columns.map((column, index) => (
              <th key={column.name} scope="col" className={`font-normal ${look(column, index)}`}>
                {column.name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={keyOf(row)} className="border-t border-rule align-top hover:bg-raised/40">
              {columns.map((column, index) =>
                index === 0 ? (
                  <th key={column.name} scope="row" className={`font-medium ${look(column, 0)}`}>
                    {column.show(row)}
                  </th>
                ) : (
                  <td key={column.name} className={look(column, index)}>
                    {column.show(row)}
                  </td>
                ),
              )}
            </tr>
          ))}
        </tbody>
      </table>
      {narrow ? (
        <ul className={NARROW[wideFrom]}>
          {rows.map((row) => (
            <li key={keyOf(row)} className="border-t border-rule py-2.5">
              {narrow(row)}
            </li>
          ))}
        </ul>
      ) : null}
    </>
  );
}

function look<Row>({ isText, from }: Column<Row>, index: number): string {
  const width = from ? FROM[from] : "";
  if (index === 0) return `py-2 text-left whitespace-nowrap ${width}`;
  return isText
    ? `py-2 pl-8 text-left ${width}`
    : `py-2 pl-4 text-right whitespace-nowrap sm:pl-6 ${width}`;
}

/** Something on the left and something on the right. On a phone, a row is two or three of these. */
export function Line({
  left,
  right,
  isSmall = false,
}: {
  left: ReactNode;
  right: ReactNode;
  isSmall?: boolean;
}) {
  return (
    <div className={`flex justify-between gap-4 ${isSmall ? "text-small text-muted" : ""}`}>
      <div className="min-w-0">{left}</div>
      <div className="text-right">{right}</div>
    </div>
  );
}
