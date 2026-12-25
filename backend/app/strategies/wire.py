"""What the engine and the program that runs your strategies send each other, as lines of JSON."""

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import TypeAdapter

from app.strategies.interface import DataNeeded, Shown, Signal, Snapshot

LARGEST_MEMORY = 100_000
LONGEST_REASON = 1000
MOST_INDICATORS = 50

snapshots = TypeAdapter(Snapshot)
needs = TypeAdapter(DataNeeded)
signals = TypeAdapter(tuple[Signal, ...])


@dataclass(frozen=True)
class Answer:
    # At least one, in the order in which they are carried out.
    signals: tuple[Signal, ...]
    # Packed, ready to be saved.
    memory: dict[str, Any]


def pack(value: object) -> Any:
    """Makes JSON out of what a strategy wants to remember, without losing a digit."""
    match value:
        case None | bool() | int() | str():
            return value
        case float() if math.isfinite(value):
            return value
        case Decimal() if value.is_finite():
            return {"$number": str(value)}
        case datetime():
            return {"$time": value.isoformat()}
        case list() | tuple():
            return [pack(item) for item in value]
        case dict():
            for name in value:
                if not isinstance(name, str) or name.startswith("$"):
                    raise ValueError("Names in ctx.memory must be text that does not start with $.")
            return {name: pack(item) for name, item in value.items()}
        case float() | Decimal():
            raise ValueError(f"ctx.memory cannot keep {value}.")
        case _:
            raise ValueError(
                "ctx.memory can keep numbers, text, times, lists and dictionaries, "
                f"but not {type(value).__name__}."
            )


def unpack(value: Any) -> Any:
    match value:
        case {"$number": str(number)}:
            return Decimal(number)
        case {"$time": str(moment)}:
            return datetime.fromisoformat(moment)
        case dict():
            return {name: unpack(item) for name, item in value.items()}
        case list():
            return [unpack(item) for item in value]
        case _:
            return value


def shown(indicators: Mapping[str, Shown]) -> dict[str, str | bool | None]:
    """Only for reading, so numbers may become text."""
    return {
        str(name)[:100]: value if value is None or isinstance(value, bool) else _text(value)
        for name, value in list(indicators.items())[:MOST_INDICATORS]
    }


def _text(value: object) -> str:
    # Without an exponent, as in 1E+2.
    return (f"{value:f}" if isinstance(value, Decimal) else str(value))[:200]
