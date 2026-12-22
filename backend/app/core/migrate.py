"""Creates or updates the database tables, and stamps a new database."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, insert

from app.core.models import AppEnvironment
from app.core.settings import Environment
from app.core.stamp import read_stamp, refuse_other_environment

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


def migration_config(connection: Connection) -> Config:
    config = Config()
    config.set_main_option("script_location", MIGRATIONS.as_posix())
    config.attributes["connection"] = connection
    return config


def set_up_database(engine: Engine, environment: Environment) -> None:
    """Runs in one transaction, so a failed update leaves the database as it was."""
    with engine.begin() as connection:
        refuse_other_environment(connection, environment)
        command.upgrade(migration_config(connection), "head")
        if read_stamp(connection) is None:
            connection.execute(insert(AppEnvironment).values(environment=environment))
