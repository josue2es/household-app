"""Work shifts: when the housekeeper arrives and leaves.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-27
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0015"
down_revision: Union[str, Sequence[str], None] = "0014"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _all_or_nothing() -> None:
    """As in 0009: open the transaction now, or SQLite would keep half of a migration that fails."""
    bind = op.get_bind()
    if not bind.connection.dbapi_connection.in_transaction:
        bind.exec_driver_sql("BEGIN IMMEDIATE")


def upgrade() -> None:
    _all_or_nothing()
    op.create_table(
        "work_shifts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("household_id", sa.Integer(), sa.ForeignKey("households.id"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("ended_at", sa.DateTime(), nullable=True),
        sa.Column("corrected_by_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("corrected_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_work_shifts_user_id_started_at", "work_shifts", ["user_id", "started_at"])


def downgrade() -> None:
    _all_or_nothing()
    op.drop_table("work_shifts")
