import type { LogEntry } from "../../api/bot";
import { formatMoney, formatQuantity } from "../../lib/money";
import { LIMITS } from "./words";

type Details = LogEntry["details"];

const NAMES: Record<string, string> = {
  ...LIMITS,
  default_stop_loss: "Stop-loss when a signal has none",
  default_take_profit: "Take-profit when a signal has none",
  protected: "Never sold",
};
const NONE = "none";
/** These are whole sentences already. */
const SENTENCES = new Set(["reason", "problem", "why"]);

/** Everything that belongs to an entry of the log except its strategy, one thing after the other. */
export function explain(details: Details): string {
  const {
    strategy: _,
    purpose,
    signal,
    pair,
    quantity,
    "asked for": wanted,
    USDT,
    ...rest
  } = details;
  // Such as "stop-loss of a long" and "open short".
  const what = [purpose ?? signal, pair].filter(Boolean).join(purpose ? ", " : " ");
  const facts = purpose
    ? [`${sentence(what)}, ${amountOf(`${quantity}`, `${wanted}`, `${USDT}`)}`]
    : [sentence(what), quantity ? `Quantity: ${formatQuantity(`${quantity}`)}` : ""];
  return [...facts, ...Object.entries(rest).map(([name, fact]) => tell(name, fact))]
    .filter((fact) => fact !== "")
    .join(". ");
}

/** How much of an order was filled, and what for. */
function amountOf(quantity: string, wanted: string, value: string): string {
  const all = formatQuantity(wanted);
  const done = formatQuantity(quantity);
  if (done === "0") return all;
  return `${done === all ? all : `${done} of ${all}`} for ${formatMoney(value)} USDT`;
}

function tell(name: string, fact: unknown): string {
  if (fact === null) return "";
  if (SENTENCES.has(name)) return `${fact}`.replace(/\.$/, "");
  if (name === "code") return isChange(fact) ? "New code accepted" : "";
  // What the bot was doing before is one entry further down.
  if (name === "before") return "";
  if (!isChange(fact)) return `${nameOf(name)}: ${show(fact)}`;
  const [before, after] = [show(fact.before), show(fact.after)];
  if (before === after) return "";
  return `${nameOf(name)}: ${after}${before === NONE ? "" : ` (was ${before})`}`;
}

function nameOf(name: string): string {
  const [kind, own] = name.split(": ", 2);
  if (kind === "own limit" && own) return `Own limit, ${(NAMES[own] ?? own).toLowerCase()}`;
  return sentence(kind === "setting" && own ? own : (NAMES[name] ?? name));
}

function sentence(words: string): string {
  return words.charAt(0).toUpperCase() + words.slice(1);
}

function isChange(fact: unknown): fact is { before: unknown; after: unknown } {
  return typeof fact === "object" && fact !== null && "before" in fact && "after" in fact;
}

function show(fact: unknown): string {
  if (fact === null || fact === "") return NONE;
  if (typeof fact === "boolean") return fact ? "yes" : "no";
  if (typeof fact !== "object") return `${fact}`;
  const parts = Array.isArray(fact)
    ? fact.map(show)
    : Object.entries(fact).map(([coin, amount]) => `${show(amount)} ${coin}`);
  return parts.length > 0 ? parts.join(", ") : NONE;
}
