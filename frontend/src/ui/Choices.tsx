import { Button } from "./Button";

interface Option<Value extends string> {
  value: Value;
  /** What is written on it. */
  name: string;
  /** For a name that is too short to understand without seeing the page. */
  label?: string;
}

/** A few buttons next to each other, of which one is chosen. */
export function Choices<Value extends string>({
  label,
  options,
  chosen,
  onChoose,
}: {
  label: string;
  options: readonly Option<Value>[];
  chosen: Value | null;
  onChoose: (value: Value) => void;
}) {
  return (
    // biome-ignore lint/a11y/useSemanticElements: a fieldset looks different in every browser.
    <div role="group" aria-label={label} className="-mx-2.5 flex gap-0.5 text-small">
      {options.map((option) => (
        <Button
          key={option.value}
          aria-label={option.label}
          aria-pressed={option.value === chosen}
          onClick={() => onChoose(option.value)}
        >
          {option.name}
        </Button>
      ))}
    </div>
  );
}
