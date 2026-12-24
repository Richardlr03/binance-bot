import { keepPreviousData, useQuery, useSuspenseQuery } from "@tanstack/react-query";
import { useNavigate, useSearch } from "@tanstack/react-router";
import { analyticsQuery } from "../../api/analytics";
import { dashboardQuery } from "../../api/dashboard";
import { formatMoment, startOfDay } from "../../lib/dates";
import { RANGES } from "../../lib/ranges";
import { Page, Pane } from "../../shell/Frame";
import { Choices } from "../../ui/Choices";
import { DayField } from "../../ui/DayField";
import { explainMissing } from "../../ui/Missing";
import { Attention, Failure } from "../../ui/Notice";
import { NothingYet } from "../NothingYet";
import { ByTime } from "./ByTime";
import { ClosedTrades } from "./ClosedTrades";
import { Coins, OneCoin } from "./Coins";
import { InThisPeriod } from "./InThisPeriod";
import { MadeOf } from "./MadeOf";
import { OverTime } from "./OverTime";
import { Pairs } from "./Pairs";
import { type PeriodSearch, rangeOf, spanOf } from "./periods";

export function AnalyticsPage() {
  const { data: dashboard } = useSuspenseQuery(dashboardQuery);
  const lastDay = dashboard?.today?.day;
  const version = dashboard?.figures.worked_out_at;
  if (!lastDay || !version) {
    return (
      <Page title="Analytics">
        <Pane className="grow">
          <NothingYet data={dashboard} />
        </Pane>
      </Page>
    );
  }
  return <Filled lastDay={lastDay} version={version} />;
}

function Filled({ lastDay, version }: { lastDay: string; version: string }) {
  const search = useSearch({ from: "/signed-in/analytics" });
  const navigate = useNavigate({ from: "/analytics" });
  const span = spanOf(search, lastDay);
  const { data, error, isPlaceholderData } = useQuery({
    ...analyticsQuery(span, version),
    placeholderData: keepPreviousData,
  });
  const choose = (period: PeriodSearch) => navigate({ search: period, replace: true });
  // What the address leaves open is where your history begins and ends.
  const first = span.from ?? data?.first_day ?? "";
  const last = span.to ?? lastDay;
  return (
    <Page title="Analytics" note={data ? `Prices of ${formatMoment(data.prices_at)}` : undefined}>
      <Pane aria-label="Period" className="py-3!">
        <div className="flex flex-wrap items-center gap-x-8 gap-y-3">
          <Choices
            label="Period"
            options={RANGES}
            chosen={rangeOf(search)}
            onChoose={(range) => choose(range === "All" ? {} : { range })}
          />
          <div className="flex flex-wrap gap-x-4 gap-y-2">
            <DayField
              label="From"
              day={first}
              last={last}
              onChoose={(from) => choose({ from, to: span.to ?? undefined })}
            />
            <DayField
              label="To"
              day={last}
              last={lastDay}
              onChoose={(to) => choose({ from: span.from ?? undefined, to })}
            />
          </div>
          <p className="text-small text-muted">A day begins at {startOfDay()}.</p>
        </div>
        {error ? (
          <div className="pt-3">
            <Failure error={error} />
          </div>
        ) : null}
      </Pane>
      {data ? (
        <div className="flex grow flex-col gap-px" aria-busy={isPlaceholderData}>
          <Notices problems={explainMissing(data.missing)} />
          <div className="grid gap-px xl:grid-cols-[minmax(0,1fr)_22rem]">
            <OverTime days={data.days} />
            <InThisPeriod data={data} />
            <ByTime span={span} days={data.days.length} version={version} />
            <ClosedTrades data={data} />
          </div>
          <div className="grid gap-px xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
            <Coins coins={data.coins} />
            <OneCoin coins={data.coins} span={span} version={version} />
            <Pairs pairs={data.pairs} />
            <MadeOf allocation={data.allocation} />
          </div>
          <Pane aria-labelledby="by-strategy" className="grow">
            <h2 id="by-strategy" className="pb-2 font-semibold">
              Profit by strategy
            </h2>
            <p className="max-w-prose text-muted">
              This will compare your strategies as soon as the bot trades. That part of the app is
              not built yet.
            </p>
          </Pane>
        </div>
      ) : (
        <Pane className="grow" />
      )}
    </Page>
  );
}

function Notices({ problems }: { problems: string[] }) {
  if (problems.length === 0) return null;
  return (
    <Pane aria-label="Needs your attention" className="grid gap-3">
      {problems.map((problem) => (
        <Attention key={problem}>{problem}</Attention>
      ))}
    </Pane>
  );
}
