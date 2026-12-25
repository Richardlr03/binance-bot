import { type UseMutationResult, useSuspenseQuery } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { ApiError } from "../../api/client";
import { live } from "../../api/live";
import { type LimitName, type Limits, type Risk, riskQuery, saveLimits } from "../../api/risk";
import { useChange } from "../../api/useChange";
import { formatExactly, formatMoment } from "../../lib/dates";
import { formatMoney, isLess, isZero, subtract } from "../../lib/money";
import { Page, Pane } from "../../shell/Frame";
import { Change } from "../../ui/Amount";
import { Button } from "../../ui/Button";
import { CodeField, Field } from "../../ui/Field";
import { Attention, Failure } from "../../ui/Notice";
import { Row, Unknown } from "../../ui/Sum";
import { Used } from "../../ui/Used";
import { LIMITS } from "../bot/words";
import { To } from "../NothingYet";
import { MEANINGS, type Protected, readLimits, UNITS_OF_LIMITS } from "./limits";

export function RiskPage() {
  const { data: risk, error } = useSuspenseQuery(live(riskQuery));
  // The form begins anew with what was saved, so what came of it is kept here.
  const attempt = useChange(saveLimits);
  return (
    <Page title="Risk management" note={risk.at ? `As of ${formatExactly(risk.at)}` : undefined}>
      {error ? (
        <Pane>
          <Attention>{error.message}</Attention>
        </Pane>
      ) : null}
      <div className="grid grow gap-px xl:grid-cols-[minmax(0,1fr)_26rem]">
        <Pane aria-labelledby="limits">
          <h2 id="limits" className="pb-2 font-semibold">
            Your limits
          </h2>
          <p className="max-w-prose pb-5 text-muted">
            {risk.limits
              ? "They count for all strategies together, from the next order on. What is open already stays as it is."
              : "There are no built-in values, because only you can say how much you want to risk. The bot does not start before you have set them."}
          </p>
          {/* Someone else's change, such as in another tab, has to be seen before it is replaced. */}
          <LimitsForm key={risk.saved_at} risk={risk} attempt={attempt} />
          <p role="status" className="min-h-9 pt-3 text-muted">
            {attempt.isSuccess ? "Saved." : ""}
          </p>
        </Pane>
        <div className="order-first flex min-w-0 flex-col gap-px xl:order-none">
          <Now risk={risk} />
        </div>
      </div>
    </Page>
  );
}

// --- The form ---

const SIZE: LimitName[] = [
  "allocation_per_trade",
  "max_per_coin",
  "max_exposure",
  "min_cash_reserve",
  "max_open_positions",
];
const LOSS: LimitName[] = ["risk_per_trade", "max_daily_loss", "max_slippage"];

type Attempt = UseMutationResult<void, Error, Parameters<typeof saveLimits>[0]>;

function LimitsForm({ risk, attempt }: { risk: Risk; attempt: Attempt }) {
  const { limits } = risk;
  const [kept, setKept] = useState<Protected[]>(() =>
    Object.entries(limits?.protected ?? {}).map(([coin, amount], key) => ({ key, coin, amount })),
  );
  const failure = attempt.error instanceof ApiError ? attempt.error : null;
  const problems = failure?.problems ?? {};
  const [needsCode, setNeedsCode] = useState(limits === null);
  if (failure?.status === 428 && !needsCode) setNeedsCode(true);
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const code = form.get("code");
    attempt.mutate({
      limits: readLimits(form, kept),
      code: typeof code === "string" ? code : undefined,
    });
  };
  const fields = (names: LimitName[]) =>
    names.map((name) => <LimitField key={name} name={name} risk={risk} problem={problems[name]} />);
  return (
    <form onSubmit={submit} className="grid max-w-3xl gap-7">
      <fieldset className="grid gap-x-6 gap-y-5 sm:grid-cols-2">
        <legend className="pb-3 font-medium">How much it may open</legend>
        {fields(SIZE)}
      </fieldset>
      <fieldset className="grid gap-x-6 gap-y-5 sm:grid-cols-2">
        <legend className="pb-3 font-medium">How much it may lose</legend>
        {fields(LOSS)}
      </fieldset>
      <fieldset className="grid gap-x-6 gap-y-5 sm:grid-cols-2">
        <legend className="pb-3 font-medium">When a signal brings none of its own</legend>
        <Field
          label="Stop-loss, % from the price"
          name="default_stop_loss"
          inputMode="decimal"
          autoComplete="off"
          required={false}
          defaultValue={limits?.default_stop_loss ?? ""}
          problem={problems.default_stop_loss}
          hint="Below the price for a long, above it for a short. Leave it empty for none. Then such a long has no stop-loss, so “Risk per trade” cannot limit it, and such a short is not opened."
        />
        <Field
          label="Take-profit, % from the price"
          name="default_take_profit"
          inputMode="decimal"
          autoComplete="off"
          required={false}
          defaultValue={limits?.default_take_profit ?? ""}
          problem={problems.default_take_profit}
          hint="Above the price for a long, below it for a short. Leave it empty for none."
        />
      </fieldset>
      <NeverSold kept={kept} onChange={setKept} problems={problems} />
      {needsCode ? (
        <div className="max-w-sm">
          <CodeField />
        </div>
      ) : null}
      <Failure error={attempt.error} />
      <div>
        <Button type="submit" look="main" disabled={attempt.isPending}>
          Save
        </Button>
      </div>
    </form>
  );
}

