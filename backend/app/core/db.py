"""Database connections."""

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.settings import Settings

type Database = sessionmaker[Session]


def make_engine(settings: Settings, *, check_first: bool = True) -> Engine:
    """Checks before every use that a connection still works. Tests save the time for that."""
    return create_engine(
        settings.database_url.get_secret_value(),
        pool_pre_ping=check_first,
        # Errors would otherwise print the values of the failed statement, such as your balances.
        hide_parameters=True,
        connect_args={"connect_timeout": 5, "options": "-c timezone=UTC"},
    )


def make_database(engine: Engine) -> Database:
    """Use as `with database.begin() as db:`. It commits at the end, or rolls back on an error."""
    return sessionmaker(engine, expire_on_commit=False)
