"""One place to ask for the time, so tests can choose it. Always UTC."""

from datetime import UTC, datetime


def utc_now() -> datetime:
    return datetime.now(UTC)
