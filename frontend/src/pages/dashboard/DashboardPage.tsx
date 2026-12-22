import { Page } from "../../shell/Frame";
import { DashboardView } from "./DashboardView";

export function DashboardPage() {
  // Binance cannot be connected before Phase 2, so there is no account data to ask for yet.
  return (
    <Page title="Dashboard">
      <DashboardView data={null} />
    </Page>
  );
}
