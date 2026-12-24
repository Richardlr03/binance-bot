"""Prices, and the figures that are worked out with them

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

TIME = sa.DateTime(timezone=True)
AMOUNT = sa.Numeric(38, 18)


def upgrade() -> None:
    op.add_column("transactions", sa.Column("order_id", sa.BigInteger))
    op.execute(
        "UPDATE transactions SET order_id = (raw_records.payload ->> 'orderId')::bigint "
        "FROM raw_records "
        "WHERE raw_records.id = transactions.raw_record_id AND transactions.type = 'trade'"
    )
    op.add_column("ledger_entries", sa.Column("usdt_value", AMOUNT))
    op.add_column("ledger_entries", sa.Column("price_source", sa.Text))
    op.create_check_constraint(
        op.f("ck_ledger_entries_price_source"),
        "ledger_entries",
        "price_source IN ('usdt', 'trade', 'price')",
    )

    op.create_table(
        "prices",
        sa.Column("account_kind", sa.Text, nullable=False),
        sa.Column("asset", sa.Text, nullable=False),
        sa.Column("at", TIME, nullable=False),
        sa.Column("usdt", AMOUNT),
        sa.Column("pairs", sa.Text),
        sa.PrimaryKeyConstraint("account_kind", "asset", "at", name=op.f("pk_prices")),
        _one_of("prices", "account_kind", "demo", "real"),
        sa.CheckConstraint("usdt > 0", name=op.f("ck_prices_positive")),
        sa.CheckConstraint("(usdt IS NULL) = (pairs IS NULL)", name=op.f("ck_prices_source_given")),
    )
    op.create_table(
        "current_prices",
        sa.Column("account_kind", sa.Text, nullable=False),
        sa.Column("asset", sa.Text, nullable=False),
        sa.Column("usdt", AMOUNT),
        sa.Column("at", TIME, nullable=False),
        sa.PrimaryKeyConstraint("account_kind", "asset", name=op.f("pk_current_prices")),
        _one_of("current_prices", "account_kind", "demo", "real"),
    )

    op.create_table(
        "figures",
        sa.Column("account_id", sa.BigInteger, nullable=False),
        sa.Column("wanted", sa.BigInteger, nullable=False),
        sa.Column("done", sa.BigInteger, nullable=False, server_default=sa.text("0")),
        sa.Column("as_of", TIME),
        sa.Column("worked_out_at", TIME),
        sa.Column("prices_done", sa.Integer, nullable=False, server_default=sa.text("0")),
        sa.Column("prices_total", sa.Integer),
        sa.Column("error", sa.Text),
        sa.PrimaryKeyConstraint("account_id", name=op.f("pk_figures")),
        _belongs_to_account("figures"),
    )
    # A history that is there already has no figures yet.
    op.execute(
        "INSERT INTO figures (account_id, wanted) "
        "SELECT id, 1 FROM exchange_accounts WHERE updated_at IS NOT NULL"
    )

    op.create_table(
        "lots",
        sa.Column("account_id", sa.BigInteger, nullable=False),
        sa.Column("number", sa.Integer, nullable=False),
        sa.Column("asset", sa.Text, nullable=False),
        sa.Column("transaction_id", sa.BigInteger),
        sa.Column("acquired_at", TIME, nullable=False),
        sa.Column("quantity", AMOUNT, nullable=False),
        sa.Column("cost_usdt", AMOUNT, nullable=False),
        sa.Column("remaining", AMOUNT, nullable=False),
        sa.PrimaryKeyConstraint("account_id", "number", name=op.f("pk_lots")),
        _belongs_to_account("lots"),
    )
    op.create_table(
        "lot_disposals",
        sa.Column("account_id", sa.BigInteger, nullable=False),
        sa.Column("number", sa.Integer, nullable=False),
        sa.Column("lot_number", sa.Integer),
        sa.Column("transaction_id", sa.BigInteger),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("asset", sa.Text, nullable=False),
        sa.Column("symbol", sa.Text),
        sa.Column("order_id", sa.BigInteger),
        sa.Column("occurred_at", TIME, nullable=False),
        sa.Column("quantity", AMOUNT, nullable=False),
        sa.Column("proceeds_usdt", AMOUNT, nullable=False),
        sa.Column("fee_usdt", AMOUNT, nullable=False),
        sa.Column("cost_usdt", AMOUNT, nullable=False),
        sa.Column("realised_pnl", AMOUNT, nullable=False),
        sa.Column("held_seconds", sa.BigInteger),
        sa.PrimaryKeyConstraint("account_id", "number", name=op.f("pk_lot_disposals")),
        _belongs_to_account("lot_disposals"),
        _one_of("lot_disposals", "kind", "sale", "fee", "reward", "withdrawal", "withdrawal fee"),
    )
    op.create_index(
        op.f("ix_lot_disposals_account_id_occurred_at"),
        "lot_disposals",
        ["account_id", "occurred_at"],
    )

    op.create_table(
        "portfolio_snapshots",
        sa.Column("account_id", sa.BigInteger, nullable=False),
        sa.Column("day", sa.Date, nullable=False),
        sa.Column("value", AMOUNT, nullable=False),
        sa.Column("put_in", AMOUNT, nullable=False),
        sa.Column("taken_out", AMOUNT, nullable=False),
        sa.Column("realised", AMOUNT, nullable=False),
        sa.Column("unrealised", AMOUNT, nullable=False),
        sa.Column("rewards", AMOUNT, nullable=False),
        sa.Column("withdrawn_gains", AMOUNT, nullable=False),
        sa.Column("withdrawal_fees", AMOUNT, nullable=False),
        sa.Column("trading_fees", AMOUNT, nullable=False),
        sa.Column("trades", sa.Integer, nullable=False),
        sa.Column("growth_index", AMOUNT, nullable=False),
        sa.Column("complete", sa.Boolean, nullable=False),
        sa.PrimaryKeyConstraint("account_id", "day", name=op.f("pk_portfolio_snapshots")),
        _belongs_to_account("portfolio_snapshots"),
    )
    op.create_table(
        "snapshot_assets",
        sa.Column("account_id", sa.BigInteger, nullable=False),
        sa.Column("day", sa.Date, nullable=False),
        sa.Column("asset", sa.Text, nullable=False),
        sa.Column("quantity", AMOUNT, nullable=False),
        sa.Column("price", AMOUNT),
        sa.Column("value", AMOUNT, nullable=False),
        sa.Column("cost", AMOUNT, nullable=False),
        sa.PrimaryKeyConstraint("account_id", "day", "asset", name=op.f("pk_snapshot_assets")),
        _belongs_to_account("snapshot_assets"),
    )
    op.create_table(
        "figure_gaps",
        sa.Column("account_id", sa.BigInteger, nullable=False),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("asset", sa.Text, nullable=False),
        sa.Column("from_day", sa.Date, nullable=False),
        sa.Column("to_day", sa.Date),
        sa.Column("quantity", AMOUNT),
        sa.PrimaryKeyConstraint(
            "account_id", "kind", "asset", "from_day", name=op.f("pk_figure_gaps")
        ),
        _belongs_to_account("figure_gaps"),
        _one_of("figure_gaps", "kind", "missing coins", "no value", "no price"),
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
