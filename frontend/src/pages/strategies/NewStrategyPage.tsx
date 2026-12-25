import { useSuspenseQuery } from "@tanstack/react-query";
import { useNavigate, useSearch } from "@tanstack/react-router";
import { createStrategy, strategiesQuery } from "../../api/strategies";
import { Page, Pane } from "../../shell/Frame";
import { Choice } from "../../ui/Field";
import { StrategyForm } from "./StrategyForm";

export function NewStrategyPage() {
  const {
    data: { files },
  } = useSuspenseQuery(strategiesQuery);
  const { file: wanted } = useSearch({ from: "/signed-in/strategies/new" });
  const navigate = useNavigate();
  const usable = files.filter(({ error }) => error === null);
  const file = usable.find(({ name }) => name === wanted) ?? usable[0];
  return (
    <Page title="Add a strategy">
      <Pane className="grid grow content-start gap-6" aria-label="The strategy">
        {file ? (
          <>
            <div className="grid max-w-2xl gap-3">
              <Choice
                label="File"
                value={file.name}
                onChange={(event) =>
                  void navigate({
                    to: "/strategies/new",
                    search: { file: event.currentTarget.value },
                    replace: true,
                  })
                }
              >
                {usable.map(({ name }) => (
                  <option key={name} value={name}>
                    {name}.py
                  </option>
                ))}
              </Choice>
              <Description of={file.description} />
            </div>
            <StrategyForm
              // Another file has other settings, so its form begins anew.
              key={`${file.name} ${file.code_hash}`}
              file={file}
              strategy={null}
              saveName="Add the strategy"
              save={(entered) => createStrategy({ ...entered, file: file.name })}
              onDone={() => void navigate({ to: "/strategies" })}
              onCancel={() => void navigate({ to: "/strategies" })}
            />
            <p className="max-w-prose text-muted">
              It does nothing until you switch it on, on the page with your strategies.
            </p>
          </>
        ) : (
          <p className="max-w-prose text-muted">
            There is no file that can be used. Put a Python file into the <code>strategies</code>{" "}
            folder of this app. Its <code>README.md</code> explains how to write one.
          </p>
        )}
      </Pane>
    </Page>
  );
}

/** Every paragraph of it. */
export function Description({ of }: { of: string | null }) {
  return of ? (
    <div className="grid max-w-prose gap-2 text-muted">
      {of.split("\n\n").map((paragraph) => (
        <p key={paragraph}>{paragraph}</p>
      ))}
    </div>
  ) : null;
}