function LimitField({
  name,
  risk: { limits, in_money: inMoney },
  problem,
}: {
  name: LimitName;
  risk: Risk;
  problem: string | undefined;
}) {
  const unit = UNITS_OF_LIMITS[name];
  const amount = inMoney && name in inMoney ? inMoney[name as keyof typeof inMoney] : null;
  return (
    <Field
      label={unit ? `${LIMITS[name]}, ${unit}` : LIMITS[name]}
      name={name}
      inputMode={name === "max_open_positions" ? "numeric" : "decimal"}
      autoComplete="off"
      defaultValue={limits?.[name] ?? ""}
      problem={problem}
      hint={
        <>
          {MEANINGS[name]}
          {amount === null ? null : (
            <span className="block text-ink">{formatMoney(amount)} USDT at the moment</span>
          )}
        </>
      }
    />
  );
}

function NeverSold({
  kept,
  onChange,
  problems,
}: {
  kept: Protected[];
  onChange: (kept: Protected[]) => void;
  problems: Readonly<Record<string, string>>;
}) {
  const change = (key: number, part: Partial<Protected>) =>
    onChange(kept.map((each) => (each.key === key ? { ...each, ...part } : each)));
  const next = Math.max(0, ...kept.map(({ key }) => key)) + 1;
  return (
    <fieldset className="grid gap-4">
      <legend className="pb-1 font-medium">Coins that it never sells</legend>
      <p className="max-w-prose text-muted">
        A short sells coins that you held before, and buys them back when it closes. What you enter
        here is never sold, whatever a strategy says.
      </p>
      {problems.protected ? <p className="text-loss">{problems.protected}</p> : null}
      {kept.map(({ key, coin, amount }) => (
        <div key={key} className="flex max-w-lg items-start gap-3">
          <div className="grid grow grid-cols-2 gap-3">
            <Field
              label="Coin"
              value={coin}
              autoComplete="off"
              autoCapitalize="characters"
              onChange={(event) => change(key, { coin: event.currentTarget.value })}
            />
            <Field
              label="Amount"
              inputMode="decimal"
              autoComplete="off"
              value={amount}
              onChange={(event) => change(key, { amount: event.currentTarget.value })}
              problem={problems[`protected.${coin.trim().toUpperCase()}`]}
            />
          </div>
          <Button
            className="mt-7.5 py-2"
            aria-label={`Remove ${coin || "this coin"}`}
            onClick={() => onChange(kept.filter((each) => each.key !== key))}
          >
            Remove
          </Button>
        </div>
      ))}
      <div>
        <Button
          look="plain"
          onClick={() => onChange([...kept, { key: next, coin: "", amount: "" }])}
        >
          Add a coin
        </Button>
      </div>
    </fieldset>
  );
}

// --- How much of it is used ---

function Now({ risk }: { risk: Risk }) {
  return (
    <>
      <Today risk={risk} />
      <InUse risk={risk} />
      <Budgets budgets={risk.budgets} />
    </>
  );
}

