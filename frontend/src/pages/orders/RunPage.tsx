import { useSuspenseQuery } from "@tanstack/react-query";
import { Link, useParams } from "@tanstack/react-router";
import type { ReactNode } from "react";
import { type RunDetail, runQuery } from "../../api/bot";
import { type SettingField, strategiesQuery } from "../../api/strategies";
import { formatExactly, formatMoment } from "../../lib/dates";
import { formatMoney, formatPercent, formatPrice, formatQuantity } from "../../lib/money";
import { Page, Pane } from "../../shell/Frame";
import { Change } from "../../ui/Amount";
import { Attention } from "../../ui/Notice";
import { Row } from "../../ui/Sum";
import { every, outcomeOfOrder, PURPOSES, SIGNALS } from "../bot/words";
import { labelOf, written } from "../strategies/values";
import { Bought, Sold } from "./Bought";
import { Checks } from "./Checks";
import { OneOrder } from "./OneOrder";
import { coinOf, outcomeOf } from "./outcome";

/** One run of a strategy: its signal, every check, the order and what became of it. */
export function RunPage() {
  const { run: id } = useParams({ from: "/signed-in/orders/$run" });
  const { data: run, error } = useSuspenseQuery(runQuery(Number(id)));
  const {
    data: { files },
  } = useSuspenseQuery(strategiesQuery);
  const { buy, decision } = run;
  const fields = files.find(({ name }) => name === run.file)?.fields;
  return (
    <Page
      title={`${run.signal ? SIGNALS[run.signal] : "Failed run,"} ${run.symbol}`}
      note={`${run.strategy}, ${formatMoment(run.scheduled_at)}`}
    >
      {error ? (
        <Pane>
          <Attention>{error.message}</Attention>
        </Pane>
      ) : null}
      <Outcome run={run} />
      <div className="grid gap-px xl:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
        <div className="flex min-w-0 flex-col gap-px">
          <Signal run={run} fields={fields} />
          {decision ? <Market run={run} /> : null}
        </div>
        {decision ? <Checks decision={decision} /> : <Market run={run} />}
      </div>
      {run.order ? (
        <Pane aria-labelledby="order">
          <h2 id="order" className="pb-2 font-semibold">
            The order
          </h2>
          <OneOrder order={run.order} />
        </Pane>
      ) : null}
      {buy ? <Bought run={{ ...run, buy }} /> : null}
      {!buy && run.closes.length > 0 ? <Sold closes={run.closes} /> : null}
      {run.exits.length > 0 ? <Exits run={run} /> : null}
      <Pane className="grow" aria-label="Its place">
        <p className="text-muted">
          Number {run.id}. Everything on this page was saved at that moment, so later changes of the
          strategy or your limits do not change it.
        </p>
      </Pane>
    </Page>
  );
}

function Outcome({ run }: { run: RunDetail }) {
  const { text, more, needsYou, result } = outcomeOf(run);
  return (
    <Pane aria-labelledby="outcome">
      <div className="flex flex-wrap items-baseline justify-between gap-x-8 gap-y-1">
        <h2 id="outcome" className={`text-title font-semibold ${needsYou ? "text-attention" : ""}`}>
          {text}
        </h2>
        {result === null ? null : (
          <p>
            <span className="text-muted">Result, after fees</span> <Change value={result} />
          </p>
        )}
      </div>
      {more ? <p className="max-w-prose break-words whitespace-pre-wrap">{more}</p> : null}
    </Pane>
  );
}

