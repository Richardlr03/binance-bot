"""The trading engine: strategies, risk settings, decisions, orders and what came of them

Revision ID: 0005
Revises: 0004
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

TIME = sa.DateTime(timezone=True)
AMOUNT = sa.Numeric(38, 18)


def upgrade() -> None:
    op.create_table(
        "bot_state",
        sa.Column("only_row", sa.Boolean, nullable=False, server_default=sa.text("true")),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("reason", sa.Text),
        sa.Column("changed_at", TIME, nullable=False),
        sa.Column("changed_by", sa.Text, nullable=False),
        sa.Column("started_at", TIME),
        sa.Column("trouble", sa.Text),
        sa.Column("trouble_since", TIME),
        sa.Column("last_run_at", TIME),
        sa.Column("checked_at", TIME),
        sa.Column("account", JSONB),
        sa.CheckConstraint(
            "status IN ('stopped', 'starting', 'running', 'emergency stop')",
            name=op.f("ck_bot_state_status"),
        ),
        sa.CheckConstraint(
            "(trouble IS NULL) = (trouble_since IS NULL)", name=op.f("ck_bot_state_trouble")
        ),
        sa.CheckConstraint("only_row", name=op.f("ck_bot_state_one_row")),
        sa.PrimaryKeyConstraint("only_row", name=op.f("pk_bot_state")),
    )
    op.create_table(
        "candles",
        sa.Column("account_kind", sa.Text, nullable=False),
        sa.Column("symbol", sa.Text, nullable=False),
        sa.Column("interval", sa.Text, nullable=False),
        sa.Column("open_time", TIME, nullable=False),
        sa.Column("open", AMOUNT, nullable=False),
        sa.Column("high", AMOUNT, nullable=False),
        sa.Column("low", AMOUNT, nullable=False),
        sa.Column("close", AMOUNT, nullable=False),
        sa.Column("volume", AMOUNT, nullable=False),
        sa.CheckConstraint(
            "account_kind IN ('demo', 'real')", name=op.f("ck_candles_account_kind")
        ),
        sa.CheckConstraint(
            "interval IN ('1m', '3m', '5m', '15m', '30m', '1h', '2h', '4h', '6h', '8h', '12h', "
            "'1d')",
            name=op.f("ck_candles_interval"),
        ),
        sa.PrimaryKeyConstraint(
            "account_kind", "symbol", "interval", "open_time", name=op.f("pk_candles")
        ),
    )
    op.create_table(
        "risk_settings",
        sa.Column("version", sa.BigInteger, sa.Identity(always=True), nullable=False),
        sa.Column("allocation_per_trade", AMOUNT, nullable=False),
        sa.Column("max_per_coin", AMOUNT, nullable=False),
        sa.Column("max_exposure", AMOUNT, nullable=False),
        sa.Column("min_cash_reserve", AMOUNT, nullable=False),
        sa.Column("max_open_positions", sa.Integer, nullable=False),
        sa.Column("max_daily_loss", AMOUNT, nullable=False),
        sa.Column("risk_per_trade", AMOUNT, nullable=False),
        sa.Column("max_slippage", AMOUNT, nullable=False),
        sa.Column("default_stop_loss", AMOUNT),
        sa.Column("default_take_profit", AMOUNT),
        sa.Column("protected_amounts", JSONB, nullable=False),
        sa.Column("created_at", TIME, nullable=False),
        sa.Column("created_by", sa.Text, nullable=False),
        sa.CheckConstraint(
            "allocation_per_trade > 0 AND allocation_per_trade <= 1",
            name=op.f("ck_risk_settings_allocation_per_trade"),
        ),
        sa.CheckConstraint(
            "default_stop_loss > 0 AND default_stop_loss < 1",
            name=op.f("ck_risk_settings_default_stop_loss"),
        ),
        sa.CheckConstraint(
            "default_take_profit > 0", name=op.f("ck_risk_settings_default_take_profit")
        ),
        sa.CheckConstraint(
            "max_daily_loss > 0 AND max_daily_loss <= 1",
            name=op.f("ck_risk_settings_max_daily_loss"),
        ),
        sa.CheckConstraint(
            "max_exposure > 0 AND max_exposure <= 1", name=op.f("ck_risk_settings_max_exposure")
        ),
        sa.CheckConstraint(
            "max_open_positions > 0", name=op.f("ck_risk_settings_max_open_positions")
        ),
        sa.CheckConstraint(
            "max_per_coin > 0 AND max_per_coin <= 1", name=op.f("ck_risk_settings_max_per_coin")
        ),
        sa.CheckConstraint(
            "max_slippage > 0 AND max_slippage <= 1", name=op.f("ck_risk_settings_max_slippage")
        ),
        sa.CheckConstraint("min_cash_reserve >= 0", name=op.f("ck_risk_settings_min_cash_reserve")),
        sa.CheckConstraint(
            "risk_per_trade > 0 AND risk_per_trade <= 1",
            name=op.f("ck_risk_settings_risk_per_trade"),
        ),
        sa.PrimaryKeyConstraint("version", name=op.f("pk_risk_settings")),
    )
    op.create_table(
        "strategies",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("file", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("created_at", TIME, nullable=False),
        sa.Column("active_since", TIME),
        sa.Column("problem", sa.Text),
        sa.Column("archived_at", TIME),
        sa.CheckConstraint(
            "(status = 'archived') = (archived_at IS NOT NULL)", name=op.f("ck_strategies_archived")
        ),
        sa.CheckConstraint(
            "status IN ('paused', 'active', 'archived')", name=op.f("ck_strategies_status")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_strategies")),
    )
    op.create_index(
        "one_strategy_per_name",
        "strategies",
        ["name"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    op.create_table(
        "strategy_files",
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("description", sa.Text),
        sa.Column("fields", JSONB),
        sa.Column("code_hash", sa.Text),
        sa.Column("error", sa.Text),
        sa.Column("found_at", TIME, nullable=False),
        sa.PrimaryKeyConstraint("name", name=op.f("pk_strategy_files")),
    )
    op.create_table(
        "daily_risk",
        sa.Column("account_id", sa.BigInteger, nullable=False),
        sa.Column("day", sa.Date, nullable=False),
        sa.Column("opened_at", TIME, nullable=False),
        sa.Column("opening_equity", AMOUNT, nullable=False),
        sa.Column("equity", AMOUNT, nullable=False),
        sa.Column("transfers", AMOUNT, nullable=False),
        sa.Column("pnl", AMOUNT, nullable=False),
        sa.Column("lowest_pnl", AMOUNT, nullable=False),
        sa.Column("limit_hit_at", TIME),
        sa.Column("amounts", JSONB, nullable=False),
        sa.Column("last_fill_id", sa.BigInteger, nullable=False),
        sa.Column("updated_at", TIME, nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"], ["exchange_accounts.id"], name=op.f("fk_daily_risk_account_id")
        ),
        sa.PrimaryKeyConstraint("account_id", "day", name=op.f("pk_daily_risk")),
    )
    op.create_table(
        "strategy_daily",
        sa.Column("account_id", sa.BigInteger, nullable=False),
        sa.Column("strategy_id", sa.BigInteger, nullable=False),
        sa.Column("symbol", sa.Text, nullable=False),
        sa.Column("day", sa.Date, nullable=False),
        sa.Column("opened_buys", sa.Integer, nullable=False),
        sa.Column("closed_buys", sa.Integer, nullable=False),
        sa.Column("realised_pnl", AMOUNT, nullable=False),
        sa.Column("fees_usdt", AMOUNT, nullable=False),
        sa.Column("unrealised_pnl", AMOUNT, nullable=False),
        sa.Column("value_held", AMOUNT, nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"], ["exchange_accounts.id"], name=op.f("fk_strategy_daily_account_id")
        ),
        sa.ForeignKeyConstraint(
            ["strategy_id"], ["strategies.id"], name=op.f("fk_strategy_daily_strategy_id")
        ),
        sa.PrimaryKeyConstraint(
            "account_id", "strategy_id", "symbol", "day", name=op.f("pk_strategy_daily")
        ),
    )
    op.create_table(
        "strategy_memory",
        sa.Column("account_id", sa.BigInteger, nullable=False),
        sa.Column("strategy_id", sa.BigInteger, nullable=False),
        sa.Column("symbol", sa.Text, nullable=False),
        sa.Column("state", JSONB, nullable=False),
        sa.Column("updated_at", TIME, nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"], ["exchange_accounts.id"], name=op.f("fk_strategy_memory_account_id")
        ),
        sa.ForeignKeyConstraint(
            ["strategy_id"], ["strategies.id"], name=op.f("fk_strategy_memory_strategy_id")
        ),
        sa.PrimaryKeyConstraint(
            "account_id", "strategy_id", "symbol", name=op.f("pk_strategy_memory")
        ),
    )
    op.create_table(
        "strategy_pairs",
        sa.Column("strategy_id", sa.BigInteger, nullable=False),
        sa.Column("symbol", sa.Text, nullable=False),
        sa.Column("enabled", sa.Boolean, nullable=False),
        sa.Column("changed_at", TIME, nullable=False),
        sa.Column("reason", sa.Text),
        sa.ForeignKeyConstraint(
            ["strategy_id"], ["strategies.id"], name=op.f("fk_strategy_pairs_strategy_id")
        ),
        sa.PrimaryKeyConstraint("strategy_id", "symbol", name=op.f("pk_strategy_pairs")),
    )
    op.create_table(
        "strategy_versions",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), nullable=False),
        sa.Column("strategy_id", sa.BigInteger, nullable=False),
        sa.Column("number", sa.Integer, nullable=False),
        sa.Column("parameters", JSONB, nullable=False),
        sa.Column("run_every", sa.Text, nullable=False),
        sa.Column("risk_limits", JSONB, nullable=False),
        sa.Column("budget_usdt", AMOUNT),
        sa.Column("code_hash", sa.Text, nullable=False),
        sa.Column("created_at", TIME, nullable=False),
        sa.Column("created_by", sa.Text, nullable=False),
        sa.CheckConstraint(
            "run_every IN ('1m', '3m', '5m', '15m', '30m', '1h', '2h', '4h', '6h', '8h', '12h', "
            "'1d')",
            name=op.f("ck_strategy_versions_run_every"),
        ),
        sa.CheckConstraint("budget_usdt > 0", name=op.f("ck_strategy_versions_budget")),
        sa.ForeignKeyConstraint(
            ["strategy_id"], ["strategies.id"], name=op.f("fk_strategy_versions_strategy_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_strategy_versions")),
    )
    op.create_index(
        "one_version_per_number", "strategy_versions", ["strategy_id", "number"], unique=True
    )
    op.create_table(
        "evaluations",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), nullable=False),
        sa.Column("account_id", sa.BigInteger, nullable=False),
        sa.Column("strategy_id", sa.BigInteger, nullable=False),
        sa.Column("version_id", sa.BigInteger, nullable=False),
        sa.Column("symbol", sa.Text, nullable=False),
        sa.Column("scheduled_at", TIME, nullable=False),
        sa.Column("started_at", TIME, nullable=False),
        sa.Column("finished_at", TIME),
        sa.Column("signal", sa.Text),
        sa.Column("reason", sa.Text),
        sa.Column("request", JSONB),
        sa.Column("indicators", JSONB),
        sa.Column("market", JSONB),
        sa.Column("error", sa.Text),
        sa.CheckConstraint("signal IN ('buy', 'sell', 'hold')", name=op.f("ck_evaluations_signal")),
        sa.ForeignKeyConstraint(
            ["account_id"], ["exchange_accounts.id"], name=op.f("fk_evaluations_account_id")
        ),
        sa.ForeignKeyConstraint(
            ["strategy_id"], ["strategies.id"], name=op.f("fk_evaluations_strategy_id")
        ),
        sa.ForeignKeyConstraint(
            ["version_id"], ["strategy_versions.id"], name=op.f("fk_evaluations_version_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_evaluations")),
    )
    op.create_index(
        "ix_evaluations_account_id_started_at",
        "evaluations",
        ["account_id", "started_at"],
        unique=False,
    )
    op.create_index(
        "one_decision_per_run",
        "evaluations",
        ["strategy_id", "symbol", "scheduled_at"],
        unique=True,
    )
    op.create_table(
        "risk_decisions",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), nullable=False),
        sa.Column("evaluation_id", sa.BigInteger, nullable=False),
        sa.Column("approved", sa.Boolean, nullable=False),
        sa.Column("explanation", sa.Text, nullable=False),
        sa.Column("quantity", AMOUNT, nullable=False),
        sa.Column("limit_price", AMOUNT),
        sa.Column("limiting_rule", sa.Text),
        sa.Column("checks", JSONB, nullable=False),
        sa.Column("risk_version", sa.BigInteger, nullable=False),
        sa.Column("created_at", TIME, nullable=False),
        sa.ForeignKeyConstraint(
            ["evaluation_id"], ["evaluations.id"], name=op.f("fk_risk_decisions_evaluation_id")
        ),
        sa.ForeignKeyConstraint(
            ["risk_version"], ["risk_settings.version"], name=op.f("fk_risk_decisions_risk_version")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_risk_decisions")),
        sa.UniqueConstraint("evaluation_id", name=op.f("uq_risk_decisions_evaluation_id")),
    )
    op.create_table(
        "orders",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), nullable=False),
        sa.Column("account_id", sa.BigInteger, nullable=False),
        sa.Column("strategy_id", sa.BigInteger, nullable=False),
        sa.Column("decision_id", sa.BigInteger),
        sa.Column("buy_id", sa.BigInteger),
        sa.Column("client_order_id", sa.Text, nullable=False),
        sa.Column("binance_order_id", sa.BigInteger),
        sa.Column("list_client_id", sa.Text),
        sa.Column("binance_list_id", sa.BigInteger),
        sa.Column("symbol", sa.Text, nullable=False),
        sa.Column("side", sa.Text, nullable=False),
        sa.Column("purpose", sa.Text, nullable=False),
        sa.Column("closes", JSONB, server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("requested_quantity", AMOUNT, nullable=False),
        sa.Column("limit_price", AMOUNT),
        sa.Column("stop_price", AMOUNT),
        sa.Column("then_stop_loss", AMOUNT),
        sa.Column("then_take_profit", AMOUNT),
        sa.Column("executed_quantity", AMOUNT, nullable=False, server_default=sa.text("0")),
        sa.Column("executed_usdt", AMOUNT, nullable=False, server_default=sa.text("0")),
        sa.Column("realised_pnl", AMOUNT),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("status_reason", sa.Text),
        sa.Column("ended_by", sa.Text),
        sa.Column("balance_before", AMOUNT),
        sa.Column("balance_after", AMOUNT),
        sa.Column("created_at", TIME, nullable=False),
        sa.Column("sent_at", TIME, nullable=False),
        sa.Column("finished_at", TIME),
        sa.CheckConstraint(
            "ended_by IN ('bot', 'you', 'Binance')", name=op.f("ck_orders_ended_by")
        ),
        sa.CheckConstraint(
            "purpose IN ('buy', 'sell', 'stop-loss', 'take-profit', 'unprotected')",
            name=op.f("ck_orders_purpose"),
        ),
        sa.CheckConstraint("side IN ('buy', 'sell')", name=op.f("ck_orders_side")),
        sa.CheckConstraint(
            "status IN ('sending', 'unknown', 'open', 'cancelling', 'filled', 'partly filled', "
            "'not filled', 'cancelled', 'rejected', 'never placed')",
            name=op.f("ck_orders_status"),
        ),
        sa.CheckConstraint(
            "executed_quantity >= 0 AND executed_quantity <= requested_quantity",
            name=op.f("ck_orders_executed"),
        ),
        sa.CheckConstraint("requested_quantity > 0", name=op.f("ck_orders_requested")),
        sa.ForeignKeyConstraint(
            ["account_id"], ["exchange_accounts.id"], name=op.f("fk_orders_account_id")
        ),
        sa.ForeignKeyConstraint(
            ["buy_id"], ["buys.id"], name=op.f("fk_orders_buy_id"), use_alter=True
        ),
        sa.ForeignKeyConstraint(
            ["decision_id"], ["risk_decisions.id"], name=op.f("fk_orders_decision_id")
        ),
        sa.ForeignKeyConstraint(
            ["strategy_id"], ["strategies.id"], name=op.f("fk_orders_strategy_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_orders")),
        sa.UniqueConstraint("client_order_id", name=op.f("uq_orders_client_order_id")),
    )
    op.create_index(op.f("ix_orders_buy_id"), "orders", ["buy_id"], unique=False)
    op.create_index(op.f("ix_orders_decision_id"), "orders", ["decision_id"], unique=False)
    op.create_index(op.f("ix_orders_strategy_id"), "orders", ["strategy_id"], unique=False)
    op.create_index(
        "ix_orders_unfinished",
        "orders",
        ["account_id"],
        unique=False,
        postgresql_where=sa.text("status IN ('sending', 'unknown', 'cancelling', 'open')"),
    )
    op.create_index(
        "one_row_per_binance_order",
        "orders",
        ["account_id", "symbol", "binance_order_id"],
        unique=True,
    )
    op.create_table(
        "buys",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), nullable=False),
        sa.Column("account_id", sa.BigInteger, nullable=False),
        sa.Column("strategy_id", sa.BigInteger, nullable=False),
        sa.Column("symbol", sa.Text, nullable=False),
        sa.Column("order_id", sa.BigInteger, nullable=False),
        sa.Column("quantity", AMOUNT, nullable=False),
        sa.Column("remaining", AMOUNT, nullable=False),
        sa.Column("cost_usdt", AMOUNT, nullable=False),
        sa.Column("cost_left", AMOUNT, nullable=False),
        sa.Column("fees_usdt", AMOUNT, nullable=False),
        sa.Column("stop_loss", AMOUNT),
        sa.Column("take_profit", AMOUNT),
        sa.Column("protection", sa.Text, nullable=False),
        sa.Column("protection_note", sa.Text),
        sa.Column("refusals", sa.Integer, nullable=False, server_default=sa.text("0")),
        sa.Column("realised_pnl", AMOUNT, nullable=False, server_default=sa.text("0")),
        sa.Column("opened_at", TIME, nullable=False),
        sa.Column("closed_at", TIME),
        sa.CheckConstraint(
            "protection IN ('none', 'needed', 'placed', 'removed', 'refused')",
            name=op.f("ck_buys_protection"),
        ),
        sa.CheckConstraint(
            "(remaining = 0) = (closed_at IS NOT NULL)", name=op.f("ck_buys_closed")
        ),
        sa.CheckConstraint(
            "cost_left >= 0 AND cost_left <= cost_usdt", name=op.f("ck_buys_cost_left")
        ),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_buys_quantity")),
        sa.CheckConstraint(
            "remaining >= 0 AND remaining <= quantity", name=op.f("ck_buys_remaining")
        ),
        sa.ForeignKeyConstraint(
            ["account_id"], ["exchange_accounts.id"], name=op.f("fk_buys_account_id")
        ),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], name=op.f("fk_buys_order_id")),
        sa.ForeignKeyConstraint(
            ["strategy_id"], ["strategies.id"], name=op.f("fk_buys_strategy_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_buys")),
        sa.UniqueConstraint("order_id", name=op.f("uq_buys_order_id")),
    )
    op.create_index(
        "ix_buys_open",
        "buys",
        ["account_id", "symbol"],
        unique=False,
        postgresql_where=sa.text("closed_at IS NULL"),
    )
    op.create_index(op.f("ix_buys_strategy_id"), "buys", ["strategy_id"], unique=False)
    op.create_table(
        "fills",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), nullable=False),
        sa.Column("account_id", sa.BigInteger, nullable=False),
        sa.Column("order_id", sa.BigInteger),
        sa.Column("symbol", sa.Text, nullable=False),
        sa.Column("side", sa.Text, nullable=False),
        sa.Column("binance_trade_id", sa.BigInteger, nullable=False),
        sa.Column("price", AMOUNT, nullable=False),
        sa.Column("quantity", AMOUNT, nullable=False),
        sa.Column("value_usdt", AMOUNT, nullable=False),
        sa.Column("fee", AMOUNT, nullable=False),
        sa.Column("fee_asset", sa.Text, nullable=False),
        sa.Column("fee_usdt", AMOUNT, nullable=False),
        sa.Column("occurred_at", TIME, nullable=False),
        sa.CheckConstraint("side IN ('buy', 'sell')", name=op.f("ck_fills_side")),
        sa.CheckConstraint("quantity > 0 AND price > 0", name=op.f("ck_fills_positive")),
        sa.ForeignKeyConstraint(
            ["account_id"], ["exchange_accounts.id"], name=op.f("fk_fills_account_id")
        ),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], name=op.f("fk_fills_order_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_fills")),
    )
    op.create_index(op.f("ix_fills_order_id"), "fills", ["order_id"], unique=False)
    op.create_index(
        "one_row_per_binance_trade",
        "fills",
        ["account_id", "symbol", "binance_trade_id"],
        unique=True,
    )
    op.create_table(
        "order_events",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), nullable=False),
        sa.Column("order_id", sa.BigInteger, nullable=False),
        sa.Column("from_status", sa.Text),
        sa.Column("to_status", sa.Text, nullable=False),
        sa.Column("note", sa.Text),
        sa.Column("payload", JSONB),
        sa.Column("occurred_at", TIME, nullable=False),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], name=op.f("fk_order_events_order_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_order_events")),
    )
    op.create_index(op.f("ix_order_events_order_id"), "order_events", ["order_id"], unique=False)
    op.create_table(
        "buy_closes",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), nullable=False),
        sa.Column("buy_id", sa.BigInteger, nullable=False),
        sa.Column("fill_id", sa.BigInteger),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("quantity", AMOUNT, nullable=False),
        sa.Column("cost_usdt", AMOUNT, nullable=False),
        sa.Column("proceeds_usdt", AMOUNT, nullable=False),
        sa.Column("fee_usdt", AMOUNT, nullable=False),
        sa.Column("realised_pnl", AMOUNT, nullable=False),
        sa.Column("closed_at", TIME, nullable=False),
        sa.CheckConstraint(
            "kind IN ('signal', 'stop-loss', 'take-profit', 'unprotected', 'by hand', 'fees', "
            "'missing', 'leftover', 'reset')",
            name=op.f("ck_buy_closes_kind"),
        ),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_buy_closes_quantity")),
        sa.CheckConstraint(
            "realised_pnl = proceeds_usdt - fee_usdt - cost_usdt", name=op.f("ck_buy_closes_result")
        ),
        sa.ForeignKeyConstraint(["buy_id"], ["buys.id"], name=op.f("fk_buy_closes_buy_id")),
        sa.ForeignKeyConstraint(["fill_id"], ["fills.id"], name=op.f("fk_buy_closes_fill_id")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_buy_closes")),
    )
    op.create_index(op.f("ix_buy_closes_fill_id"), "buy_closes", ["fill_id"], unique=False)
    op.create_index("one_row_per_fill", "buy_closes", ["buy_id", "fill_id"], unique=True)
    op.add_column("exchange_accounts", sa.Column("event_at", TIME))
    op.add_column("programs", sa.Column("problem", sa.Text))
    op.add_column("trading_pairs", sa.Column("rules", JSONB))
    # An order and the buy that it protects refer to each other.
    op.create_foreign_key(op.f("fk_orders_buy_id"), "orders", "buys", ["buy_id"], ["id"])

    op.execute(
        "INSERT INTO bot_state (status, changed_at, changed_by) VALUES ('stopped', now(), 'setup')"
    )
    # Settings and what happened to an order are only ever added to.
    for table in ("strategy_versions", "risk_settings", "order_events"):
        op.execute(
            f"CREATE TRIGGER refuse_change BEFORE UPDATE OR DELETE OR TRUNCATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION refuse_change()"
        )
    op.drop_constraint(op.f("ck_sync_runs_trigger"), "sync_runs")
    op.create_check_constraint(
        op.f("ck_sync_runs_trigger"),
        "sync_runs",
        "trigger IN ('first', 'manual', 'scheduled', 'event')",
    )
    # So that the next sync reads the pairs again, now with the rules for their orders.
    op.execute("UPDATE trading_pairs SET updated_at = updated_at - interval '1 day'")


def downgrade() -> None:
    raise NotImplementedError("Migrations only go forward. To go back, restore a backup.")
