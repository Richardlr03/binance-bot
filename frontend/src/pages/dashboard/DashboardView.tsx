import { useMemo, useState } from "react";
import type { Dashboard, DaySummary } from "../../api/dashboard";
import { formatDay } from "../../lib/dates";
import { directionOf, formatMoney, subtract } from "../../lib/money";
import { Pane } from "../../shell/Frame";
import { Change, ChangePercent } from "../../ui/Amount";
import { NothingYet } from "../NothingYet";
import { Holdings } from "./Holdings";
import { Statement } from "./Statement";
import { ValueHistory } from "./ValueHistory";

interface Props {
  /** Null means that no account was ever connected. */
  data: Dashboard | null;
  /** As of the last sync. Null while they are loading. */
  days: DaySummary[] | null;
}

export function DashboardView({ data, days }: Props) {
  // Pointing at a day on the chart makes the whole top half show that day. Only its name is kept,
  // because today changes with every new price.
  const [picked, setPicked] = useState<string | null>(null);
  const today = data?.today ?? null;
  // The last one is replaced by today with the prices of this moment.
  const upToNow = useMemo(
    () => (today && days ? [...days.filter(({ day }) => day < today.day), today] : null),
    [days, today],
  );
  const shown = upToNow?.find(({ day }) => day === picked) ?? today;
  const isToday = shown === today;
  return (
    <>
      <div className="grid gap-px xl:grid-cols-[minmax(0,1fr)_22rem]">
        <Pane aria-label="Portfolio value">
          {shown ? (
            <>
              <Headline day={shown} isToday={isToday} />
              {upToNow ? (
                <ValueHistory days={upToNow} picked={picked} onPick={setPicked} />
              ) : (
                <div className="h-96" />
              )}
            </>
          ) : (
            <div className="xl:min-h-96">
              <NothingYet data={data} />
            </div>
          )}
        </Pane>
        <Statement day={shown} isToday={isToday} />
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
