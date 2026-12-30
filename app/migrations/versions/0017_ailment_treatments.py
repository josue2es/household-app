"""Which treatments were prescribed or taken for each ailment.

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-30
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0017"
down_revision: Union[str, Sequence[str], None] = "0016"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _all_or_nothing() -> None:
    """As in 0009: open the transaction now, or SQLite would keep half of a migration that fails."""
    bind = op.get_bind()
    if not bind.connection.dbapi_connection.in_transaction:
        bind.exec_driver_sql("BEGIN IMMEDIATE")


def upgrade() -> None:
    _all_or_nothing()
    # It starts empty: only each person knows which medicine was for what
    op.create_table(
        "ailment_treatments",
        sa.Column("ailment_id", sa.Integer(), sa.ForeignKey("ailments.id"), primary_key=True),
        sa.Column("treatment_id", sa.Integer(), sa.ForeignKey("treatments.id"), primary_key=True),
        sa.Column("household_id", sa.Integer(), sa.ForeignKey("households.id"), nullable=False),
    )
    op.create_index("ix_ailment_treatments_treatment_id", "ailment_treatments", ["treatment_id"])


def downgrade() -> None:
    _all_or_nothing()
    op.drop_table("ailment_treatments")
