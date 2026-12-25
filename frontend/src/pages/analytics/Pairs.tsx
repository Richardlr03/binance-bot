import type { PairResult } from "../../api/analytics";
import { formatMoney, isZero } from "../../lib/money";
import { Pane } from "../../shell/Frame";
import { Change } from "../../ui/Amount";
import { Unknown } from "../../ui/Sum";
import { type Column, Line, Table } from "../../ui/Table";
import { WinRate } from "./WinRate";

/** Not everything that changes your profit is a trade in a pair. */
const OTHERS: Record<Exclude<PairResult["source"], "pair">, string> = {
  convert: "Converts",
  "other exchange": "Other exchanges",
  fees: "Coins paid as fees",
  rewards: "Interest taken back",
};

const COLUMNS: Column<PairResult>[] = [
  { name: "Pair", show: nameOf },
  { name: "Trades", show: (row) => <Count of={row} /> },
  { name: "Volume", show: ({ volume }) => <Amount value={volume} /> },
  { name: "Fees", show: ({ fees }) => <Amount value={fees} /> },
  { name: "Realised P&L", show: ({ realised }) => <Change value={realised} /> },
  { name: "Win rate", show: (row) => <WinRate of={row} /> },
];

export function Pairs({ pairs }: { pairs: PairResult[] }) {
  const hasOthers = pairs.some(({ source }) => source === "other exchange");
  const hasFees = pairs.some(({ source }) => source === "fees");
  return (
    <Pane aria-labelledby="by-pair">
      <h2 id="by-pair" className="pb-2 font-semibold">
        Profit by trading pair
      </h2>
      {pairs.length === 0 ? (
        <p className="text-muted">You did not trade in this period.</p>
      ) : (
        <Table
          columns={COLUMNS}
          rows={pairs}
          keyOf={nameOf}
          narrow={(row) => (
            <>
              <Line
                left={<span className="font-medium">{nameOf(row)}</span>}
                right={<Change value={row.realised} />}
              />
              {row.trades > 0 ? (
                <p className="text-small text-muted">
                  {row.trades === 1 ? "1 trade" : `${row.trades.toLocaleString("en-US")} trades`},
                  volume {formatMoney(row.volume)}, fees {formatMoney(row.fees)}
                </p>
              ) : null}
            </>
          )}
        />
      )}
      {hasOthers || hasFees ? (
        <p className="max-w-prose pt-3 text-small text-muted">
          {hasFees
            ? "Paying a fee with a coin such as BNB sells that coin, at a gain or a loss. "
            : ""}
          {hasOthers
            ? "Other exchanges are P2P trades, card purchases and small balances turned into BNB."
            : ""}
        </p>
      ) : null}
    </Pane>
  );
}

function nameOf({ source, symbol }: PairResult): string {
  return source === "pair" ? (symbol ?? "") : OTHERS[source];
}

function Count({ of: { trades } }: { of: PairResult }) {
  return trades === 0 ? <Unknown meaning="None" /> : trades.toLocaleString("en-US");
}

function Amount({ value }: { value: string }) {
  return isZero(value) ? <Unknown meaning="None" /> : formatMoney(value);
}
