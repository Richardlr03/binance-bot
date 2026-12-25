import type { Analytics } from "../../api/analytics";
import { formatDuration } from "../../lib/dates";
import { formatMoney, formatPercent } from "../../lib/money";
import { Pane } from "../../shell/Frame";
import { Change } from "../../ui/Amount";
import { Row, Unknown } from "../../ui/Sum";

const NONE = "There were none";

export function ClosedTrades({ data: { trades, trades_left_out: leftOut } }: { data: Analytics }) {
  return (
    <Pane aria-labelledby="closed-trades">
      <h2 id="closed-trades" className="pb-2 font-semibold">
        Closed trades
      </h2>
      <dl>
        <Row name="Trades with a profit or a loss">{trades.closed.toLocaleString("en-US")}</Row>
        <Row name="Win rate">
          {trades.win_rate === null ? (
            <Unknown meaning={NONE} />
          ) : (
            <>
              {formatPercent(trades.win_rate, { decimals: 1 })}
              <span className="block text-small text-muted">
                {trades.wins.toLocaleString("en-US")} won, {trades.losses.toLocaleString("en-US")}{" "}
                lost
              </span>
            </>
          )}
        </Row>
        <Row name="Average win">
          {trades.average_win === null ? (
            <Unknown meaning={NONE} />
          ) : (
            <Change value={trades.average_win} />
          )}
        </Row>
        <Row name="Average loss">
          {trades.average_loss === null ? (
            <Unknown meaning={NONE} />
          ) : (
            <Change value={trades.average_loss} />
          )}
        </Row>
        <Row name="Profit factor">
          {trades.profit_factor === null ? (
            <Unknown meaning="Nothing was lost" />
          ) : (
            formatMoney(trades.profit_factor)
          )}
        </Row>
        <Row name="Held on average">
          {trades.average_holding_seconds === null ? (
            <Unknown meaning={NONE} />
          ) : (
            formatDuration(trades.average_holding_seconds)
          )}
        </Row>
      </dl>
      <p className="max-w-prose pt-3 text-small text-muted">
        The profit factor is what the winners brought for each USDT that the losers cost. When you
        sell coins yourself, the oldest count as sold first. A trade of the bot counts for the
        position that it closes.
        {leftOut > 0 ? ` ${explainLeftOut(leftOut)}` : ""}
      </p>
    </Pane>
  );
}

function explainLeftOut(count: number): string {
  return count === 1
    ? "One more sale is left out, because your history does not show what its coins had cost."
    : `${count.toLocaleString("en-US")} more sales are left out, because your history does not show what their coins had cost.`;
}
