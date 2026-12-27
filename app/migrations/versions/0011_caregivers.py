"""Caregivers: who looks after whom, who marked each dose, and the alerts sent to caregivers.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-27
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0011"
down_revision: Union[str, Sequence[str], None] = "0010"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# As in 0009: names SQLite's unnamed unique constraints, so rebuilding a table keeps them.
NAMING = {"uq": "uq_%(table_name)s_%(column_0_N_name)s"}


def _all_or_nothing() -> None:
    """As in 0009: open the transaction now, or SQLite would keep half of a migration that fails."""
    bind = op.get_bind()
    if not bind.connection.dbapi_connection.in_transaction:
        bind.exec_driver_sql("BEGIN IMMEDIATE")


def upgrade() -> None:
    _all_or_nothing()
    # Nobody has a caregiver until they name one: no access changes with this migration.
    op.create_table(
        "caregivers",
        sa.Column("person_id", sa.Integer(), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("caregiver_id", sa.Integer(), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("household_id", sa.Integer(), sa.ForeignKey("households.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=True),
    )
    op.create_table(
        "missed_dose_alerts",
        sa.Column("treatment_id", sa.Integer(), sa.ForeignKey("treatments.id"), primary_key=True),
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("slot", sa.String(length=5), primary_key=True),
        sa.Column("household_id", sa.Integer(), sa.ForeignKey("households.id"), nullable=False),
        sa.Column("sent_at", sa.DateTime(), nullable=True),
    )
    with op.batch_alter_table("dose_logs", naming_convention=NAMING) as batch_op:
        batch_op.add_column(sa.Column("marked_by_user_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key("fk_dose_logs_marked_by_user_id_users", "users",
                                    ["marked_by_user_id"], ["id"])


def downgrade() -> None:
    _all_or_nothing()
    with op.batch_alter_table("dose_logs", naming_convention=NAMING) as batch_op:
        batch_op.drop_constraint("fk_dose_logs_marked_by_user_id_users", type_="foreignkey")
        batch_op.drop_column("marked_by_user_id")
    op.drop_table("missed_dose_alerts")
    op.drop_table("caregivers")
