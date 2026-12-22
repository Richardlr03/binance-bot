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

/** Null means there is no account data yet. */
export function DashboardView({ data }: { data: DashboardData | null }) {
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
            <NotConnected />
          )}
        </Pane>
        <Statement day={shown} isToday={picked === null} />
      </div>
      <Holdings data={data} />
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

function NotConnected() {
  return (
    <div className="max-w-lg xl:min-h-96">
      <h2 className="text-title font-semibold">Binance is not connected</h2>
      <p className="pt-2 text-muted">
        Your portfolio value, profit and holdings will appear here after you connect it. Connecting
        is not built yet. It comes in the next phase.
      </p>
    </div>
  );
}
