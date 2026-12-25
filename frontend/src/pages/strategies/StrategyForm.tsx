import { useSuspenseQuery } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { ApiError } from "../../api/client";
import type { LimitName } from "../../api/risk";
import {
  type EnteredStrategy,
  type Interval,
  type SettingField,
  type SettingValue,
  type Strategy,
  type StrategyFile,
  strategiesQuery,
} from "../../api/strategies";
import { useChange } from "../../api/useChange";
import { Button } from "../../ui/Button";
import { Choice, CodeField, Field } from "../../ui/Field";
import { Failure } from "../../ui/Notice";
import { every, LIMITS } from "../bot/words";
import { UNITS_OF_LIMITS } from "../risk/limits";
import { PairPicker } from "./PairPicker";

interface StrategyFormProps {
  file: StrategyFile;
  /** Null for a new one. */
  strategy: Strategy | null;
  /** `code` is only there when the server asked for it. */
  save: (entered: EnteredStrategy, code: string | undefined) => Promise<unknown>;
  saveName: string;
  onDone: () => void;
  onCancel?: () => void;
}

export function StrategyForm({
  file,
  strategy,
  save,
  saveName,
  onDone,
  onCancel,
}: StrategyFormProps) {
  const {
    data: { intervals },
  } = useSuspenseQuery(strategiesQuery);
  const [pairs, setPairs] = useState(() => strategy?.pairs.map(({ symbol }) => symbol) ?? []);
  const attempt = useChange(
    ({ entered, code }: { entered: EnteredStrategy; code: string | undefined }) =>
      save(entered, code),
    onDone,
  );
  const failure = attempt.error instanceof ApiError ? attempt.error : null;
  const problems = failure?.problems ?? {};
  // Once it was asked for, the field stays until the form is saved.
  const [needsCode, setNeedsCode] = useState(false);
  if (failure?.status === 428 && !needsCode) setNeedsCode(true);
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const code = form.get("code");
    attempt.mutate({
      entered: readForm(form, file, pairs),
      code: typeof code === "string" ? code : undefined,
    });
  };
  return (
    <form onSubmit={submit} className="grid max-w-2xl gap-6">
      <div className="grid gap-4 sm:grid-cols-2">
        <Field
          label="Name"
          name="name"
          defaultValue={strategy?.name ?? ""}
          maxLength={60}
          autoComplete="off"
          problem={problems.name}
        />
        <Choice
          label="Runs"
          name="run_every"
          defaultValue={strategy?.run_every ?? ""}
          required
          problem={problems.run_every}
          hint="At every full interval, in UTC."
        >
          <option value="" disabled>
            Choose how often
          </option>
          {intervals.map((interval: Interval) => (
            <option key={interval} value={interval}>
              {every(interval)}
            </option>
          ))}
        </Choice>
      </div>
      {file.fields.length > 0 ? (
        <fieldset className="grid gap-4 sm:grid-cols-2">
          <legend className="pb-3 font-medium">Settings of {file.name}.py</legend>
          {file.fields.map((field) => (
            <Setting
              key={field.name}
              field={field}
              value={startOf(field, strategy)}
              problem={problems[`parameters.${field.name}`]}
            />
          ))}
        </fieldset>
      ) : null}
      <PairPicker chosen={pairs} onChange={setPairs} problem={problems.pairs} />
      <Field
        label="Budget in USDT, if you want one"
        name="budget"
        inputMode="decimal"
        autoComplete="off"
        required={false}
        defaultValue={strategy?.budget ?? ""}
        problem={problems.budget}
        className="max-w-64"
        hint="The most that its open longs and shorts may be worth together, counted when each one opens. Closing one frees its part again. Without a budget, only your limits count."
      />
      <OwnLimits limits={strategy?.risk_limits ?? {}} problems={problems} />
      {needsCode ? <CodeField autoFocus /> : null}
      <Failure error={attempt.error} />
      <div className="flex gap-2">
        <Button type="submit" look="main" disabled={attempt.isPending}>
          {saveName}
        </Button>
        {onCancel ? <Button onClick={onCancel}>Cancel</Button> : null}
      </div>
    </form>
  );
}

