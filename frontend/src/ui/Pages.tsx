import { useRef } from "react";
import { Button } from "./Button";

/** Leads to the other pages of a long list, and shows nothing when there is only one. */
export function Pages({
  page,
  size,
  total,
  onChoose,
  isFurtherDown = false,
}: {
  page: number;
  size: number;
  total: number;
  onChoose: (page: number) => void;
  /** There is something else above the list. */
  isFurtherDown?: boolean;
}) {
  const self = useRef<HTMLElement>(null);
  const last = Math.max(1, Math.ceil(total / size));
  if (last === 1 && page === 1) return null;
  const go = (to: number) => {
    onChoose(to);
    if (isFurtherDown) self.current?.closest("section")?.scrollIntoView();
    else window.scrollTo({ top: 0 });
  };
  return (
    <nav
      ref={self}
      aria-label="More rows"
      className="flex items-center gap-3 border-t border-rule pt-3"
    >
      <Button look="plain" disabled={page <= 1} onClick={() => go(Math.min(page - 1, last))}>
        Newer
      </Button>
      <Button look="plain" disabled={page >= last} onClick={() => go(page + 1)}>
        Older
      </Button>
      <p className="text-muted">
        Page {page.toLocaleString("en-US")} of {last.toLocaleString("en-US")}
      </p>
    </nav>
  );
}
