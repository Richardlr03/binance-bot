import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { lazy, useMemo, useState } from "react";
import { type CoinDay, type CoinResult, coinQuery, type Span } from "../../api/analytics";
import { formatDay } from "../../lib/dates";
import { formatAxis, formatMoney, formatPrice, formatQuantity, isZero } from "../../lib/money";
import { Pane } from "../../shell/Frame";
import { Change } from "../../ui/Amount";
import { ChartOrTable, ONE_DAY } from "../../ui/ChartOrTable";
import { Pick } from "../../ui/Filters";
import { Failure } from "../../ui/Notice";
import { type Figure, Readout, say } from "../../ui/Readout";
import { Unknown } from "../../ui/Sum";
import { type Column, Line, Table } from "../../ui/Table";
import { WinRate } from "./WinRate";

const TimeChart = lazy(() => import("../../charts/TimeChart"));

const REWARDS: Column<CoinResult> = {
  name: "Interest and airdrops",
  from: "xl",
  show: ({ rewards }) => <Change value={rewards} />,
};

const COLUMNS = (hasRewards: boolean): Column<CoinResult>[] => [
  { name: "Coin", show: ({ asset }) => asset },
  { name: "Realised", show: ({ realised }) => <Change value={realised} /> },
  { name: "Unrealised", show: ({ unrealised }) => <Change value={unrealised} /> },
  ...(hasRewards ? [REWARDS] : []),
  { name: "Profit", show: ({ profit }) => <Change value={profit} /> },
  { name: "Win rate", show: (coin) => <WinRate of={coin} /> },
  { name: "Value", show: ({ value }) => formatMoney(value) },
];

export function Coins({ coins }: { coins: CoinResult[] }) {
  const hasWithdrawals = coins.some(
    (coin) => !isZero(coin.withdrawn_gains) || !isZero(coin.withdrawal_fees),
  );
  return (
    <Pane aria-labelledby="by-coin">
      <h2 id="by-coin" className="pb-2 font-semibold">
        Profit by coin
      </h2>
      {coins.length === 0 ? (
        <p className="text-muted">You had no coins in this period.</p>
      ) : (
        <Table
          columns={COLUMNS(coins.some(({ rewards }) => !isZero(rewards)))}
          rows={coins}
          keyOf={({ asset }) => asset}
          narrow={(coin) => (
            <>
              <Line
                left={<span className="font-medium">{coin.asset}</span>}
                right={<Change value={coin.profit} />}
              />
              <p className="text-small text-muted">
                Realised {formatMoney(coin.realised, { signed: true })}, unrealised{" "}
                {formatMoney(coin.unrealised, { signed: true })}
                {isZero(coin.rewards)
                  ? ""
                  : `, interest and airdrops ${formatMoney(coin.rewards, { signed: true })}`}
                . Worth {formatMoney(coin.value)}.
              </p>
            </>
          )}
        />
      )}
      {hasWithdrawals ? (
        <p className="pt-3 text-small text-muted">
          Profit also includes gains on withdrawn coins, and withdrawal fees.
        </p>
      ) : null}
    </Pane>
  );
}

/** What you had of one coin, and what that had cost. */
export function OneCoin({
  coins,
  span,
  version,
}: {
  coins: CoinResult[];
  span: Span;
  version: string;
}) {
  const [chosen, setChosen] = useState<string | null>(null);
  const [picked, setPicked] = useState<number | null>(null);
  const names = coins.map(({ asset }) => asset).toSorted();
  // Until you choose, it is the one that made the largest difference.
  const asset = chosen !== null && names.includes(chosen) ? chosen : (mostImportant(coins) ?? "");
  const { data, error } = useQuery({
    ...coinQuery(asset, span, version),
    enabled: asset !== "",
    placeholderData: keepPreviousData,
  });
  const days = useMemo(() => data?.days.map(({ day }) => day) ?? [], [data]);
  const lines = useMemo(
    () => [
      { name: "Value", values: data?.days.map(({ value }) => Number(value)) ?? [] },
      { name: "Cost", values: data?.days.map(({ cost }) => Number(cost)) ?? [] },
    ],
    [data],
  );
  if (asset === "") return <Pane aria-hidden="true" />;
  const shown = (picked === null ? undefined : data?.days[picked]) ?? data?.days.at(-1);
  return (
    <Pane aria-labelledby="one-coin">
      <h2 id="one-coin" className="pb-2 font-semibold">
        One coin over time
      </h2>
      <Failure error={error} />
      {data && shown ? (
        <ChartOrTable
          height="h-60"
          controls={
            <Pick label="Coin" value={asset} onPick={setChosen}>
              {names.map((name) => (
                <option key={name}>{name}</option>
              ))}
            </Pick>
          }
          readout={
            <div className="pt-3">
              <Readout title={formatDay(shown.day)} figures={figures(shown)} />
            </div>
          }
          chart={
            days.length < 2 ? (
              ONE_DAY
            ) : (
              <TimeChart
                label={`${data.asset} by day`}
                days={days}
                lines={lines}
                isShaded
                format={formatAxis}
                describe={(index) => {
                  const day = data.days[index] ?? shown;
                  return say(formatDay(day.day), figures(day));
                }}
                picked={picked}
                onPick={setPicked}
              />
            )
          }
          tableLabel={`Every day of ${data.asset}`}
          table={<Table columns={DAYS} rows={data.days.toReversed()} keyOf={({ day }) => day} />}
        />
      ) : null}
      {data?.days.some(({ in_shorts: sold }) => !isZero(sold)) ? (
        <p className="max-w-prose pt-3 text-small text-muted">
          Until an open short buys its coins back, they are not in the value, and what it got for
          them is taken off the cost.
        </p>
      ) : null}
    </Pane>
  );
}

function mostImportant(coins: CoinResult[]): string | undefined {
  const size = ({ profit }: CoinResult) => Math.abs(Number(profit));
  return coins.toSorted((a, b) => size(b) - size(a))[0]?.asset;
}

function figures({ quantity, price, value, cost, in_shorts: sold }: CoinDay): Figure[] {
  return [
    { name: "Value", value, kind: "amount" },
    { name: "Cost", value: cost, kind: "amount" },
    { name: "Amount", value: quantity, kind: "quantity" },
    ...(isZero(sold)
      ? []
      : [{ name: "Sold by open shorts", value: sold, kind: "quantity" as const }]),
    // Without the coin there is no price either, and then nobody needs it.
    ...(isZero(quantity) && isZero(sold)
      ? []
      : [{ name: "Price", value: price, kind: "price" as const }]),
  ];
}

const DAYS: Column<CoinDay>[] = [
  { name: "Day", show: ({ day }) => formatDay(day) },
  { name: "Amount", show: ({ quantity }) => formatQuantity(quantity) },
  {
    name: "Price",
    from: "sm",
    show: ({ price }) => (price === null ? <Unknown /> : formatPrice(price)),
  },
  { name: "Cost", from: "sm", show: ({ cost }) => formatMoney(cost) },
  { name: "Value", show: ({ value }) => formatMoney(value) },
];
