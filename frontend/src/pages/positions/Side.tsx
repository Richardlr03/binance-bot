import { ArrowDown, ArrowUp } from "lucide-react";
import type { PositionSide } from "../../api/bot";
import { SIDES } from "../bot/words";

const ARROWS = { long: ArrowUp, short: ArrowDown };

/** The arrow shows where the price has to go for a profit. Green and red are for the profit itself. */
export function Side({ of: side, coin }: { of: PositionSide; coin: string }) {
  const Arrow = ARROWS[side];
  return (
    <span className="inline-flex items-center gap-1.5 font-medium">
      <Arrow size={15} aria-hidden="true" className="text-muted" />
      {SIDES[side]} {coin}
    </span>
  );
}
