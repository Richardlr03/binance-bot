import { useSuspenseQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import type { ReactNode } from "react";
import {
  type Bot,
  type BotStatus,
  botQuery,
  liftEmergencyStop,
  startBot,
  stopBot,
  stopInAnEmergency,
} from "../../api/bot";
import { live } from "../../api/live";
import { type Strategy, strategiesQuery } from "../../api/strategies";
import { useChange } from "../../api/useChange";
import { formatDuration, formatExactly, formatMoment } from "../../lib/dates";
import { formatMoney, isZero } from "../../lib/money";
import { Page, Pane } from "../../shell/Frame";
import { Change } from "../../ui/Amount";
import { Button } from "../../ui/Button";
import { Attention, Failure } from "../../ui/Notice";
import { Unknown } from "../../ui/Sum";
import { type Column, Line, Table } from "../../ui/Table";
import { WithCode } from "../../ui/WithCode";
import { To } from "../NothingYet";
import { OnOff } from "../strategies/switches";
import { LastOrders, LastSignals } from "./Last";
import { WhatHappened } from "./WhatHappened";
import { countOpen, every } from "./words";

export function BotPage() {
  const { data: bot, error } = useSuspenseQuery(live(botQuery));
  const {
    data: { strategies },
  } = useSuspenseQuery(strategiesQuery);
  return (
    <Page title="Trading bot" note={bot.money ? `As of ${formatExactly(bot.money.at)}` : undefined}>
      {error ? (
        <Pane>
          <Attention>{error.message}</Attention>
        </Pane>
      ) : null}
      <State bot={bot} strategies={strategies} />
      <div className="grid grow gap-px xl:grid-cols-[minmax(0,1fr)_24rem]">
        <div className="flex min-w-0 flex-col gap-px">
          <YourStrategies strategies={strategies} />
          <LastSignals runs={bot.signals} />
          <LastOrders entries={bot.orders} />
        </div>
        <WhatHappened />
      </div>
    </Page>
  );
}

const TITLES: Record<BotStatus, string> = {
  stopped: "Stopped",
  starting: "Starting",
  running: "Running",
  "emergency stop": "Emergency stop",
};

function State({ bot, strategies }: { bot: Bot; strategies: Strategy[] }) {
  const isOn = bot.status === "running" || bot.status === "starting";
  return (
    <Pane aria-labelledby="state">
      <div className="flex flex-wrap items-start justify-between gap-x-8 gap-y-4">
        <div className="grid gap-1.5" role="status">
          <h2
            id="state"
            className={`text-headline font-semibold ${bot.status === "emergency stop" ? "text-attention" : ""}`}
          >
            {TITLES[bot.status]}
          </h2>
          <p className="max-w-prose text-muted">{explain(bot)}</p>
          {bot.trouble && isOn ? (
            <Attention>No new orders at the moment. {bot.trouble}</Attention>
          ) : null}
          {bot.loss_limit_hit_at ? (
            <Attention>
              The most that you want to lose in a day was reached on{" "}
              {formatMoment(bot.loss_limit_hit_at)}. Nothing more is opened until 00:00 UTC.
            </Attention>
          ) : null}
          {bot.program_is_running ? null : (
            <Attention>
              The engine is not running, so nothing happens. It starts together with the app when
              you run <code>pnpm dev</code>.
            </Attention>
          )}
        </div>
        <Controls bot={bot} />
      </div>
      <Figures bot={bot} strategies={strategies} />
    </Pane>
  );
}

function explain(bot: Bot): string {
  const since = formatMoment(bot.changed_at);
  switch (bot.status) {
    case "starting":
      return "It first checks that everything is ready.";
    case "running":
      return `Since ${since}.`;
    case "emergency stop":
      return `Since ${since}. There are no new orders until you lift it. Stop-losses and take-profits stay on Binance, so open positions stay protected.`;
    default:
      return bot.reason ? `Since ${since}. ${bot.reason}` : "It has never run.";
  }
}

function Controls({ bot }: { bot: Bot }) {
  const stop = useChange(stopBot);
  const emergency = useChange(stopInAnEmergency);
  const isOn = bot.status === "running" || bot.status === "starting";
  if (bot.status === "emergency stop") {
    return (
      <WithCode name="Lift the emergency stop" change={liftEmergencyStop}>
        The bot stays stopped until you start it again.
      </WithCode>
    );
  }
  return (
    <div className="grid gap-2 sm:justify-items-end">
      <div className="flex flex-wrap items-start gap-2 sm:justify-end">
        {isOn ? (
          <Button look="main" onClick={() => stop.mutate()} disabled={stop.isPending}>
            Stop
          </Button>
        ) : (
          <WithCode name="Start" change={startBot} isDisabled={bot.why_not_start !== null}>
            The bot then trades with the strategies that are switched on, within your limits.
          </WithCode>
        )}
        <Button
          look="plain"
          className="text-attention"
          onClick={() => emergency.mutate()}
          disabled={emergency.isPending}
        >
          Emergency stop
        </Button>
      </div>
      {!isOn && bot.why_not_start ? <WhyNot why={bot.why_not_start} /> : null}
      <Failure error={stop.error ?? emergency.error} />
      <p className="max-w-88 text-small text-muted sm:text-right">
        After either one, no strategy runs, and open positions keep their stop-losses. An emergency
        stop also has to be lifted before the bot can start again.
      </p>
    </div>
  );
}

/** Leads to the page that it names. */
function WhyNot({ why }: { why: string }) {
  const page = why.includes("Settings page")
    ? ({ to: "/settings", name: "Settings" } as const)
    : why.includes("Risk management page")
      ? ({ to: "/risk", name: "Risk management" } as const)
      : null;
  const [before, after] = page ? why.split(`${page.name} page`) : [why, ""];
  return (
    <p className="max-w-88 sm:text-right">
      {before}
      {page ? <To page={page.to}>{`${page.name} page`}</To> : null}
      {after}
    </p>
  );
}

function Figures({ bot, strategies }: { bot: Bot; strategies: Strategy[] }) {
  const { money, open, started_at: startedAt, status } = bot;
  const next = strategies
    .map(({ next_run_at: at }) => at)
    .filter((at) => at !== null)
    .toSorted()[0];
  return (
    <dl className="mt-5 grid grid-cols-2 gap-x-8 gap-y-3 border-t border-rule pt-4 sm:grid-cols-4">
      <Fact
        name="Available balance"
        more={
          money && !isZero(money.for_shorts)
            ? `${formatMoney(money.for_shorts)} more is kept to buy back shorts`
            : null
        }
      >
        {money ? formatMoney(money.free) : <Unknown />}
      </Fact>
      <Fact name="Unrealised P&L" more={<OpenNow longs={open.longs} shorts={open.shorts} />}>
        {open.unrealised === null ? <Unknown /> : <Change value={open.unrealised} />}
      </Fact>
      <Fact name="Result today" more="Since 00:00 UTC, of all positions, closed or not">
        {bot.result_today === null ? <Unknown /> : <Change value={bot.result_today} />}
      </Fact>
      <Fact name="Running for">
        {status === "running" && startedAt ? (
          formatDuration(Math.max(0, (Date.now() - Date.parse(startedAt)) / 1000))
        ) : (
          <Unknown meaning="It is not running" />
        )}
      </Fact>
      <Fact name="Last run">
        {bot.last_run_at ? formatMoment(bot.last_run_at) : <Unknown meaning="There was none" />}
      </Fact>
      <Fact name="Next run">{next ? formatMoment(next) : <Unknown meaning="There is none" />}</Fact>
      <Fact name="In coins" more="That your strategies trade, with what shorts will buy back">
        {money ? formatMoney(money.exposure) : <Unknown />}
      </Fact>
      <Fact name="Equity" more="All USDT, and the coins that your strategies trade">
        {money ? formatMoney(money.equity) : <Unknown />}
      </Fact>
    </dl>
  );
}

function OpenNow({ longs, shorts }: { longs: number; shorts: number }) {
  return <To page="/positions">{countOpen(longs, shorts) || "No open positions"}</To>;
}

function Fact({ name, more, children }: { name: string; more?: ReactNode; children: ReactNode }) {
  return (
    <div>
      <dt className="text-muted">{name}</dt>
      <dd>{children}</dd>
      {more ? <dd className="text-small text-muted">{more}</dd> : null}
    </div>
  );
}

// --- Strategies ---

const COLUMNS: Column<Strategy>[] = [
  {
    name: "Strategy",
    show: (strategy) => (
      <span className="whitespace-normal">
        <Name of={strategy} />
        <Problem of={strategy} />
      </span>
    ),
  },
  { name: "Pairs", isText: true, show: ({ pairs }) => <Pairs of={pairs} /> },
  {
    name: "Runs",
    isText: true,
    show: ({ run_every: interval }) => <span className="whitespace-nowrap">{every(interval)}</span>,
  },
  { name: "Open", isText: true, show: openOf },
  { name: "Used", show: used },
  { name: "Realised", show: ({ realised }) => <Change value={realised} /> },
  { name: "On", show: (strategy) => <OnOff strategy={strategy} /> },
];

function YourStrategies({ strategies }: { strategies: Strategy[] }) {
  return (
    <Pane aria-labelledby="strategies">
      <h2 id="strategies" className="pb-2 font-semibold">
        Strategies
      </h2>
      {strategies.length === 0 ? (
        <p className="text-muted">
          There are none yet. You can add one on the <To page="/strategies">Strategies page</To>.
        </p>
      ) : (
        <Table
          columns={COLUMNS}
          rows={strategies}
          keyOf={({ id }) => id}
          narrow={(strategy) => (
            <>
              <Line left={<Name of={strategy} />} right={<OnOff strategy={strategy} />} />
              <Problem of={strategy} />
              <Line
                isSmall
                left={<Pairs of={strategy.pairs} />}
                right={<Change value={strategy.realised} />}
              />
              <Line isSmall left={every(strategy.run_every)} right={`${used(strategy)} used`} />
              <p className="text-small text-muted">Open: {openOf(strategy)}</p>
            </>
          )}
        />
      )}
    </Pane>
  );
}

function Name({ of: { id, name } }: { of: Strategy }) {
  return (
    <Link
      to="/strategies/$strategy"
      params={{ strategy: `${id}` }}
      className="font-medium underline decoration-rule underline-offset-4 hover:decoration-ink"
    >
      {name}
    </Link>
  );
}

function Problem({ of: { problem } }: { of: Strategy }) {
  return problem ? (
    <span className="block max-w-prose text-small font-normal text-attention">{problem}</span>
  ) : null;
}

function Pairs({ of: pairs }: { of: Strategy["pairs"] }) {
  const on = pairs.filter(({ enabled }) => enabled).map(({ symbol }) => symbol);
  const off = pairs.length - on.length;
  return (
    <>
      {on.length > 4 ? `${on.length} pairs` : on.join(", ")}
      {off > 0 ? (
        <span className="text-muted">
          {on.length > 0 ? ", " : ""}
          {off} switched off
        </span>
      ) : null}
    </>
  );
}

/** "1 long and 2 shorts" */
export function openOf({ open_longs: longs, open_shorts: shorts }: Strategy): string {
  return countOpen(longs, shorts) || "None";
}

/** "120.00", or "120.00 of 500.00" with a budget. */
export function used({ used: amount, budget }: Strategy): string {
  return budget === null ? formatMoney(amount) : `${formatMoney(amount)} of ${formatMoney(budget)}`;
}