function Today({ risk: { today, in_money: inMoney } }: { risk: Risk }) {
  if (!today) return null;
  return (
    <Pane aria-labelledby="today">
      <h2 id="today" className="pb-2 font-semibold">
        Today, since 00:00 UTC
      </h2>
      {today.limit_hit_at ? (
        <Attention>
          Your maximum daily loss was reached on {formatMoment(today.limit_hit_at)}, so nothing more
          is opened today. What is open can still close.
        </Attention>
      ) : null}
      <dl>
        <Row name="Your whole account">
          <Change value={today.result} />
        </Row>
        <Row name="The bot’s longs and shorts">
          {today.positions === null ? <Unknown /> : <Change value={today.positions} />}
        </Row>
        <Limited
          name="Largest loss today"
          amount={today.worst_loss}
          limit={inMoney?.max_daily_loss ?? null}
        />
      </dl>
      <p className="pt-3 text-small text-muted">
        The worse one of these two counts for the limit. Your account includes coins that you bought
        yourself, if your strategies trade them. So a falling market can reach the limit without a
        trade of the bot.
      </p>
    </Pane>
  );
}

function InUse({ risk }: { risk: Risk }) {
  const { free, for_shorts: forShorts, equity, exposure, limits, in_money: inMoney, coins } = risk;
  if (free === null || equity === null || exposure === null) {
    return (
      <Pane aria-labelledby="in-use">
        <h2 id="in-use" className="pb-2 font-semibold">
          In use
        </h2>
        <p className="text-muted">
          The bot has not looked at your account yet. It does so as soon as it starts.
        </p>
      </Pane>
    );
  }
  const counting = coins.filter(({ counts }) => counts);
  return (
    <Pane aria-labelledby="in-use">
      <h2 id="in-use" className="pb-2 font-semibold">
        In use
      </h2>
      <dl>
        <Row name="Equity">{formatMoney(equity)}</Row>
        <Row name="Free USDT">{formatMoney(free)}</Row>
        {limits ? <Row name="Above your reserve">{above(free, limits)}</Row> : null}
        {forShorts === null || isZero(forShorts) ? null : (
          <Row name="Kept to buy back shorts">{formatMoney(forShorts)}</Row>
        )}
        <Limited name="All coins" amount={exposure} limit={inMoney?.max_exposure ?? null} />
        {coins.map(({ coin, value, shorts }) => (
          <Limited
            key={coin}
            name={coin}
            amount={value}
            limit={inMoney?.max_per_coin ?? null}
            more={
              isZero(shorts) ? null : `${formatMoney(shorts)} of it is what shorts will buy back`
            }
          />
        ))}
        <Row name="Different coins">
          {counting.length}
          {limits ? ` of ${limits.max_open_positions}` : ""}
        </Row>
      </dl>
      <p className="pt-3 text-small text-muted">
        Equity is your USDT and the coins that your strategies trade. The rest of your account is on
        the <To page="/portfolio">Portfolio page</To>.
      </p>
    </Pane>
  );
}

function above(free: string, { min_cash_reserve: reserve }: Limits): string {
  const left = subtract(free, reserve);
  return isLess(left, "0") ? "Nothing" : formatMoney(left);
}

/** "500.00 of 2,500.00", with a bar below it. */
function Limited({
  name,
  amount,
  limit,
  more = null,
}: {
  name: string;
  amount: string;
  limit: string | null;
  more?: string | null;
}) {
  return (
    <div className="grid gap-1.5 py-1.5">
      <div className="flex justify-between gap-4">
        <dt className="text-muted">{name}</dt>
        <dd className="text-right">
          {formatMoney(amount)}
          {limit === null ? "" : ` of ${formatMoney(limit)}`}
        </dd>
      </div>
      {limit === null ? null : (
        <dd>
          <Used label={name} amount={amount} limit={limit} />
        </dd>
      )}
      {more ? <dd className="text-small text-muted">{more}</dd> : null}
    </div>
  );
}

function Budgets({ budgets }: Pick<Risk, "budgets">) {
  return (
    <Pane aria-labelledby="budgets" className="grow">
      <h2 id="budgets" className="pb-2 font-semibold">
        Budgets of your strategies
      </h2>
      {budgets.length === 0 ? (
        <p className="text-muted">
          No strategy has one. You can set it in the settings of a strategy, on the{" "}
          <To page="/strategies">Strategies page</To>.
        </p>
      ) : (
        <dl>
          {budgets.map(({ strategy_id: id, strategy, budget, used }) => (
            <Limited key={id} name={strategy} amount={used} limit={budget} />
          ))}
        </dl>
      )}
    </Pane>
  );
}
