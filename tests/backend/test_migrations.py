"""The tables the migrations make must be the tables the code expects."""

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

import app.engine.models
import app.portfolio.models  # noqa: F401 - both add their tables to the metadata below
from app.core.db import make_engine
from app.core.migrate import migration_config
from app.core.models import Base
from conftest import NewDatabase


def test_migrations_match_the_models(engine: Engine) -> None:
    with engine.connect() as connection:
        context = MigrationContext.configure(connection, opts={"compare_server_default": True})
        assert compare_metadata(context, Base.metadata) == []


def test_rules_match_the_models(engine: Engine, empty_database: NewDatabase) -> None:
    """The comparison above skips the rules about allowed values, so these are compared as well."""
    from_models = make_engine(empty_database())
    Base.metadata.create_all(from_models)
    assert _rules(engine) == _rules(from_models)
    from_models.dispose()


def test_a_key_from_before_demo_trading_is_for_the_real_account(
    empty_database: NewDatabase,
) -> None:
    engine = make_engine(empty_database())
    with engine.begin() as connection:
        config = migration_config(connection)
        command.upgrade(config, "0002")
        for statement in (
            "INSERT INTO exchange_accounts (exchange, kind, exchange_user_id, connected_at) "
            "VALUES ('binance', 'real', '1', now())",
            "INSERT INTO binance_credentials (key_type, status, created_at, account_id) "
            "SELECT 'hmac', 'connected', now(), id FROM exchange_accounts",
            "INSERT INTO balance_differences "
            "(account_id, asset, ledger_amount, binance_amount, difference, checked_at) "
            "SELECT id, 'BTC', 1, 1, 0, '2026-01-01T00:00:00Z' FROM exchange_accounts",
        ):
            connection.execute(text(statement))
        command.upgrade(config, "head")
        assert connection.scalar(text("SELECT account_kind FROM binance_credentials")) == "real"
        assert connection.scalar(text("SELECT history_from FROM exchange_accounts")) is None
        assert connection.scalar(text("SELECT since = checked_at FROM balance_differences"))
    engine.dispose()


def test_a_history_from_before_the_figures_gets_them(empty_database: NewDatabase) -> None:
    """The order of every trade is filled in, and the sync program works out the rest."""
    engine = make_engine(empty_database())
    with engine.begin() as connection:
        config = migration_config(connection)
        command.upgrade(config, "0003")
        for statement in (
            "INSERT INTO exchange_accounts (exchange, kind, exchange_user_id, connected_at) "
            "VALUES ('binance', 'demo', 'not read yet', now())",
            "INSERT INTO exchange_accounts "
            "(exchange, kind, exchange_user_id, connected_at, disconnected_at, updated_at) "
            "VALUES ('binance', 'demo', 'has a history', now(), now(), now())",
            "INSERT INTO raw_records "
            "(account_id, stream, scope, binance_id, payload, origin, fetched_at) "
            "SELECT id, stream, '', '1', payload::jsonb, 'binance', now() "
            "FROM exchange_accounts, (VALUES "
            "('trades', '{\"id\": 1, \"orderId\": 940708407462087195}'), "
            "('converts', '{\"orderId\": 5}')) AS made (stream, payload) "
            "WHERE exchange_user_id = 'has a history'",
            "INSERT INTO transactions (account_id, raw_record_id, type, occurred_at, origin) "
            "SELECT account_id, id, rtrim(stream, 's'), now(), 'binance' FROM raw_records",
        ):
            connection.exec_driver_sql(statement)
        command.upgrade(config, "head")
        orders = connection.execute(text("SELECT type, order_id FROM transactions ORDER BY type"))
        assert orders.all() == [("convert", None), ("trade", 940708407462087195)]
        waiting = connection.execute(
            text(
                "SELECT exchange_user_id, wanted, done "
                "FROM figures JOIN exchange_accounts ON exchange_accounts.id = account_id"
            )
        )
        assert waiting.all() == [("has a history", 1, 0)]
    engine.dispose()


def _rules(engine: Engine) -> set[tuple[str, ...]]:
    with engine.connect() as connection:
        constraints = connection.execute(
            text(
                "SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid) "
                "FROM pg_constraint WHERE connamespace = 'public'::regnamespace"
            )
        )
        indexes = connection.execute(
            text("SELECT tablename, indexname, indexdef FROM pg_indexes WHERE schemaname='public'")
        )
        found = {tuple(row) for result in (constraints, indexes) for row in result}
    return {row for row in found if row[0] != "alembic_version"}


@pytest.mark.parametrize("table", ["audit_log", "raw_records"])
@pytest.mark.parametrize("change", ["UPDATE {} SET id = DEFAULT", "DELETE FROM {}", "TRUNCATE {}"])
def test_what_happened_cannot_be_rewritten(engine: Engine, table: str, change: str) -> None:
    # The whole table at once, together with the tables that point to it.
    statement = change.format(table) + (" CASCADE" if change.startswith("TRUNCATE") else "")
    with (
        pytest.raises(DBAPIError, match=f"is not allowed on {table}"),
        engine.begin() as connection,
    ):
        connection.execute(text(statement))
