"""Households: the households table, and household_id on every other table.

Everything the database already has goes to household 1. What was unique in
the whole database and should only be so within a home (people's names,
product names, the daily checks, days off...) becomes unique per household.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-25
"""
import secrets
from datetime import datetime
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0009"
down_revision: Union[str, Sequence[str], None] = "0008"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Tables that keep their primary key.
TABLES = (
    "users", "tasks", "task_logs", "task_checks", "push_subscriptions",
    "grocery_items", "active_shopping_list", "agent_keys", "treatments",
    "dose_logs", "dose_reminders", "ailments",
)
# Tables with one row per day (or key): now one per household and day (or key).
KEYED_TABLES = ("check_draws", "days_off", "app_state")


def _keyed_columns(table: str) -> list[sa.Column]:
    """The columns of a KEYED_TABLES table, without household_id."""
    return {
        "check_draws": [
            sa.Column("day", sa.Date(), primary_key=True),
            sa.Column("drawn_at", sa.DateTime(), nullable=True),
        ],
        "days_off": [
            sa.Column("day", sa.Date(), primary_key=True),
            sa.Column("created_by_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=True),
        ],
        "app_state": [
            sa.Column("key", sa.String(length=50), primary_key=True),
            sa.Column("value", sa.String(length=200), nullable=True),
        ],
    }[table]


# SQLite's unique constraints have no name here; this gives them one, so
# they can be dropped.
NAMING = {"uq": "uq_%(table_name)s_%(column_0_N_name)s"}


def _all_or_nothing() -> None:
    """
    Python's sqlite3 only opens a transaction at the first INSERT or UPDATE,
    not at a CREATE TABLE. Open it now: if anything fails half-way, the
    database stays exactly as it was.
    """
    bind = op.get_bind()
    if not bind.connection.dbapi_connection.in_transaction:
        bind.exec_driver_sql("BEGIN IMMEDIATE")


def upgrade() -> None:
    _all_or_nothing()

    households = op.create_table(
        "households",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("timezone", sa.String(length=50), nullable=False),
        sa.Column("invite_code", sa.String(length=32), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
    )
    op.bulk_insert(households, [{
        "id": 1,
        "name": "Mi casa",
        # UTC-6 all year, like LOCAL_TZ in task_service.py (in these names the sign is inverted).
        "timezone": "Etc/GMT+6",
        "invite_code": secrets.token_urlsafe(12),
        "created_at": datetime.utcnow(),
    }])

    for table in TABLES:
        # Empty at first, then filled, and only then required (below). There's no
        # default in the database, so a row can't end up in household 1 by accident.
        op.add_column(table, sa.Column("household_id", sa.Integer(), nullable=True))
        op.execute(f"UPDATE {table} SET household_id = 1")

    op.drop_index("ix_users_name", table_name="users")
    op.drop_index("ix_grocery_items_name", table_name="grocery_items")

    for table in TABLES:
        with op.batch_alter_table(table, naming_convention=NAMING) as batch_op:
            _require_household(batch_op, table)
            if table == "task_checks":
                batch_op.drop_constraint("uq_task_checks_day_kind_slot", type_="unique")
                batch_op.create_unique_constraint("uq_task_checks_household_id_day_kind_slot",
                                                  ["household_id", "day", "kind", "slot"])
    for table in KEYED_TABLES:
        household_id = sa.Column("household_id", sa.Integer(), sa.ForeignKey("households.id"),
                                 primary_key=True)
        _rebuild(table, [household_id, *_keyed_columns(table)], household_id="1")

    op.create_index("ix_users_household_id_name", "users", ["household_id", "name"], unique=True)
    op.create_index("ix_grocery_items_household_id_name", "grocery_items", ["household_id", "name"],
                    unique=True)


def _require_household(batch_op, table: str) -> None:
    batch_op.alter_column("household_id", existing_type=sa.Integer(), nullable=False)
    batch_op.create_foreign_key(f"fk_{table}_household_id_households", "households",
                                ["household_id"], ["id"])


def _rebuild(table: str, columns: list[sa.Column], **values: str) -> None:
    """
    SQLite can't change a primary key: make the table again and copy its rows.
    `values` are the new columns' values, in SQL.
    """
    names = [column.name for column in columns]
    op.create_table(f"{table}_new", *columns)
    op.execute(f"INSERT INTO {table}_new ({', '.join(names)}) "
               f"SELECT {', '.join(values.get(name, name) for name in names)} FROM {table}")
    op.drop_table(table)
    op.rename_table(f"{table}_new", table)


def downgrade() -> None:
    _all_or_nothing()
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM households")) > 1:
        raise RuntimeError("There is more than one household: going back would mix their data.")

    op.drop_index("ix_grocery_items_household_id_name", table_name="grocery_items")
    op.drop_index("ix_users_household_id_name", table_name="users")

    for table in KEYED_TABLES:
        _rebuild(table, _keyed_columns(table))
    for table in TABLES:
        with op.batch_alter_table(table, naming_convention=NAMING) as batch_op:
            if table == "task_checks":
                batch_op.drop_constraint("uq_task_checks_household_id_day_kind_slot", type_="unique")
                batch_op.create_unique_constraint("uq_task_checks_day_kind_slot", ["day", "kind", "slot"])
            _drop_household(batch_op, table)

    op.create_index("ix_users_name", "users", ["name"], unique=True)
    op.create_index("ix_grocery_items_name", "grocery_items", ["name"], unique=True)
    op.drop_table("households")


def _drop_household(batch_op, table: str) -> None:
    batch_op.drop_constraint(f"fk_{table}_household_id_households", type_="foreignkey")
    batch_op.drop_column("household_id")
