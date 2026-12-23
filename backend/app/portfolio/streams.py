"""The kinds of records Binance keeps, and how each of its lists has to be asked for.

The limits come from Binance's documentation. Every request covers a day less than allowed, so that
a small difference in how a period is counted cannot matter.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from app.binance import endpoints
from app.binance.endpoints import BudgetName, Endpoint
from app.core.settings import AccountKind
from app.portfolio import records
from app.portfolio.records import Reader

# When Binance opened. Nothing can be older.
LAUNCH = datetime(2017, 7, 14, tzinfo=UTC)


@dataclass(frozen=True)
class Pages:
    """How a list is divided when it has more records than fit in one answer."""

    size: int
    size_name: str | None = None
    # Empty when Binance offers no second page. A full answer then means: ask for a shorter period.
    number_name: str | None = None
    # Some lists count pages, from 1. Others count the records to skip.
    counts_records: bool = False


@dataclass(frozen=True)
class Source:
    """One of Binance's lists, read one period at a time."""

    scope: str
    endpoint: Endpoint
    # Where the records are in the answer. Empty when the answer itself is the list.
    rows: str | None
    pages: Pages
    longest: timedelta
    # The fields that together identify a record, and the one with its time.
    identity: tuple[str, ...]
    time: str
    times: tuple[str, str] = ("startTime", "endTime")
    fixed: Mapping[str, str | int] = field(default_factory=dict)
    # Some records have no number of their own, so two of them can look exactly the same.
    numbered: bool = True
    # What Binance still has: only a recent part, or only from some date on.
    keeps: timedelta | None = None
    starts: datetime = LAUNCH
    why_not_before: str = ""
    # How long to wait before asking again. Empty means: at every sync.
    every: timedelta | None = None

    def available_from(self, now: datetime) -> datetime:
        return max(self.starts, now - self.keeps) if self.keeps else self.starts


@dataclass(frozen=True)
class ByPair:
    """Trades and orders are read pair by pair, in the order of their numbers."""

    endpoint: Endpoint
    number: str
    # The parameter that says from which number on.
    from_number: str
    first: int


@dataclass(frozen=True)
class Stream:
    """One kind of record, shown as one line on the Settings page."""

    name: str
    title: str
    budget: BudgetName
    read: Reader
    sources: tuple[Source, ...] = ()
    by_pair: ByPair | None = None
    # Said on the page when this kind of record is not collected completely.
    note: str | None = None


DAY = timedelta(days=1)

DEPOSITS = Source(
    scope="",
    endpoint=endpoints.DEPOSITS,
    rows=None,
    pages=Pages(1000, "limit", "offset", counts_records=True),
    longest=89 * DAY,
    identity=("id",),
    time="insertTime",
)

WITHDRAWALS = Source(
    scope="",
    endpoint=endpoints.WITHDRAWAL_HISTORY,
    rows=None,
    pages=Pages(1000, "limit", "offset", counts_records=True),
    longest=89 * DAY,
    identity=("id",),
    time="applyTime",
)

CONVERTS = Source(
    scope="",
    endpoint=endpoints.CONVERTS,
    rows="list",
    pages=Pages(1000, "limit"),
    longest=29 * DAY,
    identity=("orderId",),
    time="createTime",
)

FIAT = tuple(
    Source(
        scope=scope,
        endpoint=endpoints.FIAT_ORDERS,
        rows="data",
        pages=Pages(500, "rows", "page"),
        longest=89 * DAY,
        identity=("orderNo",),
        time="createTime",
        times=("beginTime", "endTime"),
        fixed={"transactionType": number},
    )
    for number, scope in enumerate(("deposits", "withdrawals"))
)

CARD = tuple(
    Source(
        scope=scope,
        endpoint=endpoints.CARD_PAYMENTS,
        rows="data",
        pages=Pages(500, "rows", "page"),
        longest=89 * DAY,
        identity=("orderNo",),
        time="createTime",
        times=("beginTime", "endTime"),
        fixed={"transactionType": number},
    )
    for number, scope in enumerate(("purchases", "sales"))
)


def _earn(
    scope: str,
    endpoint: Endpoint,
    identity: tuple[str, ...],
    *,
    numbered: bool = True,
) -> Source:
    return Source(
        scope=scope,
        endpoint=endpoint,
        rows="rows",
        pages=Pages(100, "size", "current"),
        longest=29 * DAY,
        identity=identity,
        time="time",
        numbered=numbered,
    )


SIMPLE_EARN = (
    _earn("flexible subscriptions", endpoints.FLEXIBLE_SUBSCRIPTIONS, ("purchaseId",)),
    _earn("flexible redemptions", endpoints.FLEXIBLE_REDEMPTIONS, ("redeemId",)),
    _earn(
        "flexible rewards",
        endpoints.FLEXIBLE_REWARDS,
        ("time", "projectId", "type", "asset", "rewards"),
        numbered=False,
    ),
    _earn("locked subscriptions", endpoints.LOCKED_SUBSCRIPTIONS, ("purchaseId",)),
    _earn("locked redemptions", endpoints.LOCKED_REDEMPTIONS, ("redeemId",)),
    _earn(
        "locked rewards",
        endpoints.LOCKED_REWARDS,
        ("time", "positionId", "type", "asset", "amount"),
        numbered=False,
    ),
)

REWARDS = Source(
    scope="",
    endpoint=endpoints.REWARDS,
    rows="rows",
    pages=Pages(500, "limit"),
    longest=179 * DAY,
    identity=("id",),
    time="divTime",
)

