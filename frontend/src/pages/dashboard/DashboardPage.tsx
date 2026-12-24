import { keepPreviousData, useQuery, useSuspenseQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { type Dashboard, dashboardQuery, daysQuery } from "../../api/dashboard";
import { statusQuery } from "../../api/status";
import { formatMoment } from "../../lib/dates";
import { formatMoney } from "../../lib/money";
import { Page, Pane } from "../../shell/Frame";
import { explainMissing, list } from "../../ui/Missing";
import { Attention } from "../../ui/Notice";
import { To } from "../NothingYet";
import { DashboardView } from "./DashboardView";

/** New prices come in every 10 seconds, so something is wrong when they are older than this. */
const OLD = 2 * 60 * 1000;

export function DashboardPage() {
  const { data, error, dataUpdatedAt } = useSuspenseQuery(dashboardQuery);
  const { data: status } = useSuspenseQuery(statusQuery);
  const days = useQuery({
    ...daysQuery(data?.figures.worked_out_at ?? null),
    enabled: data?.today != null,
    placeholderData: keepPreviousData,
  });
  const pricesAt = data?.prices_at ?? null;
  const isOld = pricesAt !== null && dataUpdatedAt - Date.parse(pricesAt) > OLD;
  return (
    <Page title="Dashboard" note={pricesAt ? `Prices of ${formatMoment(pricesAt)}` : undefined}>
      <Notices
        problems={[
          (error ?? days.error)?.message,
          ...(data?.today ? problemsOf(data, isOld, status.binance === "not connected") : []),
        ]}
      />
      <DashboardView data={data} days={days.data ?? null} />
    </Page>
  );
}

function problemsOf(data: Dashboard, isOld: boolean, isDisconnected: boolean): ReactNode[] {
  const { figures, missing, mismatch } = data;
  return [
    isDisconnected ? (
      <>
        Binance is not connected any more, so nothing here changes. You can connect it again in{" "}
        <To page="/settings">Settings</To>.
      </>
    ) : isOld ? (
      <>
        No new prices have come in for a while. <To page="/settings">Settings</To> shows whether
        Binance is connected and your history is being read.
      </>
    ) : null,
    figures.error,
    mismatch ? (
      <>
        Your history does not add up to what you have of {list(mismatch.coins)}. The difference is
        worth {formatMoney(mismatch.value)} USDT, and counts as money put in or taken out.{" "}
        <To page="/portfolio">Portfolio</To> says more about it.
      </>
    ) : null,
    ...explainMissing(missing),
  ];
}

function Notices({ problems }: { problems: ReactNode[] }) {
  const shown = problems.filter(Boolean);
  if (shown.length === 0) return null;
  return (
    <Pane aria-label="Needs your attention" className="grid gap-3">
      {shown.map((problem, index) => (
        <Attention key={index}>{problem}</Attention>
      ))}
    </Pane>
  );
}
