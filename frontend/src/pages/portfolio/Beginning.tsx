import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { startAgain } from "../../api/portfolio";
import { formatMoment } from "../../lib/dates";
import { Pane } from "../../shell/Frame";
import { Button } from "../../ui/Button";
import { Failure } from "../../ui/Notice";

/** Only for Demo Trading. The coins you get there, and a reset, leave no record on Binance. */
export function Beginning({ since, isConnected }: { since: string; isConnected: boolean }) {
  return (
    <Pane aria-labelledby="beginning" className="last:grow">
      <h2 id="beginning" className="pb-2 font-semibold">
        Where your history begins
      </h2>
      <div className="grid max-w-prose gap-3 text-muted">
        <p>
          On <span className="text-ink">{formatMoment(since)}</span>, with the virtual coins you had
          at that moment. What you traded before is part of those coins, so it is not counted again.
        </p>
        {isConnected ? <StartAgain /> : null}
      </div>
    </Pane>
  );
}

function StartAgain() {
  const [isAsking, setIsAsking] = useState(false);
  const queryClient = useQueryClient();
  const attempt = useMutation({
    mutationFn: startAgain,
    onSuccess: () => queryClient.invalidateQueries(),
  });
  if (!isAsking) {
    return (
      <>
        <p>When you reset your virtual funds on Binance, start again here too.</p>
        <div>
          <Button look="plain" className="text-ink" onClick={() => setIsAsking(true)}>
            Start again
          </Button>
        </div>
      </>
    );
  }
  return (
    <div className="grid gap-3 border-t border-rule pt-3 text-ink">
      <p>
        Your trades until now will not count any more, and a new history begins with the coins you
        have now. This cannot be undone.
      </p>
      <Failure error={attempt.error} />
      <div className="flex gap-2">
        <Button look="main" disabled={attempt.isPending} onClick={() => attempt.mutate()}>
          Start again
        </Button>
        <Button onClick={() => setIsAsking(false)}>Cancel</Button>
      </div>
    </div>
  );
}
