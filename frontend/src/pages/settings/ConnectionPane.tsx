import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, type ReactNode, useState } from "react";
import { type Connection, disconnect } from "../../api/binance";
import { botQuery } from "../../api/bot";
import { useIsDemo } from "../../api/status";
import { formatMoment } from "../../lib/dates";
import { formatPercent } from "../../lib/money";
import { Pane } from "../../shell/Frame";
import { Button } from "../../ui/Button";
import { CodeField } from "../../ui/Field";
import { Attention, Failure } from "../../ui/Notice";
import { countOpen } from "../bot/words";
import { Connect } from "./Connect";

export function ConnectionPane({
  connection,
  programIsRunning,
}: {
  connection: Connection;
  programIsRunning: boolean;
}) {
  return (
    <Pane aria-labelledby="connection">
      <h2 id="connection" className="pb-2 font-semibold">
        Binance connection
      </h2>
      {isStored(connection) ? (
        <Stored connection={connection} programIsRunning={programIsRunning} />
      ) : (
        <Connect connection={connection} />
      )}
    </Pane>
  );
}

/** There is a complete key, although it may not work right now. */
export function isStored({ status }: Connection): boolean {
  return status === "checking" || status === "connected" || status === "failing";
}

function Stored({
  connection,
  programIsRunning,
}: {
  connection: Connection;
  programIsRunning: boolean;
}) {
  const { status, reason, account } = connection;
  const isDemo = useIsDemo();
  return (
    <div className="grid gap-4">
      {status === "connected" ? (
        <p>
          {isDemo
            ? "Connected to Demo Trading. The money in this account is virtual."
            : "Connected. This key can read your account and do nothing else."}
        </p>
      ) : null}
      {status === "checking" && programIsRunning ? (
        <p role="status">
          {reason ??
            (isDemo
              ? "Asking Demo Trading about this key."
              : "Asking Binance what this key is allowed to do.")}
        </p>
      ) : null}
      {status === "checking" && !programIsRunning ? (
        <Attention>The key will be checked as soon as the sync program runs.</Attention>
      ) : null}
      {status === "failing" ? (
        <Attention>
          {reason} The app keeps trying. If you changed or deleted the key, disconnect it here and
          connect a new one.
        </Attention>
      ) : null}
      <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-6 gap-y-1.5">
        <Row name="API key">
          Ends in {connection.api_key_last4}
          {connection.key_type === "hmac" ? ", with a secret key" : ", with a key pair"}
        </Row>
        {connection.restricted_to_address !== null ? (
          <Row name="Works from">
            {connection.restricted_to_address
              ? "The internet addresses you listed on Binance"
              : "Any internet address"}
          </Row>
        ) : null}
        {connection.checked_at ? (
          <Row name="Last checked">{formatMoment(connection.checked_at)}</Row>
        ) : null}
        {account && !account.disconnected_at ? (
          <Row name="Connected since">{formatMoment(account.connected_at)}</Row>
        ) : null}
        {account?.maker_fee && account.taker_fee ? (
          <Row name="Your trading fees">
            {formatPercent(account.maker_fee, { decimals: 3 })} as maker,{" "}
            {formatPercent(account.taker_fee, { decimals: 3 })} as taker
          </Row>
        ) : null}
      </dl>
      <Disconnect />
    </div>
  );
}

function Row({ name, children }: { name: string; children: ReactNode }) {
  return (
    <>
      <dt className="text-muted">{name}</dt>
      <dd>{children}</dd>
    </>
  );
}

function Disconnect() {
  const [isAsking, setIsAsking] = useState(false);
  const { data: bot } = useQuery(botQuery);
  const openNow = bot ? countOpen(bot.open.longs, bot.open.shorts) : "";
  const queryClient = useQueryClient();
  const attempt = useMutation({
    mutationFn: disconnect,
    onSuccess: () => queryClient.invalidateQueries(),
  });
  if (!isAsking) {
    return (
      <div>
        <Button look="plain" onClick={() => setIsAsking(true)}>
          Disconnect
        </Button>
      </div>
    );
  }
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    attempt.mutate(String(new FormData(event.currentTarget).get("code")));
  };
  return (
    <form onSubmit={submit} className="grid max-w-sm gap-4 border-t border-rule pt-4">
      <p>
        This deletes the key from this app, and stops the bot and the reading. Your history stays.
        To switch the key off completely, delete it on Binance too.
      </p>
      {openNow ? (
        <Attention>
          The bot still has {openNow} open. Any stop-losses and take-profits stay on Binance, but
          nobody looks after them until you connect a key again.
        </Attention>
      ) : null}
      <CodeField autoFocus />
      <Failure error={attempt.error} />
      <div className="flex gap-2">
        <Button type="submit" look="main" disabled={attempt.isPending}>
          Disconnect
        </Button>
        <Button onClick={() => setIsAsking(false)}>Cancel</Button>
      </div>
    </form>
  );
}
