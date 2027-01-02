"""
Database migrations: a new database, databases from older versions of the
app, and models.py agreeing with the migrations.
"""
from datetime import date

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

from app import database
from app.database import Base, engine, get_db, init_db
from app.migrations import alembic_config
from app.household_scope import ALL_HOUSEHOLDS
from app.models import AppState, CheckDraw, DayOff, DoseLog, GroceryItem, Household, Treatment, User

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


def database_as_before_migrations(existing_users_sql: str | None = None):
    """
    A database as the app made it before migrations existed: the baseline's
    tables (migration 0001, frozen, unlike models.py) without alembic_version.
    `existing_users_sql` creates an older users table first.
    """
    start_from_scratch()
    if existing_users_sql:
        with engine.begin() as conn:
            conn.execute(text(existing_users_sql))
            conn.execute(text("CREATE UNIQUE INDEX ix_users_name ON users (name)"))
            conn.execute(text("INSERT INTO users (name, password_hash) VALUES ('Alice', 'x')"))
    config = alembic_config()
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0001")
        conn.execute(text("DROP TABLE alembic_version"))


def test_database_from_before_migrations_keeps_its_data():
    database_as_before_migrations()
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO users (name, password_hash, role, is_active) "
                          "VALUES ('Rosa', 'x', 'housekeeper', 1)"))
    init_db()
    assert current_revision() == HEAD
    with get_db() as db:
        assert db.query(User).one().role == "housekeeper"
    assert differences_from_models() == []


def test_database_from_before_roles_and_photo_checks():
    """The oldest shape: users without role/is_active, no task_checks or check_draws."""
    # As create_all() made the users table back then
    database_as_before_migrations(
        "CREATE TABLE users (id INTEGER NOT NULL, name VARCHAR(50) NOT NULL, "
        "password_hash VARCHAR(200) NOT NULL, avatar_color VARCHAR(20), "
        "created_at DATETIME, PRIMARY KEY (id))")
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE task_checks"))
        conn.execute(text("DROP TABLE check_draws"))
    init_db()
    assert current_revision() == HEAD
    with get_db() as db:
        alice = db.query(User).one()
        assert (alice.role, alice.is_active) == ("admin", True)  # nobody loses access
    assert {"task_checks", "check_draws"} <= set(inspect(engine).get_table_names())
    assert differences_from_models() == []


# --- Migration 0009: households ---

def migrate_to(revision: str) -> None:
    config = alembic_config()
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        (command.downgrade if revision < (current_revision() or "") else command.upgrade)(config, revision)


def all_rows() -> dict[str, list[dict]]:
    """Every row of every table (but Alembic's own), as dicts."""
    with engine.connect() as conn:
        return {
            table: [dict(row) for row in conn.execute(text(f"SELECT * FROM {table} ORDER BY rowid")).mappings()]
            for table in inspect(engine).get_table_names() if table != "alembic_version"
        }


def schema() -> dict:
    """Each table's columns, keys, constraints and indexes, without the constraints' names."""
    inspector = inspect(engine)
    return {
        table: {
            "columns": {c["name"]: (str(c["type"]), c["nullable"], c["default"])
                        for c in inspector.get_columns(table)},
            "primary key": inspector.get_pk_constraint(table)["constrained_columns"],
            "foreign keys": sorted((fk["constrained_columns"], fk["referred_table"])
                                   for fk in inspector.get_foreign_keys(table)),
            "unique": sorted(u["column_names"] for u in inspector.get_unique_constraints(table)),
            "indexes": sorted((i["name"], i["column_names"], i["unique"]) for i in inspector.get_indexes(table)),
        }
        for table in inspector.get_table_names() if table != "alembic_version"
    }


def populated_database_before_households() -> None:
    """A database at migration 0008 with rows in all of its 15 tables."""
    start_from_scratch()
    migrate_to("0008")
    rows = {
        "users": [
            dict(id=1, name="Ana", password_hash="x", role="admin", is_active=1, news_seen=3, health_private=1),
            dict(id=4, name="Rosa", password_hash="y", role="housekeeper", is_active=0, health_private=0),
        ],
        "tasks": [dict(id=i, name=f"Tarea {i}", frequency_type="weekly", frequency_config='{"weekday": 1}',
                       is_active=1, assigned_to_user_id=4 if i % 2 else None) for i in range(1, 41)],
        "task_logs": [dict(id=i, task_id=i % 40 + 1, user_id=4, completed_at="2026-12-01 10:00:00.000000")
                      for i in range(1, 501)],
        "task_checks": [dict(id=i, day="2026-12-01", kind=kind, slot=slot, task_id=i, photo_path=f"{i}.jpg",
                             rating=5, comment="¡Bien!", reviewed_by_user_id=1)
                        for i, (kind, slot) in enumerate([("photo", 1), ("photo", 2), ("inspection", 1)], 1)],
        "check_draws": [dict(day="2026-12-01"), dict(day="2026-12-02")],
        "days_off": [dict(day="2026-12-24", created_by_user_id=1), dict(day="2026-12-25")],
        "push_subscriptions": [dict(id=1, user_id=4, endpoint="https://push.example/1", p256dh="p", auth="a")],
        "app_state": [dict(key="morning_reminder_day", value="2026-12-02")],
        "grocery_items": [dict(id=2, name="Leche", category="Lácteos", purchase_count=7),
                          dict(id=3, name="leche", category="Otros", purchase_count=0)],
        "active_shopping_list": [dict(id=9, item_id=2, added_by_user_id=4, is_purchased=0, note="2 L")],
        "agent_keys": [dict(id=1, user_id=1, label="Claude", key_hash="h", hint="abc")],
        "treatments": [dict(id=5, user_id=1, name="Losartán", dose="1", schedule="", reason="", notes="",
                            private=1, source="app", dose_times='["08:00"]', reminders=1)],
        "dose_logs": [dict(id=i, treatment_id=5, user_id=1, day="2026-12-01", slot=slot, source="app",
                           taken_at="2026-12-01 14:00:00.000000") for i, slot in enumerate(["08:00", None, None], 1)],
        "dose_reminders": [dict(treatment_id=5, day="2026-12-01", slot="08:00")],
        "ailments": [dict(id=1, user_id=1, name="Gripe", started_on="2026-12-01", notes="", private=0,
                          source="agent")],
    }
    with engine.begin() as conn:
        for table, table_rows in rows.items():
            for row in table_rows:
                conn.execute(text(f"INSERT INTO {table} ({', '.join(row)}) "
                                  f"VALUES ({', '.join(':' + column for column in row)})"), row)
    assert all(all_rows().values()) and len(all_rows()) == 15  # no table left empty


