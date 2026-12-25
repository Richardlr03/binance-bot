import type { DaySummary } from "../../api/dashboard";
import { formatDay } from "../../lib/dates";
import { formatMoney, subtract } from "../../lib/money";
import { Pane } from "../../shell/Frame";
import { Row, Sum, Unknown } from "../../ui/Sum";

/** Shows how the money put in and each kind of profit add up to the portfolio value. */
export function Statement({ day, isToday }: { day: DaySummary | null; isToday: boolean }) {
  return (
    <Pane aria-labelledby="statement">
      <div className="flex items-baseline justify-between gap-4 pb-2">
        <h2 id="statement" className="font-semibold">
          How it adds up
        </h2>
        <p className="text-small text-muted">{day && !isToday ? formatDay(day.day) : "USDT"}</p>
      </div>
      <div className="grid gap-x-12 md:grid-cols-2 xl:grid-cols-1">
        <Sum
          startName="Net invested"
          start={day?.net_invested ?? null}
          parts={[
            { name: "Realised P&L", value: day?.realised ?? "0" },
            { name: "Unrealised P&L", value: day?.unrealised ?? "0" },
            { name: "Interest and airdrops", value: day?.rewards ?? "0", isOptional: true },
            {
              name: "Gains on withdrawn coins",
              value: day?.withdrawn_gains ?? "0",
              isOptional: true,
            },
            {
              name: "Withdrawal fees",
              value: subtract("0", day?.withdrawal_fees ?? "0"),
              isOptional: true,
            },
          ]}
          endName="Portfolio value"
          end={day?.portfolio_value ?? "0"}
        />
        <dl className="pt-4 md:pt-0 xl:pt-4">
          <Row name="Trades">{day ? day.trades.toLocaleString("en-US") : <Unknown />}</Row>
          <Row name="Fees paid">{day ? formatMoney(day.fees_paid) : <Unknown />}</Row>
        </dl>
      </div>
    </Pane>
  );
}
