"""
Whose data is this? One server can serve several families (households), and
this is the single place that keeps them apart.

Every row has a household_id. Nobody filters by it by hand: each database
session (get_db, in app/database.py) belongs to one household, and the two
listeners below
  - add "household_id = mine" to every query, update and delete of that session;
  - refuse to save a row of another household.

Which household a session belongs to, in order:
  1. the one given: get_db(household_id)
  2. the current scope: `with household_scope(household_id): ...`
  3. on the web, the one of the person logged in (app/auth.py sets it up)
If there's none, get_db raises NoHousehold. So code that forgets to say whose
data it wants fails, instead of showing a family another family's data.

The few things that look across households (the login, an agent's key) ask
for it: get_db(ALL_HOUSEHOLDS).
"""
import functools
from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar

from sqlalchemy import column, event
from sqlalchemy.orm import Session, declared_attr, with_loader_criteria

# A session that sees every household. Use it only to find out which one to use.
ALL_HOUSEHOLDS = "all"
INFO_KEY = "household"  # in Session.info


class NoHousehold(RuntimeError):
    """The database was used without saying whose data is wanted."""


class InHousehold:
    """Mark of the models whose rows belong to a household: all but Household."""
    @declared_attr
    def household_id(cls):  # each model has its own instead (household_column, in app/models.py)
        return column("household_id")


# A ContextVar is like a global variable, but each request or thread has its own value.
_scope: ContextVar[int | str | None] = ContextVar("household", default=None)
_from_session: Callable[[], int | None] = lambda: None


def set_session_source(source: Callable[[], int | None]) -> None:
    """The web app's answer to "which household is this?" when there's no scope."""
    global _from_session
    _from_session = source


def current_household() -> int | str | None:
    """The household in use, ALL_HOUSEHOLDS, or None."""
    scope = _scope.get()
    return scope if scope is not None else _from_session()


def household_id() -> int:
    """The id of the household in use. Raises NoHousehold if there isn't exactly one."""
    current = current_household()
    if not isinstance(current, int):
        raise NoHousehold("No household: use get_db(household_id) or household_scope(household_id)")
    return current


@contextmanager
def household_scope(household: int | str):
    """Everything inside uses this household's data."""
    token = _scope.set(household)
    try:
        yield
    finally:
        _scope.reset(token)


def use_household(household: int) -> None:
    """From now on, this household: for programs with a single user, like the Admin CLI."""
    _scope.set(household)


def in_this_household(fn: Callable) -> Callable:
    """
    `fn`, keeping the household in use now. Another thread (run.io_bound,
    threading.Thread) doesn't know who's logged in: give it this instead of `fn`.
    """
    household = household_id()

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        with household_scope(household):
            return fn(*args, **kwargs)
    return wrapper


@event.listens_for(Session, "do_orm_execute")
def _only_this_household(state) -> None:
    household = state.session.info.get(INFO_KEY)
    if household == ALL_HOUSEHOLDS or state.execution_options.get("all_households"):
        return
    if not isinstance(household, int):
        raise NoHousehold("This session has no household: make it with get_db()")
    if not state.is_orm_statement:
        raise NoHousehold("Raw SQL can't be filtered by household: query the models instead")
    state.statement = state.statement.options(with_loader_criteria(
        InHousehold, lambda cls: cls.household_id == household, include_aliases=True))


@event.listens_for(Session, "before_flush")
def _save_only_this_household(session, _context, _instances) -> None:
    household = session.info.get(INFO_KEY)
    if household == ALL_HOUSEHOLDS:
        return
    for row in [*session.new, *session.dirty, *session.deleted]:
        if not isinstance(row, InHousehold):
            continue
        if row.household_id is None and row in session.new:
            row.household_id = household
        if household is None or row.household_id != household:
            raise NoHousehold(f"{row!r} belongs to household {row.household_id}, not to {household}")
