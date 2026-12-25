/** Turns something on or off at once, without saving a form. */
export function Switch({
  label,
  isOn,
  isDisabled = false,
  onChange,
}: {
  label: string;
  isOn: boolean;
  isDisabled?: boolean;
  onChange: (isOn: boolean) => void;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-label={label}
      aria-checked={isOn}
      disabled={isDisabled}
      onClick={() => onChange(!isOn)}
      className="group -my-2 py-2 disabled:opacity-60"
    >
      <span className="block h-5 w-9 rounded-full border border-muted p-0.5 group-aria-checked:border-accent group-aria-checked:bg-accent">
        <span className="block size-3.5 rounded-full bg-muted transition-transform group-aria-checked:translate-x-4 group-aria-checked:bg-ground" />
      </span>
    </button>
  );
}
