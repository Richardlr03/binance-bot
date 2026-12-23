import { useSuspenseQuery } from "@tanstack/react-query";
import { statusQuery } from "../../api/status";
import { Page } from "../../shell/Frame";
import { DashboardView } from "./DashboardView";

export function DashboardPage() {
  const { data: status } = useSuspenseQuery(statusQuery);
  const isConnected = status.binance === "connected" || status.binance === "failing";
  // Value and profit are worked out from Phase 3 on, so there is nothing to show here before that.
  return (
    <Page title="Dashboard">
      <DashboardView data={null} isConnected={isConnected} />
    </Page>
  );
}
