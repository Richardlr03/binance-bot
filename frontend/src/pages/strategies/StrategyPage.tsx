import { keepPreviousData, useQuery, useSuspenseQuery } from "@tanstack/react-query";
import { useNavigate, useParams, useSearch } from "@tanstack/react-router";
import { useState } from "react";
import { type Run, runsQuery } from "../../api/bot";
import {
  changeStrategy,
  deleteStrategy,
  type Strategy,
  type StrategyFile,
  strategiesQuery,
} from "../../api/strategies";
import { useChange } from "../../api/useChange";
import { formatMoment } from "../../lib/dates";
import { formatMoney } from "../../lib/money";
import { Page, Pane } from "../../shell/Frame";
import { Button } from "../../ui/Button";
import { Choices } from "../../ui/Choices";
import { Pick } from "../../ui/Filters";
import { Attention, Failure } from "../../ui/Notice";
import { Pages } from "../../ui/Pages";
import { Row } from "../../ui/Sum";
import { type Column, Table } from "../../ui/Table";
import { RunLink, RunOnPhone, Signal, Told } from "../bot/Last";
import { every, LIMITS, outcomeOfRun } from "../bot/words";
import { UNITS_OF_LIMITS } from "../risk/limits";
import { Description } from "./NewStrategyPage";
import { StrategyForm } from "./StrategyForm";
import type { RunSearch } from "./search";
import { OnOff } from "./switches";
import { labelOf, written } from "./values";

export function StrategyPage() {
  const { data, error } = useSuspenseQuery(strategiesQuery);
  const { strategy: wanted } = useParams({ from: "/signed-in/strategies/$strategy" });
  const strategy = data.strategies.find(({ id }) => `${id}` === wanted);
  if (!strategy) {
    return (
      <Page title="Strategy">
        <Pane className="grow">
          <p className="text-muted">
            This strategy does not exist any more. What it did is still in the order history.
          </p>
        </Pane>
      </Page>
    );
  }
  const file = data.files.find(({ name }) => name === strategy.file);
  return (
    <Page title={strategy.name}>
      {error || strategy.problem ? (
        <Pane className="grid gap-3">
          {error ? <Attention>{error.message}</Attention> : null}
          {strategy.problem ? <Attention>{strategy.problem}</Attention> : null}
        </Pane>
      ) : null}
      <div className="grid grow gap-px xl:grid-cols-[minmax(0,1fr)_26rem]">
        <Runs strategy={strategy} />
        <Settings key={strategy.id} strategy={strategy} file={file} />
      </div>
    </Page>
  );
}

// --- Settings ---

function Settings({ strategy, file }: { strategy: Strategy; file: StrategyFile | undefined }) {
  const [isChanging, setIsChanging] = useState(false);
  const canChange = file?.error === null;
  return (
    <Pane aria-labelledby="settings" className="order-first xl:order-none">
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 pb-3">
        <h2 id="settings" className="font-semibold">
          Settings
        </h2>
        {isChanging ? null : <OnOff strategy={strategy} />}
      </div>
      {isChanging && file ? (
        <StrategyForm
          key={`${strategy.version} ${file.code_hash}`}
          file={file}
          strategy={strategy}
          saveName="Save"
          save={(entered, code) =>
            changeStrategy(strategy.id, code === undefined ? entered : { ...entered, code })
          }
          onDone={() => setIsChanging(false)}
          onCancel={() => setIsChanging(false)}
        />
      ) : (
        <>
          <Shown strategy={strategy} file={file} />
          {strategy.code_changed && canChange ? (
            <p className="pt-3 text-attention">
              To accept the new code of {strategy.file}.py, change the settings if you like and save
              them.
            </p>
          ) : null}
          <div className="flex flex-wrap gap-2 pt-4">
            <Button look="plain" onClick={() => setIsChanging(true)} disabled={!canChange}>
              Change
            </Button>
            <Delete strategy={strategy} />
          </div>
        </>
      )}
    </Pane>
  );
}

