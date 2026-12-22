"""A paper program must never run against a live database, or the reverse."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, inspect, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.api.main import create_app
from app.core.db import make_engine
from app.core.migrate import set_up_database
from app.core.settings import Environment, Settings
from app.core.stamp import WrongDatabaseError, read_stamp, require_environment
from conftest import NewDatabase


@pytest.mark.parametrize(("program", "database"), [("paper", "live"), ("live", "paper")])
def test_program_refuses_the_other_kind_of_database(
    empty_database: NewDatabase, program: Environment, database: Environment
) -> None:
    engine = make_engine(empty_database())
    set_up_database(engine, database)

    with pytest.raises(WrongDatabaseError, match=f"marked {database}"):
        require_environment(engine, program)
    with pytest.raises(WrongDatabaseError, match=f"marked {database}"):
        set_up_database(engine, program)

    with engine.connect() as connection:
        assert read_stamp(connection) == database
    engine.dispose()


def test_api_does_not_start_on_a_live_database(empty_database: NewDatabase) -> None:
    settings = empty_database()
    engine = make_engine(settings)
    set_up_database(engine, "live")
    engine.dispose()

    with pytest.raises(WrongDatabaseError), TestClient(create_app(settings)):
        pytest.fail("the API started")


def test_program_refuses_a_database_that_is_not_set_up(empty_database: NewDatabase) -> None:
    engine = make_engine(empty_database())

    with pytest.raises(WrongDatabaseError, match="not been set up"):
        require_environment(engine, "paper")

    with engine.connect() as connection:
        assert inspect(connection).get_table_names() == []
    engine.dispose()


def test_setting_up_twice_changes_nothing(engine: Engine, settings: Settings) -> None:
    query = text("SELECT environment, created_at FROM app_environment")
    with engine.connect() as connection:
        before = connection.execute(query).all()

    set_up_database(engine, settings.environment)

    with engine.connect() as connection:
        assert connection.execute(query).all() == before


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE app_environment SET environment = 'live'",
        "DELETE FROM app_environment",
        "TRUNCATE app_environment",
    ],
)
def test_the_stamp_cannot_be_changed(engine: Engine, statement: str) -> None:
    with pytest.raises(DBAPIError, match="is not allowed on app_environment"), engine.begin() as c:
        c.execute(text(statement))


def test_there_is_only_one_stamp(engine: Engine) -> None:
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(text("INSERT INTO app_environment (environment) VALUES ('live')"))
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(
            text("INSERT INTO app_environment (only_row, environment) VALUES (false, 'live')")
        )