DUST = Source(
    scope="",
    endpoint=endpoints.DUST,
    rows="userAssetDribblets",
    pages=Pages(100),
    longest=89 * DAY,
    identity=("transId",),
    time="operateTime",
    starts=datetime(2020, 12, 1, tzinfo=UTC),
    why_not_before="Binance only has these since 1 December 2020.",
)

PAY = Source(
    scope="",
    endpoint=endpoints.PAY,
    rows="data",
    pages=Pages(100, "limit"),
    longest=89 * DAY,
    identity=("orderType", "transactionId"),
    time="transactionTime",
    keeps=540 * DAY,
    why_not_before="Binance only keeps the last 18 months.",
)

P2P = Source(
    scope="",
    endpoint=endpoints.P2P,
    rows="data",
    pages=Pages(100, "rows", "page"),
    longest=29 * DAY,
    identity=("orderNumber",),
    time="createTime",
    times=("startTimestamp", "endTimestamp"),
    keeps=180 * DAY,
    why_not_before="Binance only keeps the last 6 months.",
)

# Every kind of transfer that can change what is in Spot or Funding. The other wallets are outside
# this app. It only needs their names to notice coins that left for them, or came back.
_TRANSFER_TYPES = (
    "MAIN_FUNDING",
    "FUNDING_MAIN",
    "MAIN_UMFUTURE",
    "UMFUTURE_MAIN",
    "MAIN_CMFUTURE",
    "CMFUTURE_MAIN",
    "MAIN_MARGIN",
    "MARGIN_MAIN",
    "MAIN_OPTION",
    "OPTION_MAIN",
    "MAIN_PORTFOLIO_MARGIN",
    "PORTFOLIO_MARGIN_MAIN",
    "FUNDING_UMFUTURE",
    "UMFUTURE_FUNDING",
    "FUNDING_CMFUTURE",
    "CMFUTURE_FUNDING",
    "FUNDING_MARGIN",
    "MARGIN_FUNDING",
    "FUNDING_OPTION",
    "OPTION_FUNDING",
)

TRANSFERS = tuple(
    Source(
        scope=kind,
        endpoint=endpoints.TRANSFERS,
        rows="rows",
        pages=Pages(100, "size", "current"),
        longest=89 * DAY,
        identity=("tranId",),
        time="timestamp",
        fixed={"type": kind},
        keeps=180 * DAY,
        why_not_before="Binance only keeps the last 6 months.",
    )
    for kind in _TRANSFER_TYPES
)

SNAPSHOTS = Source(
    scope="",
    endpoint=endpoints.SNAPSHOTS,
    rows="snapshotVos",
    pages=Pages(30, "limit"),
    longest=29 * DAY,
    identity=("updateTime",),
    time="updateTime",
    fixed={"type": "SPOT"},
    # No reason is given for what is missing before that, because nothing depends on it.
    keeps=29 * DAY,
    # Binance makes one a day, and asking for them is expensive.
    every=DAY,
)

TRADES = "trades"
ORDERS = "orders"
SIMPLE_EARN_NAME = "simple_earn"
REWARDS_NAME = "rewards"

# Each budget is worked through in this order, one budget next to the other. What takes longest
# comes last.
STREAMS: tuple[Stream, ...] = (
    Stream(
        TRADES,
        "Trades",
        "trading",
        records.trade,
        by_pair=ByPair(endpoints.TRADES, "id", "fromId", first=0),
    ),
    Stream(
        ORDERS,
        "Orders",
        "trading",
        records.order,
        by_pair=ByPair(endpoints.ORDERS, "orderId", "orderId", first=1),
        note="Only for pairs that you have traded, or have an open order on.",
    ),
    Stream("deposits", "Deposits", "wallet", records.deposit, (DEPOSITS,)),
    Stream("p2p", "P2P trades", "wallet", records.p2p, (P2P,)),
    Stream("card", "Card purchases and sales", "wallet", records.card, CARD),
    Stream("dust", "Small balances turned into BNB", "wallet", records.dust, (DUST,)),
    Stream("transfers", "Transfers between your wallets", "wallet", records.transfer, TRANSFERS),
    Stream(REWARDS_NAME, "Rewards and airdrops", "wallet", records.reward, (REWARDS,)),
    Stream("snapshots", "Daily Spot balances", "wallet", records.snapshot, (SNAPSHOTS,)),
    Stream(SIMPLE_EARN_NAME, "Simple Earn", "wallet", records.earn, SIMPLE_EARN),
    Stream("withdrawals", "Withdrawals", "account", records.withdrawal, (WITHDRAWALS,)),
    Stream("converts", "Converts", "account", records.convert, (CONVERTS,)),
    Stream("pay", "Binance Pay", "account", records.pay, (PAY,)),
    Stream("fiat", "Bank deposits and withdrawals", "account", records.fiat, FIAT),
)

# Not one of Binance's lists: a Demo Trading history begins with this balance.
STARTING_FUNDS = Stream("starting_funds", "Starting funds", "trading", records.starting_funds)

BY_NAME: Mapping[str, Stream] = {stream.name: stream for stream in (*STREAMS, STARTING_FUNDS)}


def streams_of(kind: AccountKind) -> tuple[Stream, ...]:
    """Nothing but trading exists in Demo Trading, so there are no deposits or rewards to read."""
    if kind == "real":
        return STREAMS
    return tuple(stream for stream in STREAMS if stream.budget == "trading")
