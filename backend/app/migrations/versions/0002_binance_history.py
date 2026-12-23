"""The Binance connection and your real history

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

TIME = sa.DateTime(timezone=True)
AMOUNT = sa.Numeric(38, 18)


def upgrade() -> None:
    op.create_table(
        "exchange_accounts",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), nullable=False),
        sa.Column("exchange", sa.Text, nullable=False),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("exchange_user_id", sa.Text),
        sa.Column("account_type", sa.Text),
        sa.Column("maker_fee", AMOUNT),
        sa.Column("taker_fee", AMOUNT),
        sa.Column("other_wallets", postgresql.JSONB),
        sa.Column("connected_at", TIME, nullable=False),
        sa.Column("disconnected_at", TIME),
        sa.Column("updated_at", TIME),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_exchange_accounts")),
        _one_of("exchange_accounts", "kind", "real", "simulated"),
    )
    op.create_index(
        "one_history_per_account",
        "exchange_accounts",
        ["exchange", "kind", "exchange_user_id"],
        unique=True,
    )
    op.create_index(
        "one_connected_account",
        "exchange_accounts",
        [sa.text("(true)")],
        unique=True,
        postgresql_where=sa.text("kind = 'real' AND disconnected_at IS NULL"),
    )

    op.create_table(
        "binance_credentials",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), nullable=False),
        sa.Column("account_id", sa.BigInteger),
        sa.Column("key_type", sa.Text, nullable=False),
        sa.Column("public_key", sa.Text),
        sa.Column("api_key_last4", sa.Text),
        sa.Column("sealed_api_key", sa.LargeBinary),
        sa.Column("sealed_secret", sa.LargeBinary),
        sa.Column("permissions", postgresql.JSONB),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("status_reason", sa.Text),
        sa.Column("created_at", TIME, nullable=False),
        sa.Column("checked_at", TIME),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_binance_credentials")),
        _belongs_to_account("binance_credentials"),
        _one_of("binance_credentials", "key_type", "ed25519", "hmac"),
        _one_of(
            "binance_credentials",
            "status",
            "preparing",
            "checking",
            "connected",
            "failing",
            "refused",
        ),
    )
    op.create_index("one_credential", "binance_credentials", [sa.text("(true)")], unique=True)

    op.create_table(
        "balances",
        sa.Column("account_id", sa.BigInteger, nullable=False),
        sa.Column("wallet", sa.Text, nullable=False),
        sa.Column("asset", sa.Text, nullable=False),
        sa.Column("free", AMOUNT, nullable=False),
        sa.Column("locked", AMOUNT, nullable=False),
        sa.Column("as_of", TIME, nullable=False),
        sa.PrimaryKeyConstraint("account_id", "wallet", "asset", name=op.f("pk_balances")),
        _belongs_to_account("balances"),
        _one_of("balances", "wallet", "spot", "funding", "earn"),
    )

    op.create_table(
        "open_orders",
        sa.Column("account_id", sa.BigInteger, nullable=False),
        sa.Column("symbol", sa.Text, nullable=False),
        sa.Column("order_id", sa.BigInteger, nullable=False),
        sa.Column("side", sa.Text, nullable=False),
        sa.Column("type", sa.Text, nullable=False),
        sa.Column("price", AMOUNT, nullable=False),
        sa.Column("stop_price", AMOUNT, nullable=False),
        sa.Column("quantity", AMOUNT, nullable=False),
        sa.Column("executed_quantity", AMOUNT, nullable=False),
        sa.Column("placed_at", TIME, nullable=False),
        sa.PrimaryKeyConstraint("account_id", "symbol", "order_id", name=op.f("pk_open_orders")),
        _belongs_to_account("open_orders"),
    )

    op.create_table(
        "trading_pairs",
        sa.Column("symbol", sa.Text, nullable=False),
        sa.Column("base_asset", sa.Text, nullable=False),
        sa.Column("quote_asset", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("updated_at", TIME, nullable=False),
        sa.PrimaryKeyConstraint("symbol", name=op.f("pk_trading_pairs")),
    )

    run_statuses = ("waiting", "running", "finished", "failed", "stopped")
    op.create_table(
        "sync_runs",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), nullable=False),
        sa.Column("account_id", sa.BigInteger, nullable=False),
        sa.Column("trigger", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("requested_at", TIME, nullable=False),
        sa.Column("started_at", TIME),
        sa.Column("finished_at", TIME),
        sa.Column("error", sa.Text),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sync_runs")),
        _belongs_to_account("sync_runs"),
        _one_of("sync_runs", "trigger", "first", "manual", "scheduled"),
        _one_of("sync_runs", "status", *run_statuses),
    )
    op.create_index(op.f("ix_sync_runs_account_id"), "sync_runs", ["account_id"])
    op.create_index(
        "one_unfinished_run",
        "sync_runs",
        ["account_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('waiting', 'running')"),
    )

    op.create_table(
        "sync_jobs",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), nullable=False),
        sa.Column("run_id", sa.BigInteger, nullable=False),
        sa.Column("stream", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("steps_done", sa.Integer, nullable=False, server_default=sa.text("0")),
        sa.Column("steps_total", sa.Integer),
        sa.Column("records_added", sa.Integer, nullable=False, server_default=sa.text("0")),
        sa.Column("started_at", TIME),
        sa.Column("finished_at", TIME),
        sa.Column("error", sa.Text),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sync_jobs")),
        sa.ForeignKeyConstraint(
            ["run_id"], ["sync_runs.id"], name=op.f("fk_sync_jobs_run_id"), ondelete="CASCADE"
        ),
        _one_of("sync_jobs", "status", *run_statuses),
    )
    op.create_index("one_job_per_stream", "sync_jobs", ["run_id", "stream"], unique=True)

    op.create_table(
        "sync_coverage",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), nullable=False),
        sa.Column("account_id", sa.BigInteger, nullable=False),
        sa.Column("stream", sa.Text, nullable=False),
        sa.Column("scope", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("from_time", TIME, nullable=False),
        sa.Column("to_time", TIME, nullable=False),
        sa.Column("next_id", sa.BigInteger),
        sa.Column("binance_id", sa.Text),
        sa.Column("asset", sa.Text),
        sa.Column("reason", sa.Text),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sync_coverage")),
        _belongs_to_account("sync_coverage"),
        _one_of("sync_coverage", "status", "complete", "unavailable", "waiting", "not understood"),
        sa.CheckConstraint(
            "status = 'complete' OR reason IS NOT NULL", name=op.f("ck_sync_coverage_reason_given")
        ),
    )
    op.create_index(
        "one_row_per_period",
        "sync_coverage",
        ["account_id", "stream", "scope", "status", "from_time"],
        unique=True,
        postgresql_where=sa.text("binance_id IS NULL"),
    )
    op.create_index(
        "one_row_per_record",
        "sync_coverage",
        ["account_id", "stream", "scope", "binance_id"],
        unique=True,
        postgresql_where=sa.text("binance_id IS NOT NULL"),
    )

    op.create_table(
        "raw_records",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), nullable=False),
        sa.Column("account_id", sa.BigInteger, nullable=False),
        sa.Column("stream", sa.Text, nullable=False),
        sa.Column("scope", sa.Text, nullable=False),
        sa.Column("binance_id", sa.Text, nullable=False),
        sa.Column("payload", postgresql.JSONB, nullable=False),
        sa.Column("origin", sa.Text, nullable=False),
        sa.Column("fetched_at", TIME, nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_raw_records")),
        _belongs_to_account("raw_records"),
        _one_of("raw_records", "origin", "binance", "statement", "manual"),
    )
    op.create_index(
        "one_row_per_binance_id",
        "raw_records",
        ["account_id", "stream", "scope", "binance_id"],
        unique=True,
    )
    op.execute(
        "CREATE TRIGGER refuse_change BEFORE UPDATE OR DELETE OR TRUNCATE ON raw_records "
        "FOR EACH STATEMENT EXECUTE FUNCTION refuse_change()"
    )

    op.create_table(
        "transactions",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), nullable=False),
        sa.Column("account_id", sa.BigInteger, nullable=False),
        sa.Column("raw_record_id", sa.BigInteger),
        sa.Column("type", sa.Text, nullable=False),
        sa.Column("symbol", sa.Text),
        sa.Column("occurred_at", TIME, nullable=False),
        sa.Column("origin", sa.Text, nullable=False),
        sa.Column("note", sa.Text),
        sa.Column("duplicate_of", sa.BigInteger),
        sa.Column("created_at", TIME, nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_transactions")),
        _belongs_to_account("transactions"),
        sa.ForeignKeyConstraint(
            ["raw_record_id"], ["raw_records.id"], name=op.f("fk_transactions_raw_record_id")
        ),
        sa.ForeignKeyConstraint(
            ["duplicate_of"], ["transactions.id"], name=op.f("fk_transactions_duplicate_of")
        ),
        sa.UniqueConstraint("raw_record_id", name=op.f("uq_transactions_raw_record_id")),
        sa.UniqueConstraint("duplicate_of", name=op.f("uq_transactions_duplicate_of")),
        _one_of(
            "transactions",
            "type",
            "trade",
            "convert",
            "dust",
            "deposit",
            "withdrawal",
            "fiat deposit",
            "fiat withdrawal",
            "card purchase",
            "card sale",
            "p2p",
            "pay",
            "reward",
            "earn",
            "transfer",
        ),
        _one_of("transactions", "origin", "binance", "statement", "manual"),
    )
    op.create_index(
        op.f("ix_transactions_account_id_occurred_at"),
        "transactions",
        ["account_id", "occurred_at"],
    )

    op.create_table(
        "ledger_entries",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), nullable=False),
        sa.Column("transaction_id", sa.BigInteger, nullable=False),
        sa.Column("asset", sa.Text, nullable=False),
        sa.Column("amount", AMOUNT, nullable=False),
        sa.Column("wallet", sa.Text),
        sa.Column("role", sa.Text, nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ledger_entries")),
        sa.ForeignKeyConstraint(
            ["transaction_id"],
            ["transactions.id"],
            name=op.f("fk_ledger_entries_transaction_id"),
            ondelete="CASCADE",
        ),
        _one_of("ledger_entries", "wallet", "spot", "funding", "earn"),
        _one_of(
            "ledger_entries", "role", "received", "given", "fee", "moved", "paid in", "paid out"
        ),
        sa.CheckConstraint("amount <> 0", name=op.f("ck_ledger_entries_not_zero")),
    )
    op.create_index(op.f("ix_ledger_entries_transaction_id"), "ledger_entries", ["transaction_id"])

    op.create_table(
        "balance_differences",
        sa.Column("account_id", sa.BigInteger, nullable=False),
        sa.Column("asset", sa.Text, nullable=False),
        sa.Column("ledger_amount", AMOUNT, nullable=False),
        sa.Column("binance_amount", AMOUNT, nullable=False),
        sa.Column("difference", AMOUNT, nullable=False),
        sa.Column("below_zero_on", sa.Date),
        sa.Column("explanation", sa.Text),
        sa.Column("checked_at", TIME, nullable=False),
        sa.PrimaryKeyConstraint("account_id", "asset", name=op.f("pk_balance_differences")),
        _belongs_to_account("balance_differences"),
        sa.CheckConstraint(
            "difference = binance_amount - ledger_amount",
            name=op.f("ck_balance_differences_subtracted"),
        ),
        sa.CheckConstraint(
            "explanation IS NOT NULL OR (difference = 0 AND below_zero_on IS NULL)",
            name=op.f("ck_balance_differences_explained"),
        ),
    )

    op.create_table(
        "programs",
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("started_at", TIME, nullable=False),
        sa.Column("seen_at", TIME, nullable=False),
        sa.PrimaryKeyConstraint("name", name=op.f("pk_programs")),
    )


def _one_of(table: str, column: str, *allowed: str) -> sa.CheckConstraint:
    values = ", ".join(f"'{value}'" for value in allowed)
    return sa.CheckConstraint(f"{column} IN ({values})", name=op.f(f"ck_{table}_{column}"))


def _belongs_to_account(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["account_id"], ["exchange_accounts.id"], name=op.f(f"fk_{table}_account_id")
    )


def downgrade() -> None:
    raise NotImplementedError("Migrations only go forward. To go back, restore a backup.")
