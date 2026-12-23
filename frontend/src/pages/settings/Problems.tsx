import { useSuspenseQuery } from "@tanstack/react-query";
import { problemsQuery } from "../../api/binance";
import { formatMoment } from "../../lib/dates";
import { Pane } from "../../shell/Frame";

const SHOWN = 5;

export function Problems() {
  const { data: problems } = useSuspenseQuery(problemsQuery);
  return (
    <Pane aria-labelledby="problems">
      <h2 id="problems" className="pb-2 font-semibold">
        Latest problems
      </h2>
      {problems.length === 0 ? (
        <p className="text-muted">There were none so far.</p>
      ) : (
        <ul>
          {problems.slice(0, SHOWN).map((problem) => (
            <li
              key={`${problem.occurred_at} ${problem.event}`}
              className="border-t border-rule py-2"
            >
              <p>{problem.event}</p>
              {problem.reason ? <p className="text-small text-muted">{problem.reason}</p> : null}
              <p className="text-small text-muted">{formatMoment(problem.occurred_at)}</p>
            </li>
          ))}
        </ul>
      )}
    </Pane>
  );
}
