"""The paper/live stamp.

Every database is marked paper or live once, when it is created. Every program checks the mark
before it does anything else, so a paper program can never touch the live database or the reverse.
"""

from sqlalchemy import Connection, Engine, inspect, select

from app.core.models import AppEnvironment
from app.core.settings import Environment


class WrongDatabaseError(Exception):
    """The database is not the kind this program was built for."""


def read_stamp(connection: Connection) -> str | None:
    if not inspect(connection).has_table(AppEnvironment.__tablename__):
        return None
    return connection.scalar(select(AppEnvironment.environment))


def refuse_other_environment(connection: Connection, expected: Environment) -> None:
    """For setup: a new, unmarked database is fine, but one of the other kind is not."""
    found = read_stamp(connection)
    if found is not None and found != expected:
        raise WrongDatabaseError(
            f"This is a {expected} program, but the database is marked {found}. "
            "Nothing was changed."
        )


def require_environment(engine: Engine, expected: Environment) -> None:
    """For running programs: the database must already carry the right mark."""
    with engine.connect() as connection:
        refuse_other_environment(connection, expected)
        if read_stamp(connection) is None:
            raise WrongDatabaseError(
                "This database has not been set up yet. Run: uv run bot init-db"
            )
