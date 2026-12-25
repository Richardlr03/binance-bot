import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  type Connection,
  isAtWork,
  type StreamProgress,
  type Sync,
  startSync,
} from "../../api/binance";
import { useIsDemo } from "../../api/status";
import { formatMoment } from "../../lib/dates";
import { Pane } from "../../shell/Frame";
import { Button } from "../../ui/Button";
import { Attention, Failure } from "../../ui/Notice";
import { Progress } from "../../ui/Progress";
import { overallProgress, percent } from "./progress";

export function HistoryPane({ connection, sync }: { connection: Connection; sync: Sync }) {
  const queryClient = useQueryClient();
  const start = useMutation({
    mutationFn: startSync,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["sync"] }),
  });
  const isConnected = connection.status === "connected" || connection.status === "failing";
  return (
    <Pane aria-labelledby="history" className="grow">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-2 pb-2">
        <h2 id="history" className="font-semibold">
          Your history
        </h2>
        {isConnected ? (
          <Button
            look="plain"
            onClick={() => start.mutate()}
            disabled={start.isPending || isAtWork(sync)}
          >
            Read it now
          </Button>
        ) : null}
      </div>
      <div className="grid gap-3 pb-3">
        {sync.program_is_running ? null : (
          <Attention>
            The sync program is not running, so nothing new is read. It starts together with the app
            when you run <code>pnpm dev</code>.
          </Attention>
        )}
        <Failure error={start.error} />
        <LastRun sync={sync} isConnected={isConnected} />
        {isConnected && sync.program_is_running ? <Messages listening={sync.listening} /> : null}
      </div>
      {sync.streams.length > 0 ? <Streams streams={sync.streams} /> : null}
    </Pane>
  );
}

function LastRun({ sync, isConnected }: { sync: Sync; isConnected: boolean }) {
  const { run, next_at: next } = sync;
  if (!run) {
    return (
      <p className="text-muted">
        Nothing has been read yet. That starts by itself when Binance is connected.
      </p>
    );
  }
  switch (run.status) {
    case "waiting":
      return <p className="text-muted">Starting in a moment.</p>;
    case "running":
      return <Running sync={sync} isFirst={run.trigger === "first"} />;
    case "stopped":
      return (
        <p className="text-muted">
          {isConnected
            ? "The last sync was stopped."
            : "Nothing is read while Binance is not connected."}
        </p>
      );
    default:
      return (
        <>
          {run.error ? <Attention>{run.error}</Attention> : null}
          <p className="text-muted">
            {run.status === "finished" && run.finished_at
              ? `Last read on ${formatMoment(run.finished_at)}. `
              : ""}
            {next ? `Next time: ${formatMoment(next)}.` : ""}
          </p>
        </>
      );
  }
}

/** Whether something new shows up at once, or only with the next reading. */
function Messages({ listening }: Pick<Sync, "listening">) {
  if (listening && !listening.problem) {
    return (
      <p className="text-muted">
        Binance has reported every change at once since {formatMoment(listening.since)}.
      </p>
    );
  }
  return (
    <p className="text-muted">
      Binance does not report changes at once at the moment.{" "}
      {listening?.problem ? `${listening.problem} ` : ""}
      Until it does, the app compares your balances every ten seconds.
    </p>
  );
}

function Running({ sync, isFirst }: { sync: Sync; isFirst: boolean }) {
  const progress = overallProgress(sync.streams);
  // A history in Demo Trading only begins when you connect, so there is little to read.
  const takesLong = !useIsDemo() && isFirst;
  return (
    <Progress ratio={progress}>
      Reading your history: {percent(progress)}
      {takesLong ? (
        <span className="block text-muted">
          The first time takes about half an hour, because it goes back to 2017. You can close this
          page.
        </span>
      ) : null}
    </Progress>
  );
}

function Streams({ streams }: { streams: StreamProgress[] }) {
  return (
    <table className="w-full">
      <thead className="text-small text-muted">
        <tr>
          <th className="py-2 text-left font-normal">Kind of record</th>
          <th className="py-2 pl-6 text-right font-normal">Records</th>
          <th className="py-2 pl-6 text-right font-normal">State</th>
        </tr>
      </thead>
      <tbody>
        {streams.map((stream) => (
          <tr key={stream.name} className="border-t border-rule align-top">
            <th scope="row" className="py-2 text-left font-normal">
              {stream.title}
              {stream.note ? (
                <span className="block text-small text-muted">{stream.note}</span>
              ) : null}
              {stream.error ? (
                <span className="block text-small text-attention">{stream.error}</span>
              ) : null}
            </th>
            <td className="py-2 pl-6 text-right">{stream.records.toLocaleString("en-GB")}</td>
            <td className="py-2 pl-6 text-right text-muted">
              <State stream={stream} />
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function State({ stream }: { stream: StreamProgress }) {
  const { status, steps_done: done, steps_total: total, read_at: readAt } = stream;
  switch (status) {
    case "running":
      return <span className="text-ink">{total ? percent(done / total) : "Reading"}</span>;
    case "finished":
      return "Done";
    case "waiting":
      return "Waiting";
    default:
      return readAt ? `Read on ${formatMoment(readAt)}` : "Not read yet";
  }
}
