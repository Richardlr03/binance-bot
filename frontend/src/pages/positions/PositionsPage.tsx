import { useSuspenseQuery } from "@tanstack/react-query";
import { positionsQuery } from "../../api/bot";
import { live } from "../../api/live";
import { formatExactly } from "../../lib/dates";
import { Page, Pane } from "../../shell/Frame";
import { Attention } from "../../ui/Notice";
import { NothingYet } from "../NothingYet";
import { Closed } from "./Closed";
import { Coins } from "./Coins";
import { Open } from "./Open";

export function PositionsPage() {
  const { data, error } = useSuspenseQuery(live(positionsQuery));
  if (data === null) {
    return (
      <Page title="Open positions">
        <Pane className="grow">
          <NothingYet data={null} />
        </Pane>
      </Page>
    );
  }
  return (
    <Page
      title="Open positions"
      note={data.at ? `Prices of ${formatExactly(data.at)}` : "No prices yet"}
    >
      {error ? (
        <Pane>
          <Attention>{error.message}</Attention>
        </Pane>
      ) : null}
      <Open positions={data.open} />
      <Closed />
      <Coins coins={data.coins} />
    </Page>
  );
}
