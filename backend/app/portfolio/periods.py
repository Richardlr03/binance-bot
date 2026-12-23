"""Reads one of Binance's lists for one period, however many requests that takes."""

from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from app.binance.client import Binance
from app.binance.errors import UnexpectedAnswer
from app.core.clock import to_milliseconds
from app.portfolio.records import Found, NotUnderstood, Record, moment
from app.portfolio.streams import Source

# A list can grow while its pages are read. Then it is read again, this many times at most.
TRIES = 3


@dataclass(frozen=True)
class Period:
    found: Sequence[Found]
    # Set when Binance says there are more or fewer records than it sent.
    problem: str | None = None


def windows(
    start: datetime, end: datetime, longest: timedelta
) -> Iterator[tuple[datetime, datetime]]:
    while start < end:
        stop = min(start + longest, end)
        yield start, stop
        start = stop


def read_period(binance: Binance, source: Source, start: datetime, end: datetime) -> Period:
    """Everything from `start` up to, but not including, `end`."""
    first, last = to_milliseconds(start), to_milliseconds(end)
    if source.pages.number_name is None:
        rows, problem = _read_or_split(binance, source, first, last)
    else:
        rows, problem = _read_pages(binance, source, first, last, source.pages.number_name)
    return Period(_named(source, rows), problem)


def _read_pages(
    binance: Binance, source: Source, start: int, end: int, number_name: str
) -> tuple[list[Record], str | None]:
    pages = source.pages
    for _ in range(TRIES):
        rows: list[Record] = []
        totals = set()
        number = 0 if pages.counts_records else 1
        while True:
            answer = _ask(binance, source, start, end, {number_name: number})
            page = _rows_in(source, answer)
            rows += page
            totals.add(_total(answer))
            if len(page) < pages.size:
                break
            number += pages.size if pages.counts_records else 1
        if len(totals) == 1:
            return rows, _mismatch(totals.pop(), len(rows))
    return rows, "The list kept changing while it was read."


def _read_or_split(
    binance: Binance, source: Source, start: int, end: int
) -> tuple[list[Record], str | None]:
    """For lists without pages. When an answer is full, both halves of the period are read."""
    answer = _ask(binance, source, start, end, {})
    rows = _rows_in(source, answer)
    more = isinstance(answer, dict) and answer.get("moreData") is True
    if len(rows) < source.pages.size and not more:
        return rows, _mismatch(_total(answer), len(rows))
    if end - start < 2:
        raise UnexpectedAnswer(f"{source.endpoint.path} has too many records at the same moment.")
    middle = (start + end) // 2
    first, first_problem = _read_or_split(binance, source, start, middle)
    second, second_problem = _read_or_split(binance, source, middle, end)
    return first + second, first_problem or second_problem


def _ask(binance: Binance, source: Source, start: int, end: int, page: dict[str, str | int]) -> Any:
    first, last = source.times
    size = {source.pages.size_name: source.pages.size} if source.pages.size_name else {}
    # Binance includes the last millisecond that it is asked for.
    return binance.get(
        source.endpoint, **{**source.fixed, first: start, last: end - 1}, **size, **page
    )


def _rows_in(source: Source, answer: Any) -> list[Record]:
    found = answer.get(source.rows) if source.rows and isinstance(answer, dict) else answer
    if found is None and isinstance(answer, dict) and _total(answer) == 0:
        return []  # Some answers leave the list out when it is empty.
    if isinstance(found, list) and all(isinstance(row, dict) for row in found):
        return found
    raise UnexpectedAnswer(f"Binance's answer to {source.endpoint.path} has no list of records.")


def _total(answer: Any) -> int | None:
    total = answer.get("total") if isinstance(answer, dict) else None
    return int(total) if isinstance(total, int | str) and str(total).isdecimal() else None


def _mismatch(total: int | None, sent: int) -> str | None:
    if total is None or total == sent:
        return None
    return f"Binance says that this period has {total} records, but it sent {sent}."


def _named(source: Source, rows: list[Record]) -> list[Found]:
    found: dict[str, Found] = {}
    seen: Counter[str] = Counter()
    for row in rows:
        parts = [str(row.get(part) or "") for part in source.identity]
        if source.numbered and not all(parts):
            raise UnexpectedAnswer(f"A record from {source.endpoint.path} has no number.")
        try:
            occurred_at = moment(row, source.time)
        except NotUnderstood as problem:
            raise UnexpectedAnswer(f"{source.endpoint.path}: {problem}.") from None
        name = "/".join(parts)
        seen[name] += 1
        if not source.numbered and seen[name] > 1:
            name = f"{name}/{seen[name]}"
        found[name] = Found(name, row, occurred_at)
    return list(found.values())
