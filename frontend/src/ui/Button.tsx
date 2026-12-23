import type { ComponentProps } from "react";

const STYLES = {
  main: "bg-accent px-4 py-2 font-semibold text-ground hover:bg-ink disabled:opacity-60",
  plain:
    "border border-rule px-3 py-1.5 pointer-coarse:py-2 hover:bg-raised disabled:opacity-60 disabled:hover:bg-transparent",
  quiet:
    "px-2.5 py-1 pointer-coarse:py-2 text-muted hover:bg-raised hover:text-ink aria-pressed:bg-raised aria-pressed:text-ink",
};

export function Button({
  look = "quiet",
  className = "",
  type = "button",
  ...rest
}: ComponentProps<"button"> & { look?: keyof typeof STYLES }) {
  return <button type={type} className={`rounded ${STYLES[look]} ${className}`} {...rest} />;
}
