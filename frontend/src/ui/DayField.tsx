import { type ChangeEvent, useState } from "react";

/** Binance opened then, so nothing in an account can be older. */
const LAUNCH = "2017-07-14";

interface DayFieldProps {
  label: string;
  /** Such as "2026-10-14". Empty when any day is fine. */
  day: string;
  first?: string;
  last?: string;
  onChoose: (day: string | undefined) => void;
}

export function DayField({
  label,
  day,
  first = LAUNCH,
  last = "2099-12-31",
  onChoose,
}: DayFieldProps) {
  // Someone who types 2026 goes through the years 2, 20 and 202, and those are left alone.
  const [typed, setTyped] = useState<string | null>(null);
  const change = ({ currentTarget: field }: ChangeEvent<HTMLInputElement>) => {
    setTyped(field.value);
    const isHalfTyped = field.value === "" && field.validity.badInput;
    const isPossible = field.value === "" || (field.value >= first && field.value <= last);
    if (!isHalfTyped && isPossible) onChoose(field.value || undefined);
  };
  return (
    <label className="flex items-center gap-2 text-small text-muted">
      {label}
      <input
        type="date"
        value={typed ?? day}
        min={first}
        max={last}
        onChange={change}
        onBlur={() => setTyped(null)}
        className="rounded border border-rule bg-ground px-2 py-1 text-ink pointer-coarse:py-2"
      />
    </label>
  );
}
