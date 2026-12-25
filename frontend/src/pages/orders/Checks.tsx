import { Check as Mark, X } from "lucide-react";
import type { Check, RunDetail } from "../../api/bot";
import { Pane } from "../../shell/Frame";
import { type Column, Line, Table } from "../../ui/Table";
import { amountIn, limitOf } from "./amounts";

type Decision = NonNullable<RunDetail["decision"]>;

/** Every rule that a trade had to follow, also the ones after the first that failed. */
export function Checks({ decision }: { decision: Decision }) {
  const failed = decision.checks.filter(({ ok }) => !ok).length;
  const columns: Column<Check>[] = [
    { name: "Check", show: (check) => <Rule of={check} decision={decision} /> },
    { name: "Allowed", show: (check) => limitOf(check) },
    { name: "This trade", show: actualOf },
    { name: "Passed", show: ({ ok }) => <Passed isOk={ok} /> },
  ];
  return (
    <Pane aria-labelledby="checks">
      <h2 id="checks" className="pb-2 font-semibold">
        The checks
      </h2>
      {decision.approved ? <p className="max-w-prose">{decision.explanation}</p> : null}
      <p className="pb-3 text-muted">
        {failed === 0
          ? `All ${decision.checks.length} checks passed.`
          : `${failed} of ${decision.checks.length} checks did not pass.`}
      </p>
      <Table
        columns={columns}
        rows={decision.checks}
        keyOf={({ rule }) => rule}
        narrow={(check) => (
          <>
            <Line
              left={<Rule of={check} decision={decision} />}
              right={<Passed isOk={check.ok} />}
            />
            <Line isSmall left={limitOf(check)} right={actualOf(check)} />
          </>
        )}
      />
    </Pane>
  );
}

function actualOf({ unit, actual }: Check): string {
  return actual === null ? "" : amountIn(unit, actual);
}

function Rule({ of: { rule, note, ok }, decision }: { of: Check; decision: Decision }) {
  return (
    <span className={`font-normal whitespace-normal ${ok ? "" : "text-attention"}`}>
      {rule}
      {note ? <span className="block max-w-88 text-small text-muted">{note}</span> : null}
      {decision.approved && decision.limiting_rule === rule ? (
        <span className="block text-small text-muted">This one decided the size.</span>
      ) : null}
    </span>
  );
}

function Passed({ isOk }: { isOk: boolean }) {
  return (
    <span className={`inline-flex items-center gap-1.5 ${isOk ? "" : "text-attention"}`}>
      {isOk ? <Mark size={16} aria-hidden="true" /> : <X size={16} aria-hidden="true" />}
      {isOk ? "Yes" : "No"}
    </span>
  );
}
