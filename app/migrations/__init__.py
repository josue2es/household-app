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
import re
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

MIGRATIONS_DIR = Path(__file__).parent
_REV_RE = re.compile(r'^revision\b[^=]*=\s*["\']([^"\']+)["\']', re.MULTILINE)
_DOWN_RE = re.compile(r'^down_revision\b[^=]*=\s*["\']([^"\']+)["\']', re.MULTILINE)


def alembic_config():
    from alembic.config import Config

    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    return config


def _single_head_revision() -> str | None:
    """
    The single head revision in versions/, read directly from the migration
    headers so normal startups don't need to import Alembic or Mako.
    Returns None if there are zero or multiple heads (falls back to Alembic).
    """
    revisions: set[str] = set()
    parents: set[str] = set()
    for path in (MIGRATIONS_DIR / "versions").glob("*.py"):
        if path.name == "__init__.py":
            continue
        content = path.read_text(encoding="utf-8")
        rev = _REV_RE.search(content)
        if not rev:
            return None
        revisions.add(rev.group(1))
        down = _DOWN_RE.search(content)
        if down:
            parents.add(down.group(1))
    heads = revisions - parents
    return next(iter(heads)) if len(heads) == 1 else None


def upgrade_database() -> None:
    """Bring the app's database up to the latest migration."""
    from app.database import engine

    head = _single_head_revision()
    if head is not None:
        try:
            with engine.connect() as conn:
                rows = conn.execute(text("SELECT version_num FROM alembic_version")).fetchall()
            if rows == [(head,)]:
                return
        except SQLAlchemyError:
            pass  # new or pre-migration DB: fall through to Alembic

    from alembic import command

    config = alembic_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
