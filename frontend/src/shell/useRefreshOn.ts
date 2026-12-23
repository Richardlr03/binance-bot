import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";

/** Asks for everything again when this changes, because one change often leads to others. */
export function useRefreshOn(state: string): void {
  const queryClient = useQueryClient();
  const lastState = useRef(state);
  useEffect(() => {
    if (lastState.current === state) return;
    lastState.current = state;
    void queryClient.invalidateQueries();
  }, [state, queryClient]);
}