function Shown({ strategy, file }: { strategy: Strategy; file: StrategyFile | undefined }) {
  const limits = Object.entries(strategy.risk_limits) as [keyof typeof LIMITS, string][];
  return (
    <>
      <Description of={file?.description ?? null} />
      <dl className="pt-2">
        <Row name="File">{strategy.file}.py</Row>
        <Row name="Runs">{every(strategy.run_every)}</Row>
        <Row name="Next run">
          {strategy.next_run_at ? formatMoment(strategy.next_run_at) : "None at the moment"}
        </Row>
        <Row name="Pairs">{strategy.pairs.map(({ symbol }) => symbol).join(", ")}</Row>
        {Object.entries(strategy.parameters).map(([name, value]) => (
          <Row key={name} name={labelOf(name, file?.fields)}>
            {written(value)}
          </Row>
        ))}
        <Row name="Budget">
          {strategy.budget === null ? "None" : `${formatMoney(strategy.budget)} USDT`}
        </Row>
        {limits.map(([name, value]) => (
          <Row key={name} name={`${LIMITS[name]}, its own`}>
            {value} {UNITS_OF_LIMITS[name]}
          </Row>
        ))}
        <Row name="Saved">
          {formatMoment(strategy.saved_at)}, version {strategy.version}
        </Row>
      </dl>
    </>
  );
}

function Delete({ strategy }: { strategy: Strategy }) {
  const [isAsking, setIsAsking] = useState(false);
  const navigate = useNavigate();
  const removal = useChange(
    () => deleteStrategy(strategy.id),
    () => navigate({ to: "/strategies" }),
  );
  if (!isAsking) {
    return <Button onClick={() => setIsAsking(true)}>Delete</Button>;
  }
  return (
    <div className="grid w-full gap-3 border-t border-rule pt-4">
      <p>
        It stops trading for good. Its past orders and results stay, but you cannot switch it on
        again.
      </p>
      <Failure error={removal.error} />
      <div className="flex gap-2">
        <Button look="main" onClick={() => removal.mutate()} disabled={removal.isPending}>
          Delete {strategy.name}
        </Button>
        <Button onClick={() => setIsAsking(false)}>Cancel</Button>
      </div>
    </div>
  );
}

// --- What it did ---

const KINDS = [
  { value: "all", name: "All runs" },
  { value: "signals", name: "Buy and sell" },
  { value: "problems", name: "Failed" },
] as const;

const COLUMNS: Column<Run>[] = [
  {
    name: "When",
    show: (run) => (
      <span className="font-normal">
        <RunLink run={run.id}>{formatMoment(run.scheduled_at)}</RunLink>
      </span>
    ),
  },
  { name: "Signal", isText: true, show: (run) => <Signal of={run} /> },
  { name: "What came of it", isText: true, show: (run) => <Told outcome={outcomeOfRun(run)} /> },
];

function Runs({ strategy }: { strategy: Strategy }) {
  const search = useSearch({ from: "/signed-in/strategies/$strategy" });
  const navigate = useNavigate({ from: "/strategies/$strategy" });
  const { data, error, isPlaceholderData } = useQuery({
    ...runsQuery({ strategy: strategy.id, ...search }),
    placeholderData: keepPreviousData,
  });
  const change = (part: RunSearch) =>
    void navigate({ search: (now) => ({ ...now, page: undefined, ...part }), replace: true });
  return (
    <div className="flex min-w-0 flex-col" aria-busy={isPlaceholderData}>
      <Pane aria-labelledby="runs" className="grow">
        <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 pb-3">
          <h2 id="runs" className="font-semibold">
            Its runs
          </h2>
          <Choices
            label="Which runs"
            options={KINDS}
            chosen={search.kind ?? "all"}
            onChoose={(kind) => change({ kind: kind === "all" ? undefined : kind })}
          />
          {strategy.pairs.length > 1 ? (
            <Pick
              label="Pair"
              value={search.symbol ?? ""}
              onPick={(symbol) => change({ symbol: symbol || undefined })}
            >
              <option value="">All</option>
              {strategy.pairs.map(({ symbol }) => (
                <option key={symbol}>{symbol}</option>
              ))}
            </Pick>
          ) : null}
        </div>
        <Failure error={error} />
        {data && data.total > 0 ? (
          <Table
            columns={COLUMNS}
            rows={data.rows}
            keyOf={({ id }) => id}
            narrow={(run) => <RunOnPhone run={run} />}
          />
        ) : null}
        {data?.total === 0 ? (
          <p className="text-muted">
            {search.kind || search.symbol ? "No run matches." : "It has not run yet."}
          </p>
        ) : null}
        {data === null ? <p className="text-muted">It has not run yet.</p> : null}
        {data ? (
          <Pages
            page={search.page ?? 1}
            size={data.page_size}
            total={data.total}
            onChoose={(page) => change({ page: page > 1 ? page : undefined })}
          />
        ) : null}
      </Pane>
    </div>
  );
}
