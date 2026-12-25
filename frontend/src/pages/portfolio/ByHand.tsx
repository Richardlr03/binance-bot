import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import {
  addEntry,
  type EntryByHand,
  type EntryType,
  type NewEntry,
  removeEntry,
} from "../../api/portfolio";
import { formatMoment } from "../../lib/dates";
import { Pane } from "../../shell/Frame";
import { Button } from "../../ui/Button";
import { Choice, Field } from "../../ui/Field";
import { Failure } from "../../ui/Notice";
import { signed } from "./Check";

const TYPES: Record<EntryType, { name: string; comesIn: boolean; goesOut: boolean }> = {
  deposit: { name: "Coins came in", comesIn: true, goesOut: false },
  withdrawal: { name: "Coins went out", comesIn: false, goesOut: true },
  reward: { name: "Interest or an airdrop", comesIn: true, goesOut: false },
  convert: { name: "One coin became another", comesIn: true, goesOut: true },
};

/** Fills what Binance cannot supply. These entries always stay marked as yours. */
export function ByHand({ entries }: { entries: EntryByHand[] }) {
  const [isAdding, setIsAdding] = useState(false);
  return (
    <Pane aria-labelledby="by-hand">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-2 pb-2">
        <h2 id="by-hand" className="font-semibold">
          Added by you
        </h2>
        {isAdding ? null : (
          <Button look="plain" onClick={() => setIsAdding(true)}>
            Add an entry
          </Button>
        )}
      </div>
      <p className="max-w-prose text-muted">
        When Binance cannot supply something that you know about, you can add it here. Importing a
        statement file from Binance is not built yet: its layout is not documented, so that needs
        one real file to work from.
      </p>
      {isAdding ? <EntryForm onDone={() => setIsAdding(false)} /> : null}
      {entries.length > 0 ? (
        <ul className="mt-3">
          {entries.map((entry) => (
            <Entry key={entry.id} entry={entry} />
          ))}
        </ul>
      ) : null}
    </Pane>
  );
}

function Entry({ entry }: { entry: EntryByHand }) {
  const queryClient = useQueryClient();
  const removal = useMutation({
    mutationFn: removeEntry,
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["portfolio"] }),
  });
  return (
    <li className="flex items-start justify-between gap-4 border-t border-rule py-2">
      <div className="min-w-0">
        <p>
          {TYPES[entry.type].name}:{" "}
          {entry.amounts.map(({ asset, amount }) => `${signed(amount)} ${asset}`).join(", ")}
        </p>
        <p className="text-small break-words text-muted">
          {formatMoment(entry.occurred_at)}
          {entry.note ? `. ${entry.note}` : ""}
        </p>
        <Failure error={removal.error} />
      </div>
      <Button onClick={() => removal.mutate(entry.id)} disabled={removal.isPending}>
        Remove
      </Button>
    </li>
  );
}

function EntryForm({ onDone }: { onDone: () => void }) {
  const [type, setType] = useState<EntryType>("deposit");
  const queryClient = useQueryClient();
  const addition = useMutation({
    mutationFn: addEntry,
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["portfolio"] });
      onDone();
    },
  });
  const { comesIn, goesOut } = TYPES[type];
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    addition.mutate(readForm(new FormData(event.currentTarget), type));
  };
  return (
    <form onSubmit={submit} className="my-4 grid max-w-xl gap-4 border-y border-rule py-4">
      <div className="grid gap-4 sm:grid-cols-2">
        <Choice
          label="What happened"
          value={type}
          onChange={(event) => setType(event.currentTarget.value as EntryType)}
        >
          {Object.entries(TYPES).map(([value, { name }]) => (
            <option key={value} value={value}>
              {name}
            </option>
          ))}
        </Choice>
        <Field
          label="When, on your own clock"
          name="occurred_at"
          type="datetime-local"
          // Otherwise the browser accepts years of six digits.
          max="9999-12-31T23:59"
        />
      </div>
      {goesOut ? <AmountFields name="given" amount="Amount that went out" /> : null}
      {comesIn ? <AmountFields name="received" amount="Amount that came in" /> : null}
      <Field label="Note, if you like" name="note" required={false} maxLength={300} />
      <Failure error={addition.error} />
      <div className="flex gap-2">
        <Button type="submit" look="main" disabled={addition.isPending}>
          Add
        </Button>
        <Button onClick={onDone}>Cancel</Button>
      </div>
    </form>
  );
}

function AmountFields({ name, amount }: { name: "given" | "received"; amount: string }) {
  return (
    <div className="grid gap-4 sm:grid-cols-2">
      <Field
        label={amount}
        name={`${name} amount`}
        inputMode="decimal"
        autoComplete="off"
        pattern="\d+(\.\d+)?"
        title="Only digits, with a point for the decimals, such as 1234.5"
      />
      <Field
        label="Coin"
        name={`${name} asset`}
        autoCapitalize="characters"
        autoComplete="off"
        maxLength={30}
        placeholder="Such as BTC"
      />
    </div>
  );
}

export function readForm(form: FormData, type: EntryType): NewEntry {
  const amount = (name: string) => ({
    asset: String(form.get(`${name} asset`)),
    amount: String(form.get(`${name} amount`)),
  });
  return {
    type,
    // The field has no time zone, so the browser reads it on its own clock.
    occurred_at: new Date(String(form.get("occurred_at"))).toISOString(),
    ...(TYPES[type].comesIn ? { received: amount("received") } : {}),
    ...(TYPES[type].goesOut ? { given: amount("given") } : {}),
    note: String(form.get("note") ?? ""),
  };
}