function Signal({ run, fields }: { run: RunDetail; fields: SettingField[] | undefined }) {
  const asked = run.request ?? {};
  const settings = Object.entries(run.parameters);
  return (
    <Pane aria-labelledby="signal" className="last:grow">
      <h2 id="signal" className="pb-2 font-semibold">
        The signal
      </h2>
      <p className="max-w-prose">
        {run.signal ? `${SIGNALS[run.signal]}. ${run.reason}` : "The strategy gave none."}
      </p>
      <dl className="pt-2">
        <Row name="Strategy">
          <Link
            to="/strategies/$strategy"
            params={{ strategy: `${run.strategy_id}` }}
            className="underline decoration-rule underline-offset-4 hover:decoration-ink"
          >
            {run.strategy}
          </Link>
        </Row>
        <Row name="File">
          {run.file}.py, version {run.version} of its settings
        </Row>
        <Row name="Runs">{every(run.run_every)}</Row>
        <Row name="Started">{formatExactly(run.started_at)}</Row>
        {asked.stop_loss ? (
          <Row name="Stop-loss it asked for">{formatPrice(asked.stop_loss)}</Row>
        ) : null}
        {asked.take_profit ? (
          <Row name="Take-profit it asked for">{formatPrice(asked.take_profit)}</Row>
        ) : null}
        {asked.buys ? (
          <Row name="Buys it wanted to sell">
            {asked.buys.length === 1 ? "One of its own" : `${asked.buys.length} of its own`}
          </Row>
        ) : null}
        {asked.fraction ? (
          <Row name="Share it wanted to sell">{formatPercent(asked.fraction)}</Row>
        ) : null}
      </dl>
      <Values title="What it worked out" values={Object.entries(run.indicators ?? {})} />
      <Values
        title="Its settings"
        values={settings.map(([name, value]) => [labelOf(name, fields), value])}
      />
    </Pane>
  );
}

type Named = [string, string | number | boolean | null];

function Values({ title, values }: { title: string; values: Named[] }) {
  if (values.length === 0) return null;
  return (
    <>
      <h3 className="pt-4 pb-1 font-medium">{title}</h3>
      <dl>
        {values.map(([name, value]) => (
          <Row key={name} name={name}>
            {written(value)}
          </Row>
        ))}
      </dl>
    </>
  );
}

function Market({ run: { market, symbol } }: { run: RunDetail }) {
  return (
    <Pane aria-labelledby="market" className="grow">
      <h2 id="market" className="pb-2 font-semibold">
        What it saw
      </h2>
      {market ? (
        <dl>
          <Row name="Highest bid">{formatPrice(market.bid)}</Row>
          <Row name="Lowest ask">{formatPrice(market.ask)}</Row>
          <Row name="Last price">{formatPrice(market.last)}</Row>
          <Row name="Age of these prices">{formatMoney(market.age, { decimals: 1 })} seconds</Row>
          <Candles market={market} />
          <Row name="USDT it could use">{formatMoney(market.cash_available)}</Row>
          <Row name={`${coinOf(symbol)} that it had bought`}>{formatQuantity(market.bought)}</Row>
          <Row name={`${coinOf(symbol)} that no strategy bought`}>
            {formatQuantity(market.already_held)}
          </Row>
          <Row name="Its open buys">{openBuysOf(market)}</Row>
        </dl>
      ) : (
        <p className="text-muted">Nothing, because the run did not get that far.</p>
      )}
    </Pane>
  );
}

type Seen = NonNullable<RunDetail["market"]>;

function Candles({ market: { candles, last_candle: last } }: { market: Seen }): ReactNode {
  return (
    <>
      <Row name="Candles">{candles === 0 ? "None" : candles.toLocaleString("en-US")}</Row>
      {last ? (
        <>
          <Row name="The last one began">{formatMoment(last.open_time)}</Row>
          <Row name="Its open and close">
            {formatPrice(last.open)} and {formatPrice(last.close)}
          </Row>
          <Row name="Its low and high">
            {formatPrice(last.low)} and {formatPrice(last.high)}
          </Row>
        </>
      ) : null}
    </>
  );
}

function openBuysOf({ open_buys: buys }: Seen): ReactNode {
  if (buys.length === 0) return "None";
  return buys.map(({ id, quantity, price }) => (
    <span key={id} className="block">
      {formatQuantity(quantity)} at {formatPrice(price)}
    </span>
  ));
}

function Exits({ run }: { run: RunDetail }) {
  return (
    <Pane aria-labelledby="exits">
      <h2 id="exits" className="pb-2 font-semibold">
        Its other orders
      </h2>
      <ul>
        {run.exits.map((order) => (
          <li key={order.client_order_id} className="border-t border-rule py-3">
            <details>
              <summary className="cursor-pointer">
                <h3 className="inline font-medium">{PURPOSES[order.purpose]}</h3>
                <span className="text-muted">. {outcomeOfOrder(order, order.purpose).text}.</span>
              </summary>
              <div className="pt-3">
                <OneOrder order={order} />
              </div>
            </details>
          </li>
        ))}
      </ul>
    </Pane>
  );
}
