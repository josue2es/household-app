"""Profiles: people without a login (a small child, an older adult), kept by their caregivers.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-27
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0013"
down_revision: Union[str, Sequence[str], None] = "0012"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _all_or_nothing() -> None:
    """As in 0009: open the transaction now, or SQLite would keep half of a migration that fails."""
    bind = op.get_bind()
    if not bind.connection.dbapi_connection.in_transaction:
        bind.exec_driver_sql("BEGIN IMMEDIATE")


def upgrade() -> None:
    _all_or_nothing()
    # Everyone who's already there has their own account
    op.add_column("users", sa.Column("has_login", sa.Boolean(), nullable=False, server_default=sa.true()))


def downgrade() -> None:
    _all_or_nothing()
    # The profiles stay as accounts nobody can enter: their password was random and never shown
    op.drop_column("users", "has_login")
