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
from app.models import ROLE_ADMIN, ROLE_HOUSEKEEPER, ROLE_MANAGER, User  # noqa: E402


@pytest.fixture(autouse=True)
def fast_password_hashing(monkeypatch):
    """bcrypt is slow on purpose (~0.3 s a password); its fastest setting is enough for tests."""
    import bcrypt
    real_gensalt = bcrypt.gensalt
    monkeypatch.setattr(bcrypt, "gensalt", lambda rounds=4, prefix=b"2b": real_gensalt(rounds, prefix))


@pytest.fixture(autouse=True)
def fresh_db():
    """A new, empty database (and no photos) for every test."""
    database.engine.dispose()
    database.DB_PATH.unlink(missing_ok=True)
    shutil.rmtree(database.PHOTOS_DIR, ignore_errors=True)
    init_db()
    yield
    database.engine.dispose()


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
