"""
Shared test setup.

Every test gets an empty database in a temporary folder: DATA_DIR is set
here, before any app module is imported, because app/database.py reads it
once at import time.

Run the tests with:
    uv run pytest
"""
import os
import shutil
import tempfile

import pytest

os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="household-tests-")

from app import database  # noqa: E402  (must come after DATA_DIR is set)
from app.database import get_db, init_db  # noqa: E402
from app.household_scope import household_scope  # noqa: E402
from app.models import DEFAULT_HOUSEHOLD_ID, ROLE_ADMIN, ROLE_HOUSEKEEPER, ROLE_MANAGER, User  # noqa: E402


@pytest.fixture(autouse=True)
def fast_password_hashing(monkeypatch):
    """bcrypt is slow on purpose (~0.3 s a password); its fastest setting is enough for tests."""
    import bcrypt
    real_gensalt = bcrypt.gensalt
    monkeypatch.setattr(bcrypt, "gensalt", lambda rounds=4, prefix=b"2b": real_gensalt(rounds, prefix))


@pytest.fixture(scope="session")
def empty_database_file(tmp_path_factory):
    """An empty, fully migrated database, made once and copied for each test (fast)."""
    database.engine.dispose()
    database.DB_PATH.unlink(missing_ok=True)
    init_db()
    database.engine.dispose()
    template = tmp_path_factory.mktemp("template") / "household.db"
    shutil.copy(database.DB_PATH, template)
    return template


@pytest.fixture(autouse=True)
def fresh_db(empty_database_file):
    """A new, empty database (and no photos) for every test."""
    database.engine.dispose()
    shutil.copy(empty_database_file, database.DB_PATH)
    shutil.rmtree(database.PHOTOS_DIR, ignore_errors=True)
    yield
    database.engine.dispose()


@pytest.fixture(autouse=True)
def first_household(fresh_db):
    """Tests use household 1 unless they say otherwise (tests/test_households.py)."""
    with household_scope(DEFAULT_HOUSEHOLD_ID):
        yield


@pytest.fixture
def users() -> dict[str, int]:
    """One user per role: {"admin": id, "manager": id, "housekeeper": id}."""
    ids = {}
    with get_db() as db:
        for name, role in [("Ana", ROLE_ADMIN), ("Marta", ROLE_MANAGER), ("Rosa", ROLE_HOUSEKEEPER)]:
            user = User(name=name, role=role, avatar_color="blue", is_active=True)
            user.set_password("secret123")
            db.add(user)
            db.flush()
            ids[role] = user.id
    return ids
