import type { Analytics } from "../../api/analytics";
import { formatDays } from "../../lib/dates";
import { formatMoney, subtract } from "../../lib/money";
import { Pane } from "../../shell/Frame";
import { ChangePercent } from "../../ui/Amount";
import { Row, Sum, Unknown } from "../../ui/Sum";

/** How the value at the start became the value at the end. */
export function InThisPeriod({ data }: { data: Analytics }) {
  const { change, drawdown } = data;
  return (
    <Pane aria-labelledby="in-this-period">
      <div className="flex items-baseline justify-between gap-4 pb-2">
        <h2 id="in-this-period" className="font-semibold">
          In this period
        </h2>
        <p className="text-small text-muted">USDT</p>
      </div>
      <div className="grid gap-x-12 md:grid-cols-2 xl:grid-cols-1">
        <Sum
          startName="Value at the start"
          start={data.value_before}
          parts={[
            { name: "Put in", value: change.put_in, isMoved: true },
            { name: "Taken out", value: subtract("0", change.taken_out), isMoved: true },
            { name: "Realised P&L", value: change.realised },
            { name: "Unrealised P&L", value: change.unrealised },
            { name: "Interest and airdrops", value: change.rewards, isOptional: true },
            { name: "Gains on withdrawn coins", value: change.withdrawn_gains, isOptional: true },
            {
              name: "Withdrawal fees",
              value: subtract("0", change.withdrawal_fees),
              isOptional: true,
            },
          ]}
          endName="Value at the end"
          end={data.days.at(-1)?.portfolio_value ?? "0"}
        />
        <dl className="pt-4 md:pt-0 xl:pt-4">
          <Row name="Growth">
            <ChangePercent ratio={change.growth} />
          </Row>
          <Row name="Largest fall">
            {drawdown ? (
              <>
                <ChangePercent ratio={subtract("0", drawdown.ratio)} />
                <span className="block text-small text-muted">
                  {formatDays(drawdown.high_on, drawdown.low_on)}
                </span>
              </>
            ) : (
              <Unknown meaning="There was none" />
            )}
          </Row>
          <Row name="Trades">{change.trades.toLocaleString("en-US")}</Row>
          <Row name="Traded volume">{formatMoney(data.volume)}</Row>
          <Row name="Fees paid">{formatMoney(change.fees_paid)}</Row>
        </dl>
      </div>
    </Pane>
  );
}
