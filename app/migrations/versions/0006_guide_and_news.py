"""The guide and the news: what each person has seen (users.news_seen).

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-13
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0006"
down_revision: Union[str, Sequence[str], None] = "0005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Existing users start at NULL too: everyone sees the guide once.
    with op.batch_alter_table("users") as batch_op:
        batch_op.add_column(sa.Column("news_seen", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_column("news_seen")
