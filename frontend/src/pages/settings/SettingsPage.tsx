import { useSuspenseQuery } from "@tanstack/react-query";
import { connectionQuery, syncQuery } from "../../api/binance";
import { Page, Pane } from "../../shell/Frame";
import { useRefreshOn } from "../../shell/useRefreshOn";
import { Attention } from "../../ui/Notice";
import { Browsers } from "./Browsers";
import { ConnectionPane } from "./ConnectionPane";
import { HistoryPane } from "./HistoryPane";
import { Problems } from "./Problems";

export function SettingsPage() {
  const connection = useSuspenseQuery(connectionQuery);
  const sync = useSuspenseQuery(syncQuery);
  const outdated = connection.error ?? sync.error;
  // A new connection starts a sync, and a sync can report a problem.
  useRefreshOn(`${connection.data.status} ${sync.data.run?.status}`);
  return (
    <Page title="Settings">
      {outdated ? (
        <Pane>
          <Attention>{outdated.message}</Attention>
        </Pane>
      ) : null}
      <div className="grid grow gap-px xl:grid-cols-[minmax(0,1fr)_24rem]">
        <div className="flex min-w-0 flex-col gap-px">
          <ConnectionPane
            connection={connection.data}
            programIsRunning={sync.data.program_is_running}
          />
          <HistoryPane connection={connection.data} sync={sync.data} />
        </div>
        <div className="flex min-w-0 flex-col gap-px">
          <Problems />
          <Browsers />
        </div>
      </div>
    </Page>
  );
}
