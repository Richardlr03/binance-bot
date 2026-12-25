import { useInfiniteQuery } from "@tanstack/react-query";
import { type LogEntry, readLog } from "../../api/bot";
import { formatMoment } from "../../lib/dates";
import { Pane } from "../../shell/Frame";
import { Button } from "../../ui/Button";
import { Failure } from "../../ui/Notice";
import { RunLink } from "./Last";
import { explain } from "./log";

const COLOURS = { info: "", warning: "text-attention", error: "text-attention" };

/** Everything that someone decided and that the engine noticed, the newest first. */
export function WhatHappened() {
  const { data, error, hasNextPage, fetchNextPage, isFetchingNextPage } = useInfiniteQuery({
    queryKey: ["bot", "log"],
    queryFn: ({ pageParam }) => readLog(pageParam),
    initialPageParam: undefined as number | undefined,
    getNextPageParam: ({ entries, has_more: hasMore }) =>
      hasMore ? entries.at(-1)?.id : undefined,
  });
  const entries = data?.pages.flatMap((page) => page.entries) ?? [];
  return (
    <Pane aria-labelledby="log">
      <h2 id="log" className="pb-2 font-semibold">
        What happened
      </h2>
      <Failure error={error} />
      {data && entries.length === 0 ? <p className="text-muted">Nothing yet.</p> : null}
      <ul>
        {entries.map((entry) => (
          <Happened key={entry.id} entry={entry} />
        ))}
      </ul>
      {hasNextPage ? (
        <Button
          look="plain"
          className="mt-2"
          onClick={() => void fetchNextPage()}
          disabled={isFetchingNextPage}
        >
          Show older
        </Button>
      ) : null}
    </Pane>
  );
}

function Happened({ entry }: { entry: LogEntry }) {
  const { strategy } = entry.details;
  const more = explain(entry.details);
  const when = formatMoment(entry.at);
  return (
    <li className="border-t border-rule py-2">
      <p className={COLOURS[entry.severity]}>{entry.event}</p>
      {more ? <p className="text-small break-words">{more}</p> : null}
      <p className="text-small text-muted">
        {typeof strategy === "string" ? `${strategy}, ` : ""}
        {entry.run_id === null ? when : <RunLink run={entry.run_id}>{when}</RunLink>}
        {/* Most of it comes from the engine itself. */}
        {entry.actor === "engine" ? "" : `, by ${entry.actor}`}
      </p>
    </li>
  );
}
