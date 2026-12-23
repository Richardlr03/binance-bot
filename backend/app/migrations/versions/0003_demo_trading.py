"""Binance Demo Trading next to your real account

Revision ID: 0003
Revises: 0002
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

KINDS = ("demo", "real")
TRANSACTION_TYPES = (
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
    "starting funds",
)


def upgrade() -> None:
    op.add_column("exchange_accounts", sa.Column("history_from", sa.DateTime(timezone=True)))
    _allow_only("exchange_accounts", "kind", *KINDS, replaces=True)
    op.create_check_constraint(
        op.f("ck_exchange_accounts_real_history_is_whole"),
        "exchange_accounts",
        "kind = 'demo' OR history_from IS NULL",
    )
    op.drop_index("one_connected_account", "exchange_accounts")
    op.create_index(
        "one_connected_account",
        "exchange_accounts",
        ["kind"],
        unique=True,
        postgresql_where=sa.text("disconnected_at IS NULL"),
    )

    # Until now, every key was for a real account.
    op.add_column(
        "binance_credentials",
        sa.Column("account_kind", sa.Text, nullable=False, server_default="real"),
    )
    op.alter_column("binance_credentials", "account_kind", server_default=None)
    _allow_only("binance_credentials", "account_kind", *KINDS)
    op.drop_index("one_credential", "binance_credentials")
    op.create_index("one_credential", "binance_credentials", ["account_kind"], unique=True)

    _allow_only("transactions", "type", *TRANSACTION_TYPES, replaces=True)

    op.add_column("balance_differences", sa.Column("since", sa.DateTime(timezone=True)))
    op.execute("UPDATE balance_differences SET since = checked_at")
    op.alter_column("balance_differences", "since", nullable=False)


def _allow_only(table: str, column: str, *allowed: str, replaces: bool = False) -> None:
    name = op.f(f"ck_{table}_{column}")
    if replaces:
        op.drop_constraint(name, table)
    values = ", ".join(f"'{value}'" for value in allowed)
    op.create_check_constraint(name, table, f"{column} IN ({values})")


def downgrade() -> None:
    raise NotImplementedError("Migrations only go forward. To go back, restore a backup.")
