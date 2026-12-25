import { useSuspenseQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import {
  type LastRun,
  type Strategies,
  type Strategy,
  type StrategyFile,
  strategiesQuery,
} from "../../api/strategies";
import { formatMoment } from "../../lib/dates";
import { formatMoney } from "../../lib/money";
import { Page, Pane } from "../../shell/Frame";
import { Change } from "../../ui/Amount";
import { Attention } from "../../ui/Notice";
import { Used } from "../../ui/Used";
import { openOf } from "../bot/BotPage";
import { RunLink } from "../bot/Last";
import { every, nameOfSignal } from "../bot/words";
import { OnOff, PairSwitch } from "./switches";

export function StrategiesPage() {
  const { data, error } = useSuspenseQuery(strategiesQuery);
  return (
    <Page title="Strategies">
      {error ? (
        <Pane>
          <Attention>{error.message}</Attention>
        </Pane>
      ) : null}
      <div className="grid grow gap-px xl:grid-cols-[minmax(0,1fr)_24rem]">
        <Pane aria-labelledby="yours">
          <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-2 pb-3">
            <h2 id="yours" className="font-semibold">
              Your strategies
            </h2>
            {data.files.some(({ error: problem }) => problem === null) ? (
              <Link
                to="/strategies/new"
                className="rounded border border-rule px-3 py-1.5 hover:bg-raised pointer-coarse:py-2"
              >
                Add a strategy
              </Link>
            ) : null}
          </div>
          {data.strategies.length === 0 ? (
            <p className="max-w-prose text-muted">
              There are none yet. A strategy is one of your files, with its own settings, pairs and
              budget. The same file can be used more than once.
            </p>
          ) : (
            <ul>
              {data.strategies.map((strategy) => (
                <OneStrategy key={strategy.id} strategy={strategy} />
              ))}
            </ul>
          )}
        </Pane>
        <Files data={data} />
      </div>
    </Page>
  );
}

function OneStrategy({ strategy }: { strategy: Strategy }) {
  const { id, name, file, budget, used, next_run_at: next } = strategy;
  return (
    <li className="grid gap-3 border-t border-rule py-4">
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0">
          <h3 className="text-title font-semibold">
            <Link
              to="/strategies/$strategy"
              params={{ strategy: `${id}` }}
              className="underline decoration-rule underline-offset-4 hover:decoration-ink"
            >
              {name}
            </Link>
          </h3>
          <p className="text-small text-muted">
            {file}.py. {every(strategy.run_every)}
            {next ? `, next on ${formatMoment(next)}` : ""}.
          </p>
        </div>
        <OnOff strategy={strategy} />
      </div>
      {strategy.problem ? <Attention>{strategy.problem}</Attention> : null}
      <dl className="flex flex-wrap gap-x-8 gap-y-2">
        <div className="min-w-44">
          <dt className="text-small text-muted">
            {budget === null ? "Used, without a budget" : "Used of its budget"}
          </dt>
          <dd className="grid gap-1.5">
            {formatMoney(used)}
            {budget === null ? "" : ` of ${formatMoney(budget)}`}
            {budget === null ? null : <Used label="Budget" amount={used} limit={budget} />}
          </dd>
        </div>
        <div>
          <dt className="text-small text-muted">Open positions</dt>
          <dd>{openOf(strategy)}</dd>
        </div>
        <div>
          <dt className="text-small text-muted">Realised so far</dt>
          <dd>
            <Change value={strategy.realised} />
          </dd>
        </div>
      </dl>
      <Pairs strategy={strategy} />
    </li>
  );
}

function Pairs({ strategy }: { strategy: Strategy }) {
  return (
    <ul className="max-w-160">
      {strategy.pairs.map((pair) => (
        <li
          key={pair.symbol}
          className="flex items-start justify-between gap-4 border-t border-rule/60 py-1.5"
        >
          <div className="min-w-0">
            <p>{pair.symbol}</p>
            {pair.reason ? <p className="text-small text-attention">{pair.reason}</p> : null}
            {pair.last_run ? (
              <p className="text-small text-muted">
                <RunLink run={pair.last_run.id}>{formatMoment(pair.last_run.scheduled_at)}</RunLink>
                {": "}
                <Answer of={pair.last_run} />
              </p>
            ) : null}
          </div>
          <PairSwitch strategy={strategy} pair={pair} />
        </li>
      ))}
    </ul>
  );
}

function Answer({ of: { error, signals } }: { of: LastRun }) {
  if (error) return <span className="text-attention">{error}</span>;
  const lines = signals.map((signal) => `${nameOfSignal(signal)}. ${signal.reason}`);
  return <span className="whitespace-pre-line">{lines.join("\n") || "Not finished"}</span>;
}

function Files({ data: { files, strategies } }: { data: Strategies }) {
  return (
    <Pane aria-labelledby="files">
      <h2 id="files" className="pb-2 font-semibold">
        Your files
      </h2>
      <p className="pb-3 text-muted">
        Python files from the <code>strategies</code> folder of this app. Its <code>README.md</code>{" "}
        explains how to write one. A new file shows up here by itself.
      </p>
      {files.length === 0 ? (
        <p className="border-t border-rule py-2 text-muted">There is no file yet.</p>
      ) : (
        <ul>
          {files.map((file) => (
            <OneFile
              key={file.name}
              file={file}
              uses={strategies.filter((strategy) => strategy.file === file.name).length}
            />
          ))}
        </ul>
      )}
    </Pane>
  );
}

function OneFile({ file, uses }: { file: StrategyFile; uses: number }) {
  return (
    <li className="border-t border-rule py-2">
      <p>{file.name}.py</p>
      {file.error ? (
        <p className="text-small break-words text-attention">{file.error}</p>
      ) : (
        <p className="text-small text-muted">
          {file.description?.split("\n\n")[0] ?? "It has no description."}
        </p>
      )}
      {uses > 0 ? (
        <p className="text-small text-muted">
          Used by {uses === 1 ? "one strategy" : `${uses} strategies`}
        </p>
      ) : null}
    </li>
  );
}
