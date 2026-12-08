"""
Database migrations (Alembic).

Every change to the database's tables is a small script in versions/,
numbered in order. When the app starts, init_db() calls upgrade_database(),
which applies the scripts the database doesn't have yet: updating the app
updates the database too, and your data is kept.

After changing a model in app/models.py, add a migration for it:

    uv run alembic -c app/migrations/alembic.ini revision --autogenerate -m "what changed"

then read the new file in versions/: autogenerate is a first draft (it
can't tell a renamed column from a new one, for example). The test
tests/test_migrations.py fails if models.py and the migrations disagree.
"""
from pathlib import Path

from alembic import command
from alembic.config import Config

MIGRATIONS_DIR = Path(__file__).parent


def alembic_config() -> Config:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    return config


def upgrade_database() -> None:
    """Bring the app's database up to the latest migration."""
    from app.database import engine

    config = alembic_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
