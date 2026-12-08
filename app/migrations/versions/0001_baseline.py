"""Baseline: the tables as they were when migrations were introduced.

Databases created before migrations existed already have some or all of
these tables (made by the old create_all + _add_missing_columns code), so
this first migration only creates what's missing. Later migrations are
ordinary ones.

Revision ID: 0001
Revises:
Create Date: 2026-12-08
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0001"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())

    def create(name, *columns, indexes=()):
        """Create a table (with its indexes: (column, unique) pairs) unless it exists."""
        if name in existing:
            return
        op.create_table(name, *columns)
        for column, unique in indexes:
            op.create_index(f"ix_{name}_{column}", name, [column], unique=unique)

    create(
        "users",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(length=50), nullable=False),
        sa.Column("password_hash", sa.String(length=200), nullable=False),
        sa.Column("avatar_color", sa.String(length=20), nullable=True),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        indexes=[("name", True)],
    )
    if "users" in existing:
        _add_user_columns_from_before_roles()

    create(
        "tasks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("frequency_type", sa.String(length=20), nullable=False),
        sa.Column("frequency_config", sa.JSON(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
    )
    create(
        "task_logs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("task_id", sa.Integer(), sa.ForeignKey("tasks.id"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        indexes=[("task_id", False), ("completed_at", False)],
    )
    create(
        "task_checks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("slot", sa.Integer(), nullable=False),
        sa.Column("task_id", sa.Integer(), sa.ForeignKey("tasks.id"), nullable=False),
        sa.Column("photo_path", sa.String(length=200), nullable=True),
        sa.Column("photo_by_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("photo_at", sa.DateTime(), nullable=True),
        sa.Column("rating", sa.Integer(), nullable=True),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("reviewed_by_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(), nullable=True),
        sa.Column("seen_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("day", "kind", "slot"),
        sa.UniqueConstraint("day", "task_id"),
        indexes=[("day", False)],
    )
    create(
        "check_draws",
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("drawn_at", sa.DateTime(), nullable=True),
    )
    create(
        "grocery_items",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("category", sa.String(length=50), nullable=True),
        sa.Column("purchase_count", sa.Integer(), nullable=True),
        sa.Column("last_purchased_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        indexes=[("name", True)],
    )
    create(
        "active_shopping_list",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("item_id", sa.Integer(), sa.ForeignKey("grocery_items.id"), nullable=False),
        sa.Column("added_by_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("added_at", sa.DateTime(), nullable=True),
        sa.Column("is_purchased", sa.Boolean(), nullable=True),
        sa.Column("purchased_at", sa.DateTime(), nullable=True),
        indexes=[("is_purchased", False)],
    )


def _add_user_columns_from_before_roles() -> None:
    columns = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("users")}
    if "role" not in columns:
        # Users from before roles existed ran the whole household: they
        # become admins, so nobody loses access.
        op.add_column("users", sa.Column("role", sa.String(length=20), nullable=False,
                                         server_default="admin"))
        print("✓ Added users.role (existing users are now admins)")
    if "is_active" not in columns:
        op.add_column("users", sa.Column("is_active", sa.Boolean(), nullable=False,
                                         server_default=sa.true()))
        print("✓ Added users.is_active")


def downgrade() -> None:
    raise NotImplementedError("Going below the baseline would delete every table and all the data.")
