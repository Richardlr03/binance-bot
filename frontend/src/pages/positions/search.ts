import type { PositionSide } from "../../api/bot";
import { numberIn, oneOf, pageIn } from "../../lib/address";
import { SIDES } from "../bot/words";

/** What the address says about the closed positions. What is not there matches all of them. */
export interface ClosedSearch {
  strategy?: number | undefined;
  side?: PositionSide | undefined;
  page?: number | undefined;
}

/** Always sets everything, because the router keeps what the address says about the rest. */
export function readClosed(search: Record<string, unknown>): Required<ClosedSearch> {
  return {
    strategy: numberIn(search.strategy, 1),
    side: oneOf(SIDES, search.side),
    page: pageIn(search.page),
  };
}
