"""The tables the migrations make must be the tables the code expects."""

from decimal import Decimal as D
from typing import Any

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
                "SELECT exchange_user_id, wanted > done "
                "FROM figures JOIN exchange_accounts ON exchange_accounts.id = account_id"
            )
        )
        assert waiting.all() == [("has a history", True)]
    engine.dispose()


# Two buys. A strategy closed the first one, and the other one still has its stop-loss. Every row
# is as version 0005 wrote it. In a new database, every table begins with the number 1.
BEFORE_POSITIONS = """
    INSERT INTO exchange_accounts (exchange, kind, exchange_user_id, connected_at)
    VALUES ('binance', 'demo', '1', now());

    INSERT INTO figures (account_id, wanted, done) VALUES (1, 5, 5);

    INSERT INTO risk_settings (allocation_per_trade, max_per_coin, max_exposure, min_cash_reserve,
        max_open_positions, max_daily_loss, risk_per_trade, max_slippage, protected_amounts,
        created_at, created_by)
    VALUES (0.1, 0.3, 0.5, 0, 5, 0.03, 0.01, 0.01, '{}', now(), 'you');

    INSERT INTO strategies (name, file, status, version, created_at)
    VALUES ('Mine', 'mine', 'paused', 1, now());

    INSERT INTO strategy_versions (strategy_id, number, parameters, run_every, risk_limits,
        code_hash, created_at, created_by)
    VALUES (1, 1, '{}', '1h', '{}', 'abc', now(), 'you');

    INSERT INTO evaluations (account_id, strategy_id, version_id, symbol, scheduled_at, started_at,
        signal, reason, request, indicators, market, error)
    VALUES
        (1, 1, 1, 'BTCUSDT', '2026-12-01 01:00Z', now(), 'buy', 'goes up',
            '{"stop_loss": "45000"}', '{"average": "49000"}',
            '{"bid": "50000", "open_buys": [], "bought": "0", "already_held": "0.5",
            "cash_available": "900"}', NULL),
        (1, 1, 1, 'BTCUSDT', '2026-12-01 02:00Z', now(), 'buy', 'goes up',
            '{"stop_loss": "46000"}', NULL, NULL, NULL),
        (1, 1, 1, 'BTCUSDT', '2026-12-01 03:00Z', now(), 'sell', 'high enough',
            '{"buys": [1]}', NULL,
            '{"bid": "52000", "open_buys": [{"id": 1, "quantity": "0.00999", "price": "50050"}],
            "bought": "0.00999", "already_held": "0.5", "cash_available": "800"}', NULL),
        (1, 1, 1, 'BTCUSDT', '2026-12-01 04:00Z', now(), 'sell', 'half of it',
            '{"fraction": "0.5"}', NULL, NULL, NULL),
        (1, 1, 1, 'BTCUSDT', '2026-12-01 05:00Z', now(), 'hold', 'nothing to do',
            NULL, NULL, NULL, NULL),
        (1, 1, 1, 'BTCUSDT', '2026-12-01 06:00Z', now(), NULL, NULL,
            NULL, NULL, NULL, 'it broke');

    INSERT INTO risk_decisions (evaluation_id, approved, explanation, quantity, limit_price, checks,
        risk_version, created_at)
    VALUES
        (1, true, 'why', 0.01, 50500, '[]', 1, now()),
        (2, true, 'why', 0.01, 50500, '[]', 1, now()),
        (3, true, 'why', 0.00999, 51480, '[]', 1, now()),
        (4, false, 'There is nothing that it may sell.', 0, NULL, '[]', 1, now());

    INSERT INTO orders (account_id, strategy_id, decision_id, client_order_id, symbol, side,
        purpose, closes, requested_quantity, executed_quantity, status, created_at, sent_at)
    VALUES
        (1, 1, 1, 'bnbot-1', 'BTCUSDT', 'buy', 'buy', '[]', 0.01, 0.01, 'filled', now(), now()),
        (1, 1, 2, 'bnbot-2', 'BTCUSDT', 'buy', 'buy', '[]', 0.01, 0.01, 'filled', now(), now()),
        (1, 1, 3, 'bnbot-3', 'BTCUSDT', 'sell', 'sell', '[{"buy": 1, "quantity": "0.00999"}]',
            0.00999, 0.00999, 'filled', now(), now()),
        (1, 1, NULL, 'bnbot-4', 'BTCUSDT', 'sell', 'stop-loss', '[]', 0.00999, 0, 'open', now(),
            now());

    INSERT INTO fills (account_id, order_id, symbol, side, binance_trade_id, price, quantity,
        value_usdt, fee, fee_asset, fee_usdt, occurred_at)
    VALUES
        (1, 1, 'BTCUSDT', 'buy', 11, 50000, 0.004, 200, 0.000004, 'BTC', 0.2, now()),
        (1, 1, 'BTCUSDT', 'buy', 12, 50100, 0.006, 300.6, 0.000006, 'BTC', 0.3006, now()),
        (1, 3, 'BTCUSDT', 'sell', 13, 52000, 0.00999, 519.48, 0.51948, 'USDT', 0.51948, now());

    INSERT INTO buys (account_id, strategy_id, symbol, order_id, quantity, remaining, cost_usdt,
        cost_left, fees_usdt, stop_loss, protection, realised_pnl, opened_at, closed_at)
    VALUES
        (1, 1, 'BTCUSDT', 1, 0.00999, 0, 500.6, 0, 1.02008, 45000, 'none', 18.36052, now(), now()),
        (1, 1, 'BTCUSDT', 2, 0.00999, 0.00999, 501, 501, 0.501, 46000, 'placed', 0, now(), NULL);
    UPDATE orders SET buy_id = 2 WHERE purpose = 'stop-loss';

    INSERT INTO buy_closes (buy_id, fill_id, kind, quantity, cost_usdt, proceeds_usdt, fee_usdt,
        realised_pnl, closed_at)
    VALUES (1, 3, 'signal', 0.00999, 500.6, 519.48, 0.51948, 18.36052, now());

    INSERT INTO strategy_daily (account_id, strategy_id, symbol, day, opened_buys, closed_buys,
        realised_pnl, fees_usdt, unrealised_pnl, value_held)
    VALUES (1, 1, 'BTCUSDT', '2026-12-01', 2, 1, 18.36052, 1.5, 3, 503);

    INSERT INTO daily_risk (account_id, day, opened_at, opening_equity, equity, transfers, pnl,
        lowest_pnl, amounts, last_fill_id, updated_at)
    VALUES (1, '2026-12-01', now(), 1000, 1021, 0, 21, -2, '{}', 3, now());

    UPDATE bot_state SET account = '{"at": "in an old form"}', checked_at = now();
"""


