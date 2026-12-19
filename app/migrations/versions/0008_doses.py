"""Doses: each treatment's dose times and reminders, the doses taken, and the reminders sent.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-19
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0008"
down_revision: Union[str, Sequence[str], None] = "0007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Existing treatments have no dose times yet (nothing is reminded until
    # someone sets them); reminders are on for when they do.
    with op.batch_alter_table("treatments") as batch_op:
        batch_op.add_column(sa.Column("dose_times", sa.JSON(), nullable=False, server_default="[]"))
        batch_op.add_column(sa.Column("reminders", sa.Boolean(), nullable=False, server_default=sa.true()))

    op.create_table(
        "dose_logs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("treatment_id", sa.Integer(), sa.ForeignKey("treatments.id"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("slot", sa.String(length=5), nullable=True),
        sa.Column("taken_at", sa.DateTime(), nullable=False),
        sa.Column("source", sa.String(length=10), nullable=False),
        sa.UniqueConstraint("treatment_id", "day", "slot"),
    )
    op.create_index("ix_dose_logs_treatment_id", "dose_logs", ["treatment_id"])
    op.create_index("ix_dose_logs_day", "dose_logs", ["day"])

    op.create_table(
        "dose_reminders",
        sa.Column("treatment_id", sa.Integer(), sa.ForeignKey("treatments.id"), primary_key=True),
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("slot", sa.String(length=5), primary_key=True),
        sa.Column("sent_at", sa.DateTime(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("dose_reminders")
    op.drop_index("ix_dose_logs_day", table_name="dose_logs")
    op.drop_index("ix_dose_logs_treatment_id", table_name="dose_logs")
    op.drop_table("dose_logs")
    with op.batch_alter_table("treatments") as batch_op:
        batch_op.drop_column("reminders")
        batch_op.drop_column("dose_times")
