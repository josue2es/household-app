"""Assign tasks to a person (tasks.assigned_to_user_id).

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-08
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0002"
down_revision: Union[str, Sequence[str], None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

FOREIGN_KEY = "fk_tasks_assigned_to_user_id_users"


def upgrade() -> None:
    # Existing tasks stay unassigned (anyone's), as before.
    with op.batch_alter_table("tasks") as batch_op:
        batch_op.add_column(sa.Column("assigned_to_user_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key(FOREIGN_KEY, "users", ["assigned_to_user_id"], ["id"])


def downgrade() -> None:
    with op.batch_alter_table("tasks") as batch_op:
        batch_op.drop_constraint(FOREIGN_KEY, type_="foreignkey")
        batch_op.drop_column("assigned_to_user_id")