def test_everything_goes_to_household_1_and_nothing_is_lost():
    populated_database_before_households()
    before = all_rows()
    init_db()
    after = all_rows()

    [household] = after.pop("households")
    assert (household["id"], household["name"], household["timezone"]) == (1, "Mi casa", "Etc/GMT+6")
    assert len(household["invite_code"]) == 16
    # The same rows, with the same values, plus the household.
    expected = {table: [row | {"household_id": 1} for row in rows] for table, rows in before.items()}
    for treatment in expected["treatments"]:
        treatment["kind"] = "medical"  # migration 0010
        treatment |= {"stock": None, "units_per_dose": 1, "low_stock_alerted": 0}  # migration 0012
    for dose in expected["dose_logs"]:
        dose |= {"marked_by_user_id": None, "skipped": 0, "units_used": None}  # 0011 and 0012
    for person in expected["users"]:
        person["has_login"] = 1  # migration 0013
    # When the dose times were set wasn't known: the day of the migration, here
    assert [t.pop("dose_times_since")[:4] >= "2026" for t in after["treatments"]] == [True]
    expected |= {"caregivers": [], "missed_dose_alerts": [], "vital_signs": [], "work_shifts": [], "invites": [],
                     "ailment_treatments": []}  # nobody gets access by migrating
    assert after == expected
    with engine.connect() as conn:
        assert conn.execute(text("PRAGMA foreign_key_check")).all() == []
        assert conn.execute(text("PRAGMA integrity_check")).scalar() == "ok"


def test_the_migrated_tables_are_exactly_the_models():
    """Primary keys and defaults too, which compare_metadata doesn't look at."""
    populated_database_before_households()
    before = schema()
    init_db()
    migrated = schema()
    start_from_scratch()
    Base.metadata.create_all(engine)
    from_models = schema()
    for tables in (migrated, from_models):
        for table in tables.values():
            for name, (type_, nullable, _) in table["columns"].items():
                table["columns"][name] = (type_, nullable)
    assert migrated == from_models
    # Migrating didn't drop the defaults that columns already had.
    assert before["treatments"]["columns"]["dose_times"][2] is not None


def test_a_migration_that_fails_half_way_changes_nothing(monkeypatch):
    populated_database_before_households()
    before = all_rows(), schema()

    def fail(*args, **kwargs):
        raise RuntimeError("no space left")

    with monkeypatch.context() as patch:
        patch.setattr("alembic.op.create_index", fail)  # its last step
        with pytest.raises(RuntimeError, match="no space left"):
            init_db()
    assert (all_rows(), schema()) == before
    assert current_revision() == "0008"
    init_db()  # and it can be tried again
    assert current_revision() == HEAD


def test_going_back_to_before_households():
    populated_database_before_households()
    before = all_rows(), schema()
    migrate_to("0009")
    migrate_to("0008")
    assert (all_rows(), schema()) == before


def test_going_back_is_refused_with_two_households():
    with get_db() as db:
        db.add(Household(name="Otra casa", timezone="America/Bogota"))
    before = all_rows()
    with pytest.raises(RuntimeError, match="more than one household"):
        migrate_to("0008")
    assert all_rows() == before


# --- Skipped doses and stock ---

def test_going_back_drops_the_skipped_doses_only(users):
    """An older version would show a skipped dose as taken."""
    with get_db() as db:
        treatment = Treatment(user_id=users["housekeeper"], name="Losartán", dose_times=["08:00"], stock=5)
        db.add(treatment)
        db.flush()
        for slot, skipped in [("08:00", True), (None, False)]:
            db.add(DoseLog(treatment_id=treatment.id, user_id=treatment.user_id, day=date(2026, 12, 1),
                           slot=slot, skipped=skipped))
    migrate_to("0011")
    assert [row["slot"] for row in all_rows()["dose_logs"]] == [None]
    init_db()
    assert differences_from_models() == []


# --- Unique per household ---

SAME_IN_ANOTHER_HOUSEHOLD = [
    lambda **home: User(name="Ana", password_hash="x", **home),
    lambda **home: GroceryItem(name="Leche", **home),
    lambda **home: DayOff(day=date(2026, 12, 25), **home),
    lambda **home: CheckDraw(day=date(2026, 12, 25), **home),
    lambda **home: AppState(key="morning_reminder_day", **home),
]


@pytest.mark.parametrize("make", SAME_IN_ANOTHER_HOUSEHOLD)
def test_unique_within_a_household_only(make):
    with get_db(ALL_HOUSEHOLDS) as db:
        other = Household(name="Otra casa", timezone="America/Bogota")
        db.add(other)
        db.flush()
        db.add_all([make(household_id=1), make(household_id=other.id)])
    with pytest.raises(IntegrityError):
        with get_db() as db:
            db.add(make())
