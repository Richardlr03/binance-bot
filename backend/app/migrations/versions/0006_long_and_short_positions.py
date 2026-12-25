"""Long and short positions, and several signals in one run

What the bot bought before becomes a long, and every answer of a strategy a signal.

Revision ID: 0006
Revises: 0005
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

TIME = sa.DateTime(timezone=True)
AMOUNT = sa.Numeric(38, 18)


def upgrade() -> None:
    _signals()
    _positions()
    _orders()
    _results_by_day()
    # A coin that was bought back to close a short.
    op.drop_constraint(op.f("ck_lot_disposals_kind"), "lot_disposals")
    op.create_check_constraint(
        op.f("ck_lot_disposals_kind"),
        "lot_disposals",
        "kind IN ('sale', 'short', 'fee', 'reward', 'withdrawal', 'withdrawal fee')",
    )
    for name in ("in_shorts", "shorts_entry"):
        op.add_column(
            "snapshot_assets",
            sa.Column(name, AMOUNT, nullable=False, server_default=sa.text("0")),
        )
        op.alter_column("snapshot_assets", name, server_default=None)
    # What the bot traded counts by position now, so the figures are worked out again.
    op.execute("UPDATE figures SET wanted = wanted + 1")
    # Saved in a different form from now on. The engine looks at the account again anyway.
    op.execute("UPDATE bot_state SET account = NULL, checked_at = NULL")


def _signals() -> None:
    op.create_table(
        "signals",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), nullable=False),
        sa.Column("evaluation_id", sa.BigInteger, nullable=False),
        sa.Column("number", sa.Integer, nullable=False),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("reason", sa.Text, nullable=False),
        sa.Column("request", JSONB),
        sa.Column("indicators", JSONB),
        sa.CheckConstraint(
            "kind IN ('hold', 'open long', 'open short', 'close')", name=op.f("ck_signals_kind")
        ),
        sa.ForeignKeyConstraint(
            ["evaluation_id"], ["evaluations.id"], name=op.f("fk_signals_evaluation_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_signals")),
    )
    op.execute("""
        INSERT INTO signals (evaluation_id, number, kind, reason, request, indicators)
        SELECT id, 1,
            CASE signal WHEN 'buy' THEN 'open long' WHEN 'sell' THEN 'close' ELSE 'hold' END,
            coalesce(reason, ''),
            CASE signal
                -- It named the buys to sell completely, or a part of everything.
                WHEN 'sell' THEN jsonb_strip_nulls(jsonb_build_object(
                    'position', request -> 'buys' -> 0,
                    'fraction', coalesce(request ->> 'fraction', '1')
                ))
                ELSE request
            END,
            indicators
        FROM evaluations WHERE signal IS NOT NULL ORDER BY id
    """)
    op.create_index("one_signal_per_number", "signals", ["evaluation_id", "number"], unique=True)
    op.create_index(
        "ix_signals_acting",
        "signals",
        ["evaluation_id"],
        postgresql_where=sa.text("kind <> 'hold'"),
    )

    op.add_column("risk_decisions", sa.Column("signal_id", sa.BigInteger))
    op.execute("""
        UPDATE risk_decisions SET signal_id = signals.id
        FROM signals WHERE signals.evaluation_id = risk_decisions.evaluation_id
    """)
    op.alter_column("risk_decisions", "signal_id", nullable=False)
    op.create_foreign_key(
        op.f("fk_risk_decisions_signal_id"), "risk_decisions", "signals", ["signal_id"], ["id"]
    )
    op.create_unique_constraint(
        op.f("uq_risk_decisions_signal_id"), "risk_decisions", ["signal_id"]
    )
    op.drop_column("risk_decisions", "evaluation_id")

    for name in ("signal", "reason", "request", "indicators"):
        op.drop_column("evaluations", name)
    # What the strategy was given, in the form that the pages read now.
    op.execute("""
        UPDATE evaluations SET market = market - 'open_buys' - 'bought' - 'already_held'
            || jsonb_build_object(
                'open_positions', (
                    SELECT coalesce(jsonb_agg(buy || '{"side": "long"}'), '[]')
                    FROM jsonb_array_elements(market -> 'open_buys') AS open_buys (buy)
                ),
                'coins_available', market -> 'already_held'
            )
        WHERE jsonb_typeof(market) = 'object'
    """)
    op.create_index(
        "ix_evaluations_failed",
        "evaluations",
        ["id"],
        postgresql_where=sa.text("error IS NOT NULL"),
    )


def _positions() -> None:
    op.create_table(
        "positions",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), nullable=False),
        sa.Column("account_id", sa.BigInteger, nullable=False),
        sa.Column("strategy_id", sa.BigInteger, nullable=False),
        sa.Column("symbol", sa.Text, nullable=False),
        sa.Column("side", sa.Text, nullable=False),
        sa.Column("order_id", sa.BigInteger, nullable=False),
        sa.Column("quantity", AMOUNT, nullable=False),
        sa.Column("remaining", AMOUNT, nullable=False),
        sa.Column("entry_price", AMOUNT, nullable=False),
        sa.Column("entry_usdt", AMOUNT, nullable=False),
        sa.Column("entry_left", AMOUNT, nullable=False),
        sa.Column("fees_usdt", AMOUNT, nullable=False),
        sa.Column("stop_loss", AMOUNT),
        sa.Column("take_profit", AMOUNT),
        sa.Column("protection", sa.Text, nullable=False),
        sa.Column("protection_note", sa.Text),
        sa.Column("refusals", sa.Integer, nullable=False, server_default=sa.text("0")),
        sa.Column("realised_pnl", AMOUNT, nullable=False, server_default=sa.text("0")),
        sa.Column("opened_at", TIME, nullable=False),
        sa.Column("closed_at", TIME),
        sa.CheckConstraint("side IN ('long', 'short')", name=op.f("ck_positions_side")),
        sa.CheckConstraint(
            "protection IN ('none', 'needed', 'placed', 'removed', 'refused')",
            name=op.f("ck_positions_protection"),
        ),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_positions_quantity")),
        sa.CheckConstraint(
            "remaining >= 0 AND remaining <= quantity", name=op.f("ck_positions_remaining")
        ),
        sa.CheckConstraint(
            "entry_left >= 0 AND entry_left <= entry_usdt", name=op.f("ck_positions_entry_left")
        ),
        sa.CheckConstraint(
            "(remaining = 0) = (closed_at IS NOT NULL)", name=op.f("ck_positions_closed")
        ),
        sa.CheckConstraint(
            "side = 'long' OR stop_loss IS NOT NULL", name=op.f("ck_positions_short_has_stop_loss")
        ),
        sa.ForeignKeyConstraint(
            ["account_id"], ["exchange_accounts.id"], name=op.f("fk_positions_account_id")
        ),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], name=op.f("fk_positions_order_id")),
        sa.ForeignKeyConstraint(
            ["strategy_id"], ["strategies.id"], name=op.f("fk_positions_strategy_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_positions")),
        sa.UniqueConstraint("order_id", name=op.f("uq_positions_order_id")),
    )
    op.execute("""
        INSERT INTO positions (
            id, account_id, strategy_id, symbol, side, order_id, quantity, remaining, entry_price,
            entry_usdt, entry_left, fees_usdt, stop_loss, take_profit, protection, protection_note,
            refusals, realised_pnl, opened_at, closed_at
        )
        OVERRIDING SYSTEM VALUE
        SELECT id, account_id, strategy_id, symbol, 'long', order_id, quantity, remaining,
            coalesce(
                (
                    SELECT sum(value_usdt) / sum(fills.quantity)
                    FROM fills WHERE fills.order_id = buys.order_id
                ),
                cost_usdt / quantity
            ),
            cost_usdt, cost_left, fees_usdt, stop_loss, take_profit, protection, protection_note,
            refusals, realised_pnl, opened_at, closed_at
        FROM buys ORDER BY id
    """)
    _continue_numbers("positions")
    op.create_index(op.f("ix_positions_strategy_id"), "positions", ["strategy_id"])
    op.create_index(
        "ix_positions_open",
        "positions",
        ["account_id", "symbol"],
        postgresql_where=sa.text("closed_at IS NULL"),
    )

    op.create_table(
        "position_closes",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), nullable=False),
        sa.Column("position_id", sa.BigInteger, nullable=False),
        sa.Column("fill_id", sa.BigInteger),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("quantity", AMOUNT, nullable=False),
        sa.Column("entry_usdt", AMOUNT, nullable=False),
        sa.Column("exit_usdt", AMOUNT, nullable=False),
        sa.Column("fee_usdt", AMOUNT, nullable=False),
        sa.Column("realised_pnl", AMOUNT, nullable=False),
        sa.Column("closed_at", TIME, nullable=False),
        sa.CheckConstraint(
            "kind IN ('signal', 'stop-loss', 'take-profit', 'unprotected', 'by hand', 'fees', "
            "'missing', 'leftover', 'reset')",
            name=op.f("ck_position_closes_kind"),
        ),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_position_closes_quantity")),
        sa.CheckConstraint(
            "realised_pnl = exit_usdt - entry_usdt - fee_usdt"
            " OR realised_pnl = entry_usdt - exit_usdt - fee_usdt",
            name=op.f("ck_position_closes_result"),
        ),
        sa.ForeignKeyConstraint(["fill_id"], ["fills.id"], name=op.f("fk_position_closes_fill_id")),
        sa.ForeignKeyConstraint(
            ["position_id"], ["positions.id"], name=op.f("fk_position_closes_position_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_position_closes")),
    )
    op.execute("""
        INSERT INTO position_closes (
            id, position_id, fill_id, kind, quantity, entry_usdt, exit_usdt, fee_usdt, realised_pnl,
            closed_at
        )
        OVERRIDING SYSTEM VALUE
        SELECT id, buy_id, fill_id, kind, quantity, cost_usdt, proceeds_usdt, fee_usdt,
            realised_pnl, closed_at
        FROM buy_closes ORDER BY id
    """)
    _continue_numbers("position_closes")
    op.create_index(op.f("ix_position_closes_fill_id"), "position_closes", ["fill_id"])
    op.create_index(
        "one_close_per_fill", "position_closes", ["position_id", "fill_id"], unique=True
    )
    op.drop_table("buy_closes")


def _orders() -> None:
    op.add_column("orders", sa.Column("position_id", sa.BigInteger))
    op.drop_constraint(op.f("ck_orders_purpose"), "orders")
    op.execute("""
        UPDATE orders SET
            -- One sale could close several of them. The first one stands for all.
            position_id = coalesce(buy_id, (closes -> 0 ->> 'buy')::bigint),
            purpose = CASE purpose WHEN 'buy' THEN 'open' WHEN 'sell' THEN 'close' ELSE purpose END
    """)
    op.create_check_constraint(
        op.f("ck_orders_purpose"),
        "orders",
        "purpose IN ('open', 'close', 'stop-loss', 'take-profit', 'unprotected')",
    )
    op.create_foreign_key(
        op.f("fk_orders_position_id"), "orders", "positions", ["position_id"], ["id"]
    )
    op.create_index(op.f("ix_orders_position_id"), "orders", ["position_id"])
    op.drop_column("orders", "buy_id")
    op.drop_column("orders", "closes")
    op.drop_table("buys")


def _results_by_day() -> None:
    op.execute("CREATE TEMPORARY TABLE days_before ON COMMIT DROP AS SELECT * FROM strategy_daily")
    op.drop_table("strategy_daily")
    op.create_table(
        "strategy_daily",
        sa.Column("account_id", sa.BigInteger, nullable=False),
        sa.Column("strategy_id", sa.BigInteger, nullable=False),
        sa.Column("symbol", sa.Text, nullable=False),
        sa.Column("side", sa.Text, nullable=False),
        sa.Column("day", sa.Date, nullable=False),
        sa.Column("opened", sa.Integer, nullable=False),
        sa.Column("closed", sa.Integer, nullable=False),
        sa.Column("realised_pnl", AMOUNT, nullable=False),
        sa.Column("fees_usdt", AMOUNT, nullable=False),
        sa.Column("unrealised_pnl", AMOUNT, nullable=False),
        sa.Column("value_open", AMOUNT, nullable=False),
        sa.CheckConstraint("side IN ('long', 'short')", name=op.f("ck_strategy_daily_side")),
        sa.ForeignKeyConstraint(
            ["account_id"], ["exchange_accounts.id"], name=op.f("fk_strategy_daily_account_id")
        ),
        sa.ForeignKeyConstraint(
            ["strategy_id"], ["strategies.id"], name=op.f("fk_strategy_daily_strategy_id")
        ),
        sa.PrimaryKeyConstraint(
            "account_id", "strategy_id", "symbol", "side", "day", name=op.f("pk_strategy_daily")
        ),
    )
    op.execute("""
        INSERT INTO strategy_daily (
            account_id, strategy_id, symbol, side, day, opened, closed, realised_pnl, fees_usdt,
            unrealised_pnl, value_open
        )
        SELECT account_id, strategy_id, symbol, 'long', day, opened_buys, closed_buys, realised_pnl,
            fees_usdt, unrealised_pnl, value_held
        FROM days_before
    """)
    # The engine begins to look at the positions of a day on their own.
    op.add_column(
        "daily_risk",
        sa.Column("positions_pnl", AMOUNT, nullable=False, server_default=sa.text("0")),
    )
    op.alter_column("daily_risk", "positions_pnl", server_default=None)
    op.add_column("daily_risk", sa.Column("opening_positions", AMOUNT))


def _continue_numbers(table: str) -> None:
    """The next row gets the next number, and not one that was copied."""
    op.execute(
        f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), max(id)) FROM {table} "  # noqa: S608
        "HAVING max(id) IS NOT NULL"
    )


def downgrade() -> None:
    raise NotImplementedError("Migrations only go forward. To go back, restore a backup.")
