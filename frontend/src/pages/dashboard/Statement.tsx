import type { DaySummary } from "../../api/dashboard";
import { formatDay } from "../../lib/dates";
import { addAll, formatMoney, isZero, roundToAddUp, subtract } from "../../lib/money";
import { Pane } from "../../shell/Frame";
import { Change } from "../../ui/Amount";

interface Line {
  name: string;
  value: string;
  /** Hidden while it is zero, because most accounts never need it. */
  optional?: boolean;
}

/** Shows how the money put in and each kind of profit add up to the portfolio value. */
export function Statement({ day, isToday }: { day: DaySummary | null; isToday: boolean }) {
  const invested = day?.net_invested ?? "0";
  const lines: Line[] = [
    { name: "Realised P&L", value: day?.realised ?? "0" },
    { name: "Unrealised P&L", value: day?.unrealised ?? "0" },
    { name: "Rewards", value: day?.rewards ?? "0" },
    { name: "Gains on withdrawn coins", value: day?.withdrawn_gains ?? "0", optional: true },
    { name: "Withdrawal fees", value: subtract("0", day?.withdrawal_fees ?? "0"), optional: true },
  ];
  const explained = addAll([invested, ...lines.map((line) => line.value)]);
  const unexplained = subtract(day?.portfolio_value ?? "0", explained);
  const [shownInvested = "0", ...shownValues] = roundToAddUp([
    invested,
    ...lines.map((line) => line.value),
    unexplained,
  ]);

  return (
    <Pane aria-labelledby="statement">
      <div className="flex items-baseline justify-between gap-4 pb-2">
        <h2 id="statement" className="font-semibold">
          How it adds up
        </h2>
        <p className="text-small text-muted">{day && !isToday ? formatDay(day.day) : "USDT"}</p>
      </div>
      <div className="grid gap-x-12 md:grid-cols-2 xl:grid-cols-1">
        <dl>
          <Row name="Net invested">{day ? formatMoney(shownInvested) : <Missing />}</Row>
          {lines.map((line, index) =>
            line.optional && isZero(line.value) ? null : (
              <Row key={line.name} name={line.name}>
                {day ? <Change value={shownValues[index] ?? "0"} /> : <Missing />}
              </Row>
            ),
          )}
          {isZero(unexplained) ? null : (
            <Row name={<span className="text-attention">Not explained</span>}>
              {formatMoney(shownValues.at(-1) ?? "0", { signed: true })}
            </Row>
          )}
          {/* A line above and two below is how accountants mark a final total. */}
          <div className="mt-1.5 flex justify-between gap-4 border-t border-t-muted border-b-3 border-b-muted py-2 font-semibold [border-bottom-style:double]">
            <dt>Portfolio value</dt>
            <dd>{day ? formatMoney(day.portfolio_value) : <Missing />}</dd>
          </div>
        </dl>
        <dl className="pt-4 md:pt-0 xl:pt-4">
          <Row name="Trades">{day ? day.trades.toLocaleString("en-US") : <Missing />}</Row>
          <Row name="Fees paid">{day ? formatMoney(day.fees_paid) : <Missing />}</Row>
        </dl>
      </div>
    </Pane>
  );
}

function Row({ name, children }: { name: React.ReactNode; children: React.ReactNode }) {
  return (
    <div className="flex justify-between gap-4 py-1.5">
      <dt className="text-muted">{name}</dt>
      <dd>{children}</dd>
    </div>
  );
}

function Missing() {
  return (
    <span className="text-muted">
      <span aria-hidden="true">–</span>
      <span className="sr-only">Not known yet</span>
    </span>
  );
}
