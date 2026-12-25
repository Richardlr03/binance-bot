import type { Holding } from "../../api/portfolio";
import {
  addAll,
  divide,
  formatMoney,
  formatPercent,
  formatPrice,
  formatQuantity,
  isZero,
} from "../../lib/money";
import { Pane } from "../../shell/Frame";
import { Change } from "../../ui/Amount";
import { Unknown } from "../../ui/Sum";
import { type Column, Line, Table } from "../../ui/Table";

interface HoldingsProps {
  holdings: Holding[];
  /** Demo Trading has no other wallets, so there is nothing to tell apart. */
  onlySpot: boolean;
}

export function Holdings({ holdings, onlySpot }: HoldingsProps) {
  const value = addAll(holdings.map((holding) => holding.value ?? "0"));
  return (
    <Pane aria-labelledby="holdings">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 pb-2">
        <h2 id="holdings" className="font-semibold">
          Your coins
        </h2>
        {holdings.some((holding) => holding.value !== null) ? (
          <p className="text-muted">
            <span className="text-ink">{formatMoney(value)}</span> USDT in total
          </p>
        ) : null}
      </div>
      {holdings.length === 0 ? (
        <p className="border-t border-rule py-3 text-muted">There is nothing in this account.</p>
      ) : (
        <Table
          columns={columns(onlySpot)}
          rows={holdings}
          keyOf={({ asset }) => asset}
          narrow={(holding) => <OnPhone holding={holding} onlySpot={onlySpot} />}
        />
      )}
    </Pane>
  );
}

function columns(onlySpot: boolean): Column<Holding>[] {
  return [
    { name: "Coin", show: ({ asset }) => asset },
    {
      name: "Amount",
      show: (holding) => (
        <>
          {formatQuantity(holding.total)}
          <Where holding={holding} onlySpot={onlySpot} />
        </>
      ),
    },
    {
      name: "Average cost",
      show: (holding) => <Known value={averageCost(holding)} format={formatPrice} />,
    },
    { name: "Price", show: ({ price }) => <Known value={price} format={formatPrice} /> },
    {
      name: "Cost",
      from: "xl",
      show: ({ cost }) => <Known value={cost} format={formatMoney} />,
    },
    { name: "Value", show: ({ value }) => <Known value={value} format={formatMoney} /> },
    { name: "Unrealised P&L", show: (holding) => <Unrealised of={holding} /> },
  ];
}

function OnPhone({ holding, onlySpot }: { holding: Holding; onlySpot: boolean }) {
  return (
    <>
      <Line
        left={<span className="font-medium">{holding.asset}</span>}
        right={<Known value={holding.value} format={formatMoney} />}
      />
      <Line
        isSmall
        left={
          formatQuantity(holding.total) + (holding.price ? ` at ${formatPrice(holding.price)}` : "")
        }
        right={<Unrealised of={holding} />}
      />
      <Where holding={holding} onlySpot={onlySpot} />
    </>
  );
}

function Known({ value, format }: { value: string | null; format: (value: string) => string }) {
  return value === null ? <Unknown /> : format(value);
}

function Unrealised({ of: holding }: { of: Holding }) {
  const { unrealised } = holding;
  if (unrealised === null) return <Unknown />;
  const cost = fullCost(holding);
  const ratio = cost && !isZero(cost) ? divide(unrealised, cost) : null;
  return (
    <>
      <Change value={unrealised} />
      {ratio && !isZero(unrealised) ? (
        <span className="ml-2 inline-block text-muted md:min-w-15">
          {formatPercent(ratio, { decimals: 1, signed: true })}
        </span>
      ) : null}
    </>
  );
}

function Where({ holding, onlySpot }: { holding: Holding; onlySpot: boolean }) {
  const texts = [whereItIs(holding, onlySpot), ...soldByShorts(holding)].filter(Boolean);
  return texts.map((text) => (
    <span key={text} className="block text-small whitespace-normal text-muted">
      {text}
    </span>
  ));
}

type Costs = Pick<Holding, "cost" | "total" | "in_shorts" | "shorts_entry">;

/** Also of the coins that open shorts sold, because they come back. */
function fullCost({ cost, shorts_entry: got }: Omit<Costs, "total">): string | null {
  return cost === null ? null : addAll([cost, got ?? "0"]);
}

/** What one coin cost. Null while that is not known, and for something that was free. */
export function averageCost(holding: Costs): string | null {
  const cost = fullCost(holding);
  const coins = addAll([holding.total, holding.in_shorts ?? "0"]);
  return cost === null || isZero(cost) || isZero(coins) ? null : divide(cost, coins);
}

/** Why the value and the cost are smaller than you would expect. Nothing without open shorts. */
export function soldByShorts({
  in_shorts: coins,
  shorts_entry: got,
}: Pick<Holding, "in_shorts" | "shorts_entry">): string[] {
  if (!coins || !got || isZero(coins)) return [];
  return [
    `${formatQuantity(coins)} more is sold by open shorts`,
    `The ${formatMoney(got)} USDT they got is taken off the cost`,
  ];
}

/** "Spot 0.5 (0.1 in open orders), Simple Earn 2", or nothing when all of it is just in Spot. */
export function whereItIs(holding: Holding, onlySpot = false): string {
  const locked = isZero(holding.in_orders)
    ? ""
    : `${formatQuantity(holding.in_orders)} in open orders`;
  if (onlySpot || (isZero(holding.funding) && isZero(holding.earn))) return locked;
  return [
    { wallet: "Spot", amount: holding.spot, more: locked && ` (${locked})` },
    { wallet: "Funding", amount: holding.funding, more: "" },
    { wallet: "Simple Earn", amount: holding.earn, more: "" },
  ]
    .filter(({ amount }) => !isZero(amount))
    .map(({ wallet, amount, more }) => `${wallet} ${formatQuantity(amount)}${more}`)
    .join(", ");
}
