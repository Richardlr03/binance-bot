import { type ReactNode, useEffect, useRef } from "react";

const BOX = "rounded border border-rule bg-ground px-2 py-1 text-ink pointer-coarse:py-2";
const LABEL = "flex items-center gap-2 text-small text-muted";

/** A small list to choose one thing from. */
export function Pick({
  label,
  value,
  onPick,
  children,
}: {
  label: string;
  value: string;
  onPick: (value: string) => void;
  /** Its options. */
  children: ReactNode;
}) {
  return (
    <label className={LABEL}>
      {label}
      <select value={value} onChange={(event) => onPick(event.currentTarget.value)} className={BOX}>
        {children}
      </select>
    </label>
  );
}

/** Something that is on or off. */
export function Tick({
  label,
  isOn,
  onChange,
}: {
  label: string;
  isOn: boolean;
  onChange: (isOn: boolean) => void;
}) {
  return (
    <label className={`${LABEL} pointer-coarse:py-2`}>
      <input
        type="checkbox"
        checked={isOn}
        onChange={(event) => onChange(event.currentTarget.checked)}
        className="size-4 accent-accent"
      />
      {label}
    </label>
  );
}

/** How long you can pause while typing before the search begins. */
const PAUSE = 300;

export function SearchField({
  label,
  value,
  onSearch,
}: {
  label: string;
  value: string;
  onSearch: (words: string) => void;
}) {
  const field = useRef<HTMLInputElement>(null);
  const waiting = useRef<number>(undefined);
  const search = () => {
    window.clearTimeout(waiting.current);
    onSearch(field.current?.value.trim() ?? "");
  };
  useEffect(() => {
    // Something else changed it, such as the back button. While you type, your text stays.
    if (field.current && field.current !== document.activeElement) field.current.value = value;
  }, [value]);
  // Nothing may still happen when you have already gone to another page.
  useEffect(() => () => window.clearTimeout(waiting.current), []);
  return (
    <search className="max-w-90 grow basis-64">
      <form
        onSubmit={(event) => {
          event.preventDefault();
          search();
        }}
      >
        <input
          ref={field}
          type="search"
          aria-label={label}
          placeholder={label}
          defaultValue={value}
          maxLength={100}
          onChange={() => {
            window.clearTimeout(waiting.current);
            waiting.current = window.setTimeout(search, PAUSE);
          }}
          className={`${BOX} w-full text-small`}
        />
      </form>
    </search>
  );
}