def test_buys_from_before_become_longs(empty_database: NewDatabase) -> None:
    engine = make_engine(empty_database())

    def rows(question: str) -> list[tuple[Any, ...]]:
        return [tuple(row) for row in connection.exec_driver_sql(question)]

    with engine.begin() as connection:
        config = migration_config(connection)
        command.upgrade(config, "0005")
        connection.exec_driver_sql(BEFORE_POSITIONS)
        command.upgrade(config, "head")

        assert rows(
            "SELECT evaluation_id, number, kind, reason, request FROM signals ORDER BY 1"
        ) == [
            (1, 1, "open long", "goes up", {"stop_loss": "45000"}),
            (2, 1, "open long", "goes up", {"stop_loss": "46000"}),
            (3, 1, "close", "high enough", {"position": 1, "fraction": "1"}),
            (4, 1, "close", "half of it", {"fraction": "0.5"}),
            (5, 1, "hold", "nothing to do", None),
        ]
        assert rows("SELECT indicators FROM signals WHERE evaluation_id = 1") == [
            ({"average": "49000"},)
        ]
        assert rows(
            "SELECT evaluation_id, risk_decisions.id, approved FROM risk_decisions "
            "JOIN signals ON signals.id = signal_id ORDER BY 1"
        ) == [(1, 1, True), (2, 2, True), (3, 3, True), (4, 4, False)]
        assert rows("SELECT id, market FROM evaluations WHERE market IS NOT NULL ORDER BY 1") == [
            (
                1,
                {
                    "bid": "50000",
                    "open_positions": [],
                    "coins_available": "0.5",
                    "cash_available": "900",
                },
            ),
            (
                3,
                {
                    "bid": "52000",
                    "open_positions": [
                        {"id": 1, "side": "long", "quantity": "0.00999", "price": "50050"}
                    ],
                    "coins_available": "0.5",
                    "cash_available": "800",
                },
            ),
        ]

        # From its trades, and for the second one, which has none here, from what it had cost.
        assert rows(
            "SELECT id, side, order_id, remaining, round(entry_price, 2), entry_usdt, entry_left, "
            "realised_pnl, protection, closed_at IS NULL FROM positions ORDER BY id"
        ) == [
            (1, "long", 1, 0, 50060, D("500.6"), 0, D("18.36052"), "none", False),
            (2, "long", 2, D("0.00999"), D("50150.15"), 501, 501, 0, "placed", True),
        ]
        assert rows(
            "SELECT position_id, fill_id, kind, entry_usdt, exit_usdt, fee_usdt, realised_pnl "
            "FROM position_closes"
        ) == [(1, 3, "signal", D("500.6"), D("519.48"), D("0.51948"), D("18.36052"))]
        assert rows("SELECT id, purpose, position_id FROM orders ORDER BY id") == [
            (1, "open", None),
            (2, "open", None),
            (3, "close", 1),
            (4, "stop-loss", 2),
        ]
        assert rows(
            "SELECT side, opened, closed, realised_pnl, unrealised_pnl, value_open "
            "FROM strategy_daily"
        ) == [("long", 2, 1, D("18.36052"), 3, 503)]
        assert rows("SELECT pnl, positions_pnl, opening_positions, lowest_pnl FROM daily_risk") == [
            (21, 0, None, -2)
        ]
        assert rows("SELECT account, checked_at FROM bot_state") == [(None, None)]
        assert rows("SELECT wanted > done FROM figures") == [(True,)]

        # The next rows get new numbers.
        for table in ("positions", "position_closes"):
            [(last,)] = rows(f"SELECT max(id) FROM {table}")  # noqa: S608
            assert rows(f"SELECT nextval(pg_get_serial_sequence('{table}', 'id'))") == [(last + 1,)]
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
