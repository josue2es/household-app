"""Skipped doses, how many units of each treatment are left, and since when its dose times count.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-27
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0012"
down_revision: Union[str, Sequence[str], None] = "0011"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _all_or_nothing() -> None:
    """As in 0009: open the transaction now, or SQLite would keep half of a migration that fails."""
    bind = op.get_bind()
    if not bind.connection.dbapi_connection.in_transaction:
        bind.exec_driver_sql("BEGIN IMMEDIATE")


def upgrade() -> None:
    _all_or_nothing()
    op.add_column("dose_logs", sa.Column("skipped", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("dose_logs", sa.Column("units_used", sa.Float(), nullable=True))

    op.add_column("treatments", sa.Column("stock", sa.Float(), nullable=True))
    op.add_column("treatments", sa.Column("units_per_dose", sa.Float(), nullable=False, server_default="1"))
    op.add_column("treatments",
                  sa.Column("low_stock_alerted", sa.Boolean(), nullable=False, server_default=sa.false()))
    # SQLite only adds a NOT NULL column with a constant default; the UPDATE
    # sets the real value. Nobody noted when the dose times were set: the last
    # change is the only day they're sure to be right from.
    op.add_column("treatments", sa.Column("dose_times_since", sa.DateTime(), nullable=False,
                                          server_default="1970-01-01 00:00:00.000000"))
    op.execute("UPDATE treatments SET dose_times_since = "
               "COALESCE(updated_at, created_at, strftime('%Y-%m-%d %H:%M:%f000', 'now'))")


def downgrade() -> None:
    _all_or_nothing()
    # Before, every log was a dose taken: a skipped one must not turn into one
    op.execute("DELETE FROM dose_logs WHERE skipped")
    for column in ("dose_times_since", "low_stock_alerted", "units_per_dose", "stock"):
        op.drop_column("treatments", column)
    op.drop_column("dose_logs", "units_used")
    op.drop_column("dose_logs", "skipped")
