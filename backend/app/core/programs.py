"""What the background programs have in common.

Only one of each kind works at a time, and each one keeps saying that it is alive.
"""

import logging
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta

from sqlalchemy import Engine, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.db import Database
from app.core.models import Program

logger = logging.getLogger(__name__)

SEEN_EVERY = 10
SILENT_AFTER = timedelta(seconds=35)


class AlreadyRunning(Exception):
    """Another one of the same kind is at work. The message says so."""


@contextmanager
def only_one(engine: Engine, lock: int, name: str) -> Iterator[None]:
    """PostgreSQL hands out this lock once, so there are never two at work."""
    with engine.connect() as connection:
        if not connection.scalar(select(func.pg_try_advisory_lock(lock))):
            raise AlreadyRunning(f"The {name} program is already running.")
        connection.commit()
        # The lock belongs to the connection, so it must not go back to the pool.
        connection.detach()
        yield


def is_running(db: Session, name: str, now: datetime) -> bool:
    seen_at = db.scalar(select(Program.seen_at).where(Program.name == name))
    return seen_at is not None and now - seen_at < SILENT_AFTER


def show_that_it_runs(
    database: Database,
    name: str,
    started_at: datetime,
    now: datetime,
    problem: str | None = None,
) -> None:
    values = {"started_at": started_at, "seen_at": now, "problem": problem}
    with database.begin() as db:
        statement = insert(Program).values(name=name, **values)
        db.execute(statement.on_conflict_do_update(index_elements=["name"], set_=values))


def keep_showing(
    database: Database,
    name: str,
    started_at: datetime,
    now: Callable[[], datetime],
    done: threading.Event,
) -> None:
    """For a thread of its own, so that long work does not look like a program that is gone."""
    while not done.wait(SEEN_EVERY):
        try:
            show_that_it_runs(database, name, started_at, now())
        except OperationalError:
            logger.warning("The database cannot be reached.")
