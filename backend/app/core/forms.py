"""What you enter on a page: reading numbers, and saying what is wrong with which field."""

from collections.abc import Mapping
from decimal import Decimal, InvalidOperation


class WrongValues(Exception):
    """What is wrong, for each field."""

    def __init__(self, problems: Mapping[str, str]) -> None:
        super().__init__(" ".join(f"{name}: {problem}" for name, problem in problems.items()))
        self.problems = dict(problems)


def read_number(value: object) -> Decimal:
    """Raises a `ValueError` with a message for the field."""
    try:
        if isinstance(value, bool) or not isinstance(value, int | str | Decimal):
            raise InvalidOperation
        number = Decimal(value)
    except InvalidOperation:
        raise ValueError("Enter a number.") from None
    if not number.is_finite() or number.adjusted() > 30 or number.as_tuple().exponent < -30:  # type: ignore[operator]
        raise ValueError("Enter a number.")
    return number
