import { useQuery } from "@tanstack/react-query";
import { X } from "lucide-react";
import { type KeyboardEvent, useId, useState } from "react";
import { type PairsToTrade, pairsQuery } from "../../api/strategies";
import { formatQuantity } from "../../lib/money";
import { Button } from "../../ui/Button";
import { coinOf } from "../orders/outcome";

/** Chooses from the pairs that Binance takes orders for right now. */
export function PairPicker({
  chosen,
  onChange,
  problem,
}: {
  chosen: string[];
  onChange: (pairs: string[]) => void;
  problem?: string | undefined;
}) {
  const { data, error } = useQuery(pairsQuery);
  const pairs = data?.symbols ?? [];
  const [typed, setTyped] = useState("");
  const listId = useId();
  const noteId = useId();
  const wanted = read(typed, pairs);
  const add = () => {
    if (wanted && !chosen.includes(wanted)) onChange([...chosen, wanted].toSorted());
    setTyped("");
  };
  const addOnEnter = (event: KeyboardEvent) => {
    if (event.key !== "Enter") return;
    // Otherwise it would save the whole form.
    event.preventDefault();
    if (wanted) add();
  };
  return (
    <div className="grid content-start gap-1.5">
      <div className="flex items-end gap-2">
        <label className="grid grow gap-1.5">
          <span className="text-muted">Pairs</span>
          <input
            list={listId}
            value={typed}
            onChange={(event) => setTyped(event.currentTarget.value)}
            onKeyDown={addOnEnter}
            autoComplete="off"
            autoCapitalize="characters"
            placeholder="Such as BTCUSDT"
            aria-describedby={noteId}
            aria-invalid={problem ? true : undefined}
            className="w-full rounded border border-rule bg-ground px-3 py-2 aria-invalid:border-loss"
          />
        </label>
        <Button look="plain" className="py-2" onClick={add} disabled={!wanted}>
          Add
        </Button>
      </div>
      <datalist id={listId}>
        {pairs
          .filter((pair) => !chosen.includes(pair))
          .map((pair) => (
            <option key={pair} value={pair} />
          ))}
      </datalist>
      <div id={noteId} className="text-small text-muted">
        {problem ? <p className="text-loss">{problem}</p> : null}
        {error
          ? error.message
          : "All pairs with USDT that Binance trades now. The strategy runs for each one separately."}
      </div>
      {chosen.length > 0 ? (
        <ul className="flex flex-wrap gap-2 pt-1" aria-label="Chosen pairs">
          {chosen.map((pair) => (
            <li key={pair} className="flex items-center rounded bg-raised pl-2.5">
              {pair}
              <Button
                className="px-1.5"
                aria-label={`Remove ${pair}`}
                onClick={() => onChange(chosen.filter((other) => other !== pair))}
              >
                <X size={16} aria-hidden="true" />
              </Button>
            </li>
          ))}
        </ul>
      ) : null}
      {data && chosen.length > 0 ? (
        <p className="text-small text-muted">{forShorts(chosen, data)}</p>
      ) : null}
    </div>
  );
}

/** "Shorts can sell at most 0.5 BTC and 0 SOL of yours now. Without coins, only longs can open." */
export function forShorts(
  chosen: string[],
  { coins_for_shorts: coins }: Pick<PairsToTrade, "coins_for_shorts">,
): string {
  const each = chosen.map((pair) => `${formatQuantity(coins[pair] ?? "0")} ${coinOf(pair)}`);
  const last = each.pop();
  const all = each.length > 0 ? `${each.join(", ")} and ${last}` : last;
  const without = chosen.some((pair) => !coins[pair]) ? " Without coins, only longs can open." : "";
  return `Shorts can sell at most ${all} of yours now.${without}`;
}

/** "btc" means BTCUSDT too. */
export function read(typed: string, pairs: string[]): string | undefined {
  const name = typed.trim().toUpperCase().replace("/", "");
  return pairs.find((pair) => pair === name) ?? pairs.find((pair) => pair === `${name}USDT`);
}
