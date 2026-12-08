"""
Database migrations: a new database, databases from older versions of the
app, and models.py agreeing with the migrations.
"""
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text

from app import database
from app.database import Base, engine, get_db, init_db
from app.migrations import alembic_config
from app.models import User

HEAD = ScriptDirectory.from_config(alembic_config()).get_current_head()


def current_revision():
    with engine.connect() as conn:
        return MigrationContext.configure(conn).get_current_revision()


def differences_from_models():
    """What `alembic revision --autogenerate` would put in a new migration (should be nothing)."""
    with engine.connect() as conn:
        return compare_metadata(MigrationContext.configure(conn), Base.metadata)


def start_from_scratch():
    engine.dispose()
    database.DB_PATH.unlink(missing_ok=True)


def test_new_database_is_at_the_latest_migration():
    start_from_scratch()
    init_db()
    assert current_revision() == HEAD


def test_models_and_migrations_agree():
    # Fails when a model changed without a migration: add one (see app/migrations/__init__.py).
    assert differences_from_models() == []


def test_running_it_again_changes_nothing():
    init_db()
    init_db()
    assert current_revision() == HEAD


def test_database_from_before_migrations_keeps_its_data():
    """Made by the previous version: create_all() of the same tables, no alembic_version."""
    start_from_scratch()
    with engine.begin() as conn:
        tables = [t for t in Base.metadata.sorted_tables if t.name in BASELINE_TABLES]
        Base.metadata.create_all(conn, tables=tables)
        conn.execute(text("INSERT INTO users (name, password_hash, role, is_active) "
                          "VALUES ('Rosa', 'x', 'housekeeper', 1)"))
    init_db()
    assert current_revision() == HEAD
    with get_db() as db:
        assert db.query(User).one().role == "housekeeper"
    assert differences_from_models() == []


def test_database_from_before_roles_and_photo_checks():
    """The oldest shape: users without role/is_active, no task_checks or check_draws."""
    start_from_scratch()
    with engine.begin() as conn:
        # As create_all() made it back then
        conn.execute(text("CREATE TABLE users (id INTEGER NOT NULL, name VARCHAR(50) NOT NULL, "
                          "password_hash VARCHAR(200) NOT NULL, avatar_color VARCHAR(20), "
                          "created_at DATETIME, PRIMARY KEY (id))"))
        conn.execute(text("CREATE UNIQUE INDEX ix_users_name ON users (name)"))
        conn.execute(text("INSERT INTO users (name, password_hash) VALUES ('Alice', 'x')"))
        old_tables = [t for t in Base.metadata.sorted_tables
                      if t.name in BASELINE_TABLES - {"users", "task_checks", "check_draws"}]
        Base.metadata.create_all(conn, tables=old_tables)
    init_db()
    assert current_revision() == HEAD
    with get_db() as db:
        alice = db.query(User).one()
        assert (alice.role, alice.is_active) == ("admin", True)  # nobody loses access
    assert {"task_checks", "check_draws"} <= set(inspect(engine).get_table_names())
    assert differences_from_models() == []


# The tables the baseline migration (0001) knows about.
BASELINE_TABLES = {"users", "tasks", "task_logs", "task_checks", "check_draws",
                   "grocery_items", "active_shopping_list"}
