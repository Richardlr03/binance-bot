import { type ComponentProps, type ReactNode, useId } from "react";

const BOX = "w-full rounded border border-rule bg-ground px-3 py-2 text-ink";

export function Field({
  label,
  hint,
  className = "",
  ...input
}: ComponentProps<"input"> & { label: string; hint?: ReactNode }) {
  const hintId = useId();
  return (
    <div className="grid gap-1.5">
      <label className="grid gap-1.5">
        <span className="text-muted">{label}</span>
        <input
          required
          aria-describedby={hint ? hintId : undefined}
          className={`${BOX} ${className}`}
          {...input}
        />
      </label>
      {hint ? (
        <p id={hintId} className="text-small text-muted">
          {hint}
        </p>
      ) : null}
    </div>
  );
}

export function Choice({ label, ...select }: ComponentProps<"select"> & { label: string }) {
  return (
    <label className="grid gap-1.5">
      <span className="text-muted">{label}</span>
      <select className={BOX} {...select} />
    </label>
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
