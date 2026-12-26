"""Supplements: each treatment says whether it's medical or a supplement.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-26
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0010"
down_revision: Union[str, Sequence[str], None] = "0009"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _all_or_nothing() -> None:
    """As in 0009: open the transaction now, or SQLite would keep half of a migration that fails."""
    bind = op.get_bind()
    if not bind.connection.dbapi_connection.in_transaction:
        bind.exec_driver_sql("BEGIN IMMEDIATE")


def upgrade() -> None:
    _all_or_nothing()
    # What's already there stays a medical treatment: only its owner knows
    # which ones are supplements, and can change them in the app.
    op.add_column("treatments",
                  sa.Column("kind", sa.String(length=12), nullable=False, server_default="medical"))


def downgrade() -> None:
    _all_or_nothing()
    op.drop_column("treatments", "kind")
