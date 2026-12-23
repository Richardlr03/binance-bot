import { Link } from "@tanstack/react-router";
import { lazy, Suspense, useState } from "react";
import type { DashboardData, DaySummary } from "../../api/dashboard";
import { formatDay } from "../../lib/dates";
import { directionOf, formatMoney, subtract } from "../../lib/money";
import { Pane } from "../../shell/Frame";
import { Change, ChangePercent } from "../../ui/Amount";
import { Holdings } from "./Holdings";
import { Statement } from "./Statement";

// The chart library is large, so it loads only when there is something to draw.
const ValueHistory = lazy(() => import("./ValueHistory"));

/** Null means that there are no figures yet. */
export function DashboardView({
  data,
  isConnected,
}: {
  data: DashboardData | null;
  isConnected: boolean;
}) {
  // Pointing at a day on the chart makes the whole top half show that day.
  const [picked, setPicked] = useState<DaySummary | null>(null);
  const shown = picked ?? data?.days.at(-1) ?? null;
  return (
    <>
      <div className="grid gap-px xl:grid-cols-[minmax(0,1fr)_22rem]">
        <Pane aria-label="Portfolio value">
          {data && shown ? (
            <>
              <Headline day={shown} isToday={picked === null} />
              <Suspense fallback={<div className="h-96" />}>
                <ValueHistory days={data.days} picked={picked} onPick={setPicked} />
              </Suspense>
            </>
          ) : (
            <NothingYet isConnected={isConnected} />
          )}
        </Pane>
        <Statement day={shown} isToday={picked === null} />
      </div>
      <Holdings data={data} isConnected={isConnected} />
    </>
  );
}

function Headline({ day, isToday }: { day: DaySummary; isToday: boolean }) {
  const profit = subtract(day.portfolio_value, day.net_invested);
  return (
    <div>
      <p className="text-muted">Portfolio value{isToday ? "" : ` on ${formatDay(day.day)}`}</p>
      <p className="text-headline font-medium tracking-tight">
        {formatMoney(day.portfolio_value)}{" "}
        <span className="text-title font-normal tracking-normal text-muted">USDT</span>
      </p>
      <p className="mt-1 text-muted">
        <Change value={profit} /> {directionOf(profit) === "loss" ? "loss" : "profit"}, a return of{" "}
        <ChangePercent ratio={day.overall_return} />
      </p>
    </div>
  );
}

function NothingYet({ isConnected }: { isConnected: boolean }) {
  return (
    <div className="max-w-lg xl:min-h-96">
      <h2 className="text-title font-semibold">
        {isConnected ? "Binance is connected" : "Binance is not connected"}
      </h2>
      <p className="pt-2 text-muted">
        {isConnected ? (
          <>
            Your portfolio value and profit are worked out from your history. That is not built yet:
            it comes in the next phase. Until then, <To page="/portfolio">Portfolio</To> shows your
            coins and <To page="/settings">Settings</To> shows how much of your history was read.
          </>
        ) : (
          <>
            You can connect it in <To page="/settings">Settings</To>. Your coins then appear on the
            Portfolio page. Your portfolio value and profit are not built yet: they come in the next
            phase.
          </>
        )}
      </p>
    </div>
  );
}

function To({ page, children }: { page: "/portfolio" | "/settings"; children: string }) {
  return (
    <Link to={page} className="text-ink underline underline-offset-4">
      {children}
    </Link>
  );
}
