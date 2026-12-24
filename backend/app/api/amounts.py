"""How amounts are sent to the pages: as text, so that no digit gets lost on the way."""

from decimal import Decimal
from typing import Annotated

from pydantic import PlainSerializer

from app.portfolio.records import plain


def _rounded(amount: Decimal) -> str:
    return plain(round(amount, 8))


# Every digit. For amounts of a coin, and for prices.
type Exact = Annotated[Decimal, PlainSerializer(plain)]
# Something in USDT that was worked out, or a ratio. More digits than these mean nothing.
type Rounded = Annotated[Decimal, PlainSerializer(_rounded)]
