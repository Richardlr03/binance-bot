import { type ComponentProps, type ReactNode, useId } from "react";

const BOX =
  "w-full rounded border border-rule bg-ground px-3 py-2 text-ink aria-invalid:border-loss";

interface Around {
  label: string;
  hint?: ReactNode;
  /** What is wrong with it. */
  problem?: string | undefined;
}

export function Field({
  label,
  hint,
  problem,
  className = "",
  ...input
}: ComponentProps<"input"> & Around) {
  const noteId = useId();
  return (
    <div className="grid content-start gap-1.5">
      <label className="grid gap-1.5">
        <span className="text-muted">{label}</span>
        <input
          required
          aria-describedby={hint || problem ? noteId : undefined}
          aria-invalid={problem ? true : undefined}
          className={`${BOX} ${className}`}
          {...input}
        />
      </label>
      <Note id={noteId} hint={hint} problem={problem} />
    </div>
  );
}

export function Choice({ label, hint, problem, ...select }: ComponentProps<"select"> & Around) {
  const noteId = useId();
  return (
    <div className="grid content-start gap-1.5">
      <label className="grid gap-1.5">
        <span className="text-muted">{label}</span>
        <select
          aria-describedby={hint || problem ? noteId : undefined}
          aria-invalid={problem ? true : undefined}
          className={BOX}
          {...select}
        />
      </label>
      <Note id={noteId} hint={hint} problem={problem} />
    </div>
  );
}

function Note({ id, hint, problem }: Omit<Around, "label"> & { id: string }) {
  if (!hint && !problem) return null;
  return (
    <div id={id} className="text-small text-muted">
      {problem ? <p className="text-loss">{problem}</p> : null}
      {hint}
    </div>
  );
}

/** Every code from the authenticator app works once. */
export function CodeField(input: ComponentProps<"input">) {
  return (
    <Field
      label="Code from your authenticator app"
      name="code"
      inputMode="numeric"
      autoComplete="one-time-code"
      minLength={6}
      maxLength={12}
      {...input}
    />
  );
}
