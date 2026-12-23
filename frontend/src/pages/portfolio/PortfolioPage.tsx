import { useSuspenseQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { connectionQuery, isAtWork, type Sync, syncQuery } from "../../api/binance";
import { type Portfolio, portfolioQuery } from "../../api/portfolio";
import { useIsDemo } from "../../api/status";
import { formatMoment } from "../../lib/dates";
import { Page, Pane } from "../../shell/Frame";
import { useRefreshOn } from "../../shell/useRefreshOn";
import { Attention } from "../../ui/Notice";
import { Beginning } from "./Beginning";
import { ByHand } from "./ByHand";
import { Check } from "./Check";
import { Gaps, OtherWallets } from "./Gaps";
import { Holdings } from "./Holdings";
import { OpenOrders } from "./OpenOrders";

export function PortfolioPage() {
  const { data, error } = useSuspenseQuery(portfolioQuery);
  const { data: connection } = useSuspenseQuery(connectionQuery);
  const { data: sync } = useSuspenseQuery(syncQuery);
  useRefreshOn(`${sync.run?.status}`);
  if (data === null) {
    return (
      <Page title="Portfolio">
        <Pane className="grow">
          <h2 className="text-title font-semibold">Binance is not connected</h2>
          <p className="pt-2 text-muted">
            Your coins will appear here after you connect it in <SettingsLink />.
          </p>
        </Pane>
      </Page>
    );
  }
  const isDisconnected = connection.account?.disconnected_at != null;
  return (
    <Page
      title="Portfolio"
      note={data.as_of ? `Balances of ${formatMoment(data.as_of)}` : undefined}
    >
      {error || isDisconnected ? (
        <Pane>
          <Attention>
            {error ? (
              error.message
            ) : (
              <>
                Binance is not connected any more, so this does not change. You can connect it again
                in <SettingsLink />.
              </>
            )}
          </Attention>
        </Pane>
      ) : null}
      <Contents data={data} sync={sync} isConnected={!isDisconnected} />
    </Page>
  );
}

function SettingsLink() {
  return (
    <Link to="/settings" className="text-ink underline underline-offset-4">
      Settings
    </Link>
  );
}

function Contents({
  data,
  sync,
  isConnected,
}: {
  data: Portfolio;
  sync: Sync;
  isConnected: boolean;
}) {
  const isDemo = useIsDemo();
  const place = isDemo ? "in Demo Trading" : "on Binance";
  // When something could not be read, that is the more likely reason for a difference.
  const wasReadCompletely = sync.run?.status === "finished" && sync.run.error === null;
  if (data.as_of === null) {
    return (
      <Pane className="grow">
        <p className="text-muted">
          Your balances have not been read yet. <SettingsLink /> shows how far it is.
        </p>
      </Pane>
    );
  }
  return (
    <>
      <Holdings holdings={data.holdings} onlySpot={isDemo} />
      <div className="grid grow gap-px xl:grid-cols-[minmax(0,1fr)_24rem]">
        <div className="flex min-w-0 flex-col gap-px">
          <Check
            data={data}
            place={place}
            isReading={isAtWork(sync)}
            mayBeReset={isDemo && isConnected && wasReadCompletely}
          />
          {isDemo ? null : <ByHand entries={data.by_hand} />}
          <OpenOrders orders={data.open_orders} place={place} />
        </div>
        <div className="flex min-w-0 flex-col gap-px">
          {data.history_from ? (
            <Beginning since={data.history_from} isConnected={isConnected} />
          ) : null}
          {isDemo && data.gaps.length === 0 ? null : <Gaps gaps={data.gaps} />}
          <OtherWallets wallets={data.other_wallets} />
        </div>
      </div>
    </>
  );
}
