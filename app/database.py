"""
Database connection and session management.

This module sets up the SQLAlchemy "engine" (the connection to SQLite)
and provides a way to get a "session" (a temporary workspace for queries).
"""
import os
from pathlib import Path
from dotenv import load_dotenv
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker, declarative_base
from contextlib import contextmanager

from app.household_scope import INFO_KEY, NoHousehold, current_household, household_scope

# --- File location ---
# The DB file lives in the `data/` folder at the project root, or in the
# folder set by DATA_DIR (the tests use a temporary one).
# We use Path so it works on Windows AND Linux (the VPS).
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Settings from the project's .env file, if there is one. Loaded here because
# every entry point (web app, MCP server, admin CLI) imports this module first,
# so DATA_DIR can come from .env too. Variables already set in the environment
# win over .env, so Docker's settings are never overridden.
load_dotenv(PROJECT_ROOT / ".env")

DATA_DIR = Path(os.environ.get("DATA_DIR") or PROJECT_ROOT / "data")
DATA_DIR.mkdir(parents=True, exist_ok=True)  # Create the folder if it doesn't exist
DB_PATH = DATA_DIR / "household.db"
# Task photos (proofs and inspections) are saved here — see photo_service.py.
PHOTOS_DIR = DATA_DIR / "photos"

# --- The Engine ---
# This is the low-level connection pool to SQLite.
# `check_same_thread=False` is needed because NiceGUI handles
# requests in different threads, and SQLite is conservative by default.
DATABASE_URL = f"sqlite:///{DB_PATH}"
engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False},
    echo=False,  # Set True to see every SQL query in the console (great for debugging!)
)

# Incremented whenever this process executes a non-read SQL statement, so
# live polling (app/live.py) can skip ORM queries when nothing has changed.
_local_writes = 0


@event.listens_for(engine, "after_cursor_execute")
def _track_local_writes(conn, cursor, statement, parameters, context, executemany):
    global _local_writes
    first = statement.lstrip()[:6].upper()
    if first not in ("SELECT", "PRAGMA"):
        _local_writes += 1


def db_epoch() -> tuple:
    """
    Lightweight change token for live polling (app/live.py).

    Combines this process's write counter with SQLite's 4-byte file change
    counter (header bytes 24-27) and file metadata, catching writes from both
    the web app and external processes (MCP server, Admin CLI) without opening
    a SQLAlchemy session or keeping a file handle open.
    """
    try:
        st = DB_PATH.stat()
        with DB_PATH.open("rb") as f:
            f.seek(24)
            change_counter = f.read(4)
        file_sig = (st.st_ino, st.st_size, st.st_mtime_ns, change_counter)
    except OSError:
        file_sig = None
    return (_local_writes, file_sig)


# --- The Session Factory ---
# `SessionLocal()` produces a fresh session whenever called.
# A session = a unit of work = a temporary "scratchpad" for DB operations.
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

# --- The Base Class ---
# All our model classes (Users, Tasks, etc.) will inherit from this.
# It's how SQLAlchemy knows "this Python class maps to a DB table."
Base = declarative_base()


@contextmanager
def get_db(household: int | str | None = None):
    """
    Context manager for database sessions. Each one only sees and saves the
    data of one household: the given one or, by default, the one in use (see
    app/household_scope.py). Raises NoHousehold if there's none.

    Usage:
        with get_db() as db:
            users = db.query(User).all()  # only this household's

    Why a context manager? It guarantees the session is closed even
    if an error happens — preventing connection leaks.
    """
    household = household if household is not None else current_household()
    if household is None:
        raise NoHousehold("No household: use get_db(household_id) or household_scope(household_id)")
    db = SessionLocal(info={INFO_KEY: household})
    try:
        with household_scope(household):
            yield db
            db.commit()  # Save changes if no errors
    except Exception:
        db.rollback()  # Undo changes if something went wrong
        raise
    finally:
        db.close()  # Always release the connection


def init_db():
    """
    Create the tables, or bring an existing database up to date. Safe to run
    every time the app starts: it only applies the migrations
    (app/migrations/versions/) the database doesn't have yet.
    """
    from app.migrations import upgrade_database
    upgrade_database()
    print(f"✓ Database ready at {DB_PATH}")
