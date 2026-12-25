"""The complete list of requests this app can send to Binance.

All of them only read, and the client refuses anything that is not on the list. Weights come from
Binance's documentation, and count towards the limits in limits.py.

Demo Trading only has the first group, whose paths begin with /api. It has no wallets besides Spot,
and it cannot say what a key is allowed to do.
"""

from dataclasses import dataclass
from typing import Literal

# Binance counts three kinds of use separately: trading data and wallet data for each internet
# address, and some wallet data for each account.
type BudgetName = Literal["trading", "wallet", "account"]


@dataclass(frozen=True)
class Endpoint:
    path: str
    budget: BudgetName
    weight: int
    signed: bool = True


SERVER_TIME = Endpoint("/api/v3/time", "trading", 1, signed=False)
EXCHANGE_INFO = Endpoint("/api/v3/exchangeInfo", "trading", 20, signed=False)
CANDLES = Endpoint("/api/v3/klines", "trading", 2, signed=False)
LAST_PRICES = Endpoint("/api/v3/ticker/price", "trading", 4, signed=False)
ACCOUNT = Endpoint("/api/v3/account", "trading", 20)
OPEN_ORDERS = Endpoint("/api/v3/openOrders", "trading", 80)
TRADES = Endpoint("/api/v3/myTrades", "trading", 20)
ORDERS = Endpoint("/api/v3/allOrders", "trading", 20)

# Only the trading engine asks these. Asking about an order is reading as well: placing one goes
# through execution/demo_orders.py.
BEST_PRICES = Endpoint("/api/v3/ticker/bookTicker", "trading", 4, signed=False)
AVERAGE_PRICE = Endpoint("/api/v3/avgPrice", "trading", 2, signed=False)
OPEN_ORDERS_OF_PAIR = Endpoint("/api/v3/openOrders", "trading", 6)
ONE_ORDER = Endpoint("/api/v3/order", "trading", 4)
TRADES_OF_ORDER = Endpoint("/api/v3/myTrades", "trading", 5)
FEES = Endpoint("/api/v3/account/commission", "trading", 20)

KEY_PERMISSIONS = Endpoint("/sapi/v1/account/apiRestrictions", "wallet", 1)
WALLETS = Endpoint("/sapi/v1/asset/wallet/balance", "wallet", 60)
SNAPSHOTS = Endpoint("/sapi/v1/accountSnapshot", "wallet", 2400)
DEPOSITS = Endpoint("/sapi/v1/capital/deposit/hisrec", "wallet", 1)
REWARDS = Endpoint("/sapi/v1/asset/assetDividend", "wallet", 10)
DUST = Endpoint("/sapi/v1/asset/dribblet", "wallet", 1)
TRANSFERS = Endpoint("/sapi/v1/asset/transfer", "wallet", 1)
CARD_PAYMENTS = Endpoint("/sapi/v1/fiat/payments", "wallet", 1)
P2P = Endpoint("/sapi/v1/c2c/orderMatch/listUserOrderHistory", "wallet", 1)

EARN_FLEXIBLE = Endpoint("/sapi/v1/simple-earn/flexible/position", "wallet", 150)
EARN_LOCKED = Endpoint("/sapi/v1/simple-earn/locked/position", "wallet", 150)
_EARN_HISTORY = "/sapi/v1/simple-earn/{}/history/{}"
FLEXIBLE_SUBSCRIPTIONS = Endpoint(
    _EARN_HISTORY.format("flexible", "subscriptionRecord"), "wallet", 150
)
FLEXIBLE_REDEMPTIONS = Endpoint(_EARN_HISTORY.format("flexible", "redemptionRecord"), "wallet", 150)
FLEXIBLE_REWARDS = Endpoint(_EARN_HISTORY.format("flexible", "rewardsRecord"), "wallet", 150)
LOCKED_SUBSCRIPTIONS = Endpoint(_EARN_HISTORY.format("locked", "subscriptionRecord"), "wallet", 150)
LOCKED_REDEMPTIONS = Endpoint(_EARN_HISTORY.format("locked", "redemptionRecord"), "wallet", 150)
LOCKED_REWARDS = Endpoint(_EARN_HISTORY.format("locked", "rewardsRecord"), "wallet", 150)

WITHDRAWAL_HISTORY = Endpoint("/sapi/v1/capital/withdraw/history", "account", 18_000)
CONVERTS = Endpoint("/sapi/v1/convert/tradeFlow", "account", 3_000)
PAY = Endpoint("/sapi/v1/pay/transactions", "account", 3_000)
FIAT_ORDERS = Endpoint("/sapi/v1/fiat/orders", "account", 45_000)

READ_ONLY = frozenset(value for value in list(globals().values()) if isinstance(value, Endpoint))
