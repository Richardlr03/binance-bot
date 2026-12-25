import { useSuspenseQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { type HeldCoin, type OpenBuy, positionsQuery } from "../../api/bot";
import { live } from "../../api/live";
import { formatExactly, formatMoment } from "../../lib/dates";
import { addAll, divide, formatMoney, formatPrice, formatQuantity, isZero } from "../../lib/money";
import { Page, Pane } from "../../shell/Frame";
import { Change, ChangePercent } from "../../ui/Amount";
import { Attention } from "../../ui/Notice";
import { Unknown } from "../../ui/Sum";
import { type Column, Line, Table } from "../../ui/Table";
import { RunLink } from "../bot/Last";
import { PROTECTIONS } from "../bot/words";
import { NothingYet, To } from "../NothingYet";

export function PositionsPage() {
  const { data, error } = useSuspenseQuery(live(positionsQuery));
  if (data === null) {
    return (
      <Page title="Open positions">
        <Pane className="grow">
          <NothingYet data={null} />
        </Pane>
      </Page>
    );
  }
  return (
    <Page
      title="Open positions"
      note={data.at ? `Prices of ${formatExactly(data.at)}` : "No prices yet"}
    >
      {error ? (
        <Pane>
          <Attention>{error.message}</Attention>
        </Pane>
      ) : null}
      <Buys buys={data.buys} />
      <Coins coins={data.coins} />
    </Page>
  );
}

// --- What the bot bought ---

const BUYS: Column<OpenBuy>[] = [
  { name: "Buy", show: (buy) => <Name of={buy} /> },
  { name: "Amount", show: amountOf },
  { name: "Paid per coin", show: ({ paid }) => formatPrice(paid) },
  { name: "Price now", show: ({ price }) => (price ? formatPrice(price) : <Unknown />) },
  { name: "Value", show: ({ value }) => (value ? formatMoney(value) : <Unknown />) },
  { name: "Result", show: (buy) => <Result of={buy} /> },
  { name: "Stop-loss", show: ({ stop_loss: price }) => <Exit price={price} /> },
  { name: "Take-profit", show: ({ take_profit: price }) => <Exit price={price} /> },
];

function Buys({ buys }: { buys: OpenBuy[] }) {
  return (
    <Pane aria-labelledby="buys">
      <h2 id="buys" className="pb-2 font-semibold">
        Bought by your strategies
      </h2>
      {buys.length === 0 ? (
        <p className="max-w-prose text-muted">
          The bot holds nothing at the moment. Every buy gets its own row here, with its own
          stop-loss and take-profit, also when there are several of one coin.
        </p>
      ) : (
        <>
          <p className="pb-2">{summaryOf(buys)}</p>
          <Table
            columns={BUYS}
            rows={buys}
            keyOf={({ id }) => id}
            wideFrom="xl"
            narrow={(buy) => <BuyOnPhone buy={buy} />}
          />
        </>
      )}
    </Pane>
  );
}

/** "3 buys for 1,250.00 USDT, now worth 1,268.40 USDT" */
export function summaryOf(buys: OpenBuy[]): string {
  const cost = formatMoney(addAll(buys.map((buy) => buy.cost)));
  const count = buys.length === 1 ? "1 buy" : `${buys.length} buys`;
  const values = buys.map((buy) => buy.value).filter((value) => value !== null);
  if (values.length < buys.length) return `${count} for ${cost} USDT`;
  return `${count} for ${cost} USDT, now worth ${formatMoney(addAll(values))} USDT`;
}

/** "0.5", or "0.2 of 0.5" when a part was sold already. */
export function amountOf({ remaining, quantity }: OpenBuy): string {
  const left = formatQuantity(remaining);
  const all = formatQuantity(quantity);
  return left === all ? all : `${left} of ${all}`;
}

function Name({ of: buy }: { of: OpenBuy }) {
  const note = buy.protection_note ?? PROTECTIONS[buy.protection];
  return (
    <span className="whitespace-normal">
      {buy.symbol}
      <span className="block text-small font-normal text-muted">
        {buy.strategy}, <RunLink run={buy.run_id}>{formatMoment(buy.opened_at)}</RunLink>
      </span>
      {note ? (
        <span className="block max-w-88 text-small font-normal text-attention">{note}</span>
      ) : null}
    </span>
  );
}

function Result({ of: { unrealised, realised, cost } }: { of: OpenBuy }) {
  return (
    <>
      {unrealised === null ? (
        <Unknown />
      ) : (
        <>
          <Change value={unrealised} />
          {isZero(cost) ? null : (
            <span className="block text-small">
              <ChangePercent ratio={divide(unrealised, cost)} />
            </span>
          )}
        </>
      )}
      {isZero(realised) ? null : (
        <span className="block text-small text-muted">
          <Change value={realised} /> from the part that was sold
        </span>
      )}
    </>
  );
}

function Exit({ price }: { price: string | null }) {
  return price ? formatPrice(price) : <Unknown meaning="None" />;
}

function BuyOnPhone({ buy }: { buy: OpenBuy }) {
  return (
    <>
      <Line left={<Name of={buy} />} right={<Result of={buy} />} />
      <div className="pt-1">
        <Line
          isSmall
          left={amountOf(buy)}
          right={buy.value ? `${formatMoney(buy.value)} USDT` : <Unknown />}
        />
        <Line
          isSmall
          left={`Paid ${formatPrice(buy.paid)}`}
          right={buy.price ? `Now ${formatPrice(buy.price)}` : null}
        />
        <Line
          isSmall
          left={buy.stop_loss ? `Stop-loss ${formatPrice(buy.stop_loss)}` : "No stop-loss"}
          right={buy.take_profit ? `Take-profit ${formatPrice(buy.take_profit)}` : "No take-profit"}
        />
      </div>
    </>
  );
}

// --- All of a coin ---

const COINS: Column<HeldCoin>[] = [
  { name: "Coin", show: ({ coin }) => coin },
  { name: "You own", show: ({ owned }) => formatQuantity(owned) },
  { name: "Bought by strategies", show: ({ bought }) => formatQuantity(bought) },
  { name: "Not bought by them", show: ({ not_bought: yours }) => formatQuantity(yours) },
  { name: "Price now", show: ({ price }) => formatPrice(price) },
  { name: "Value", show: ({ value }) => formatMoney(value) },
];

function Coins({ coins }: { coins: HeldCoin[] }) {
  return (
    <Pane aria-labelledby="coins" className="grow">
      <h2 id="coins" className="pb-2 font-semibold">
        Coins that your strategies trade
      </h2>
      <p className="max-w-prose pb-3 text-muted">
        A strategy may also sell what it did not buy, except for the amounts that you protect on the{" "}
        <To page="/risk">Risk management page</To>. All your other coins are on the{" "}
        <To page="/portfolio">Portfolio page</To>.
      </p>
      {coins.length === 0 ? (
        <p className="text-muted">
          There are none.{" "}
          <Link
            to="/strategies"
            className="underline decoration-rule underline-offset-4 hover:decoration-ink"
          >
            See your strategies
          </Link>
        </p>
      ) : (
        <Table
          columns={COINS}
          rows={coins}
          keyOf={({ symbol }) => symbol}
          narrow={(coin) => (
            <>
              <Line
                left={<span className="font-medium">{coin.coin}</span>}
                right={`${formatMoney(coin.value)} USDT`}
              />
              <Line
                isSmall
                left={`${formatQuantity(coin.owned)} at ${formatPrice(coin.price)}`}
                right={isZero(coin.bought) ? null : `${formatQuantity(coin.bought)} by strategies`}
              />
            </>
          )}
        />
      )}
    </Pane>
  );
}