/** What it was saved with, or the default of the file for something new. */
function startOf(field: SettingField, strategy: Strategy | null): SettingValue {
  return strategy?.parameters[field.name] ?? (field.has_default ? field.default : null);
}

function Setting({
  field,
  value,
  problem,
}: {
  field: SettingField;
  value: SettingValue;
  problem: string | undefined;
}) {
  const { label, help, kind, optional } = field;
  const name = `parameters.${field.name}`;
  if (kind === "yes or no" || kind === "choice") {
    const options = kind === "choice" ? field.choices.map(String) : ["yes", "no"];
    const given = typeof value === "boolean" ? (value ? "yes" : "no") : `${value ?? ""}`;
    return (
      <Choice
        label={label}
        name={name}
        defaultValue={given}
        required={!optional}
        hint={help}
        problem={problem}
      >
        <option value="" disabled={!optional}>
          {optional ? "None" : "Choose one"}
        </option>
        {options.map((option) => (
          <option key={option}>{option}</option>
        ))}
      </Choice>
    );
  }
  return (
    <Field
      label={label}
      name={name}
      inputMode={kind === "text" ? "text" : kind === "number" ? "decimal" : "numeric"}
      autoComplete="off"
      required={!optional && !(kind === "text" && field.default === "")}
      defaultValue={`${value ?? ""}`}
      hint={[help, rangeOf(field)].filter(Boolean).join(" ")}
      problem={problem}
    />
  );
}

/** "At least 1, less than 50." */
export function rangeOf(field: SettingField): string {
  const parts = [
    field.at_least && `at least ${field.at_least}`,
    field.more_than && `more than ${field.more_than}`,
    field.at_most && `at most ${field.at_most}`,
    field.less_than && `less than ${field.less_than}`,
  ].filter(Boolean);
  const text = parts.join(", ");
  return text && `${text.charAt(0).toUpperCase()}${text.slice(1)}.`;
}

function OwnLimits({
  limits,
  problems,
}: {
  limits: Strategy["risk_limits"];
  problems: Readonly<Record<string, string>>;
}) {
  const names = Object.keys(LIMITS) as LimitName[];
  const isOpen =
    Object.keys(limits).length > 0 || names.some((name) => problems[`risk_limits.${name}`]);
  return (
    <details open={isOpen}>
      <summary className="cursor-pointer font-medium">Tighter limits for this strategy</summary>
      <p className="max-w-prose py-3 text-muted">
        Leave a field empty to follow your general limits. If one of these is looser than the
        general one, the general one still counts.
      </p>
      <div className="grid gap-4 sm:grid-cols-2">
        {names.map((name) => (
          <Field
            key={name}
            label={`${LIMITS[name]}${UNITS_OF_LIMITS[name] ? `, ${UNITS_OF_LIMITS[name]}` : ""}`}
            name={`risk_limits.${name}`}
            inputMode="decimal"
            autoComplete="off"
            required={false}
            defaultValue={limits[name] ?? ""}
            problem={problems[`risk_limits.${name}`]}
          />
        ))}
      </div>
    </details>
  );
}

export function readForm(form: FormData, file: StrategyFile, pairs: string[]): EnteredStrategy {
  const text = (name: string) => String(form.get(name) ?? "").trim();
  const parameters = file.fields.map(({ name, kind }): [string, SettingValue] => {
    const value = text(`parameters.${name}`);
    if (kind === "yes or no") return [name, value === "" ? null : value === "yes"];
    return [name, value];
  });
  const limits = (Object.keys(LIMITS) as LimitName[])
    .map((name) => [name, text(`risk_limits.${name}`)] as const)
    .filter(([, value]) => value !== "");
  return {
    name: text("name"),
    parameters: Object.fromEntries(parameters),
    run_every: text("run_every"),
    pairs,
    code_hash: file.code_hash ?? "",
    budget: text("budget") || null,
    risk_limits: Object.fromEntries(limits),
  };
}
