import { useSuspenseQuery } from "@tanstack/react-query";
import { Link, useParams } from "@tanstack/react-router";
import { type ReactNode, useId } from "react";
import { type RunDetail, runQuery, type SignalDetail } from "../../api/bot";
import { type SettingField, strategiesQuery } from "../../api/strategies";
import { formatExactly, formatMoment } from "../../lib/dates";
import { formatMoney, formatPercent, formatPrice, formatQuantity } from "../../lib/money";
import { Page, Pane } from "../../shell/Frame";
import { Change } from "../../ui/Amount";
import { Attention } from "../../ui/Notice";
import { Row } from "../../ui/Sum";
import {
  every,
  nameOfOrder,
  nameOfSignal,
  type Outcome,
  outcomeOfOrder,
  outcomeOfSignal,
  SIDES,
} from "../bot/words";
import { labelOf, written } from "../strategies/values";
import { Checks } from "./Checks";
import { OneOrder } from "./OneOrder";
import { OnePosition } from "./OnePosition";
import { coinOf, outcomeOf, titleOf } from "./outcome";

/** One run of a strategy: its signals, every check, the orders and what became of them. */
export function RunPage() {
  const { run: id } = useParams({ from: "/signed-in/orders/$run" });
  const { data: run, error } = useSuspenseQuery(runQuery(Number(id)));
  const {
    data: { files },
  } = useSuspenseQuery(strategiesQuery);
  const { signals } = run;
  return (
    <Page title={titleOf(run)} note={`${run.strategy}, ${formatMoment(run.scheduled_at)}`}>
      {error ? (
        <Pane>
          <Attention>{error.message}</Attention>
        </Pane>
      ) : null}
      {signals.length === 0 ? <Told outcome={outcomeOfSignal(null, run.error)} /> : null}
      {signals.map((signal, index) => (
        <OneSignal
          key={`${run.id} ${index}`}
          signal={signal}
          run={run}
          place={signals.length > 1 ? index + 1 : null}
        />
      ))}
      <div className="grid gap-px xl:grid-cols-2">
        <TheRun run={run} fields={files.find(({ name }) => name === run.file)?.fields} />
        <Market run={run} />
      </div>
      <Pane className="grow" aria-label="Its place">
        <p className="text-muted">
          Number {run.id}. Everything on this page was saved at that moment, so later changes of the
          strategy or your limits do not change it.
        </p>
      </Pane>
    </Page>
  );
}

function OneSignal({
  signal,
  run,
  place,
}: {
  signal: SignalDetail;
  run: RunDetail;
  /** Its number when there are several. They are carried out in this order. */
  place: number | null;
}) {
  const { side, decision, order, position, exits, closes } = signal;
  const { result, ...outcome } = outcomeOf(signal, run);
  const name = place === null ? nameOfSignal(signal) : `${place}. ${nameOfSignal(signal)}`;
  const text = place === null ? outcome.text : `${name}: ${outcome.text}`;
  return (
    // biome-ignore lint/a11y/useSemanticElements: a fieldset is for the fields of a form.
    <div role="group" aria-label={name} className="grid gap-px">
      <Told outcome={{ ...outcome, text }} result={result} />
      <div
        className={`grid gap-px ${decision ? "xl:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]" : ""}`}
      >
        <Signal of={signal} />
        {decision ? <Checks decision={decision} /> : null}
      </div>
      {order ? (
        <Titled title="The order">
          <OneOrder order={order} of={side} />
        </Titled>
      ) : null}
      {position ? (
        <OnePosition position={position} closes={closes} isOpenedHere={signal.kind !== "close"} />
      ) : null}
      {exits.length > 0 ? <Exits signal={signal} /> : null}
    </div>
  );
}

function Titled({ title, children }: { title: string; children: ReactNode }) {
  const id = useId();
  return (
    <Pane aria-labelledby={id}>
      <h2 id={id} className="pb-2 font-semibold">
        {title}
      </h2>
      {children}
    </Pane>
  );
}

/** What came of it. */
function Told({
  outcome: { text, more, needsYou },
  result = null,
}: {
  outcome: Outcome;
  result?: string | null;
}) {
  const id = useId();
  return (
    <Pane aria-labelledby={id}>
      <div className="flex flex-wrap items-baseline justify-between gap-x-8 gap-y-1">
        <h2 id={id} className={`text-title font-semibold ${needsYou ? "text-attention" : ""}`}>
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

function Signal({ of: signal }: { of: SignalDetail }) {
  const asked = signal.request ?? {};
  return (
    <Titled title="The signal">
      <p className="max-w-prose">
        {nameOfSignal(signal)}. {signal.reason}
      </p>
      <dl className="pt-2">
        {asked.stop_loss ? (
          <Row name="Stop-loss it asked for">{formatPrice(asked.stop_loss)}</Row>
        ) : null}
        {asked.take_profit ? (
          <Row name="Take-profit it asked for">{formatPrice(asked.take_profit)}</Row>
        ) : null}
        {asked.position && !signal.position ? (
          <Row name="Position it wanted to close">Number {asked.position}</Row>
        ) : null}
        {asked.fraction ? (
          <Row name="Share it wanted to close">{formatPercent(asked.fraction)}</Row>
        ) : null}
      </dl>
      <Values title="What it worked out" values={Object.entries(signal.indicators ?? {})} />
    </Titled>
  );
}

function TheRun({ run, fields }: { run: RunDetail; fields: SettingField[] | undefined }) {
  const settings = Object.entries(run.parameters);
  return (
    <Titled title="The run">
      <dl>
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
      </dl>
      <Values
        title="Its settings"
        values={settings.map(([name, value]) => [labelOf(name, fields), value])}
      />
    </Titled>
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
    <Titled title="What it saw">
      {market ? (
        <dl>
          <Row name="Highest bid">{formatPrice(market.bid)}</Row>
          <Row name="Lowest ask">{formatPrice(market.ask)}</Row>
          <Row name="Last price">{formatPrice(market.last)}</Row>
          <Row name="Age of these prices">{formatMoney(market.age, { decimals: 1 })} seconds</Row>
          <Candles market={market} />
          <Row name="USDT for a long">{formatMoney(market.cash_available)}</Row>
          <Row name={`${coinOf(symbol)} for a short`}>{formatQuantity(market.coins_available)}</Row>
          <Row name="Its open positions">{openPositionsOf(market)}</Row>
        </dl>
      ) : (
        <p className="text-muted">Nothing, because the run did not get that far.</p>
      )}
    </Titled>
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

function openPositionsOf({ open_positions: positions }: Seen): ReactNode {
  if (positions.length === 0) return "None";
  return positions.map(({ id, side, quantity, price }) => (
    <span key={id} className="block">
      {SIDES[side]}, {formatQuantity(quantity)} at {formatPrice(price)}
    </span>
  ));
}

function Exits({ signal: { exits, side } }: { signal: SignalDetail }) {
  return (
    <Titled title="Its other orders">
      <ul>
        {exits.map((order) => {
          const about = { purpose: order.purpose, side };
          return (
            <li key={order.client_order_id} className="border-t border-rule py-3">
              <details>
                <summary className="cursor-pointer">
                  <h3 className="inline font-medium">{nameOfOrder(about)}</h3>
                  <span className="text-muted">. {outcomeOfOrder(order, about).text}.</span>
                </summary>
                <div className="pt-3">
                  <OneOrder order={order} of={side} />
                </div>
              </details>
            </li>
          );
        })}
      </ul>
    </Titled>
  );
}
