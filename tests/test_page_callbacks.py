"""Tests that open-page mutating callbacks re-verify active sessions and roles."""
from types import SimpleNamespace

import pytest

from app import auth, ui_helpers
from app.database import get_db
from app.models import ActiveShoppingItem, Task, TaskLog, User
from app.pages import add_task_page, groceries_page, tasks_page
from app.services import grocery_service as gs
from factories import make_task


@pytest.fixture
def session_env(monkeypatch):
    """Fake NiceGUI user storage, navigation, and notifications so callbacks run headless."""
    storage: dict = {}
    navigated: list[str] = []
    snackbars: list = []

    fake_ui = SimpleNamespace(
        navigate=SimpleNamespace(to=lambda url: navigated.append(url)),
        notify=lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(auth, "app", SimpleNamespace(storage=SimpleNamespace(user=storage)))
    monkeypatch.setattr(ui_helpers, "ui", fake_ui)
    monkeypatch.setattr(tasks_page, "ui", fake_ui)
    monkeypatch.setattr(tasks_page, "undo_snackbar", lambda msg, cb, **kw: snackbars.append(cb))
    monkeypatch.setattr(groceries_page, "ui", fake_ui)
    monkeypatch.setattr(groceries_page, "undo_snackbar", lambda msg, cb, **kw: snackbars.append(cb))
    monkeypatch.setattr(add_task_page, "ui", fake_ui)
    monkeypatch.setattr(add_task_page, "show_success", lambda *a, **kw: None)
    monkeypatch.setattr(add_task_page, "show_error", lambda *a, **kw: None)

    return SimpleNamespace(storage=storage, navigated=navigated, snackbars=snackbars)


def _deactivate(user_id: int) -> None:
    with get_db() as db:
        db.get(User, user_id).is_active = False


def test_task_callbacks_block_deactivated_user(users, session_env):
    task_id = make_task("Barrer")
    session_env.storage["user_id"] = users["housekeeper"]
    refreshes = []

    # Active user can complete and undo
    tasks_page._complete(task_id, "Barrer", lambda: refreshes.append("r"))
    with get_db() as db:
        log = db.query(TaskLog).one()
        log_id = log.id
    assert len(refreshes) == 1

    # Once deactivated, _undo and _complete must redirect and leave DB untouched
    _deactivate(users["housekeeper"])
    tasks_page._undo(log_id, lambda: refreshes.append("undo"))
    assert session_env.navigated == ["/login"]
    with get_db() as db:
        assert db.query(TaskLog).count() == 1

    tasks_page._complete(task_id, "Barrer", lambda: refreshes.append("complete"))
    assert session_env.navigated == ["/login", "/login"]
    with get_db() as db:
        assert db.query(TaskLog).count() == 1
    assert refreshes == ["r"]


def test_grocery_callbacks_block_deactivated_user(users, session_env):
    with get_db() as db:
        entry_id = gs.add_to_active_list(db, "Leche", users["housekeeper"], category="Otros").id
    session_env.storage["user_id"] = users["housekeeper"]
    refreshes = []

    # Active user can mark purchased, then gets deactivated before tapping undo/remove/quick_add
    groceries_page._on_purchased(entry_id, "Leche", lambda: refreshes.append("buy"))
    with get_db() as db:
        assert db.get(ActiveShoppingItem, entry_id).is_purchased is True

    _deactivate(users["housekeeper"])

    groceries_page._undo_purchase(entry_id, lambda: refreshes.append("undo"))
    with get_db() as db:
        assert db.get(ActiveShoppingItem, entry_id).is_purchased is True

    with get_db() as db:
        entry2_id = gs.add_to_active_list(db, "Pan", users["admin"], category="Otros").id

    groceries_page._on_purchased(entry2_id, "Pan", lambda: refreshes.append("buy2"))
    groceries_page._on_removed(entry2_id, "Pan", users["admin"], None, lambda: refreshes.append("rm"))
    groceries_page._quick_add("Huevos", lambda: refreshes.append("quick"))

    assert session_env.navigated == ["/login", "/login", "/login", "/login"]
    with get_db() as db:
        assert db.get(ActiveShoppingItem, entry2_id).is_purchased is False
        assert len(gs.get_active_list(db)) == 1
    assert refreshes == ["buy"]


def test_add_task_save_enforces_role_and_active_session(users, session_env):
    state = {
        "name": "Nueva tarea",
        "description": "",
        "frequency_type": "daily",
        "assigned": 0,
    }

    # Housekeeper cannot save a task even with a valid session
    session_env.storage["user_id"] = users["housekeeper"]
    add_task_page._save(state, None, "/tasks")
    assert session_env.navigated == ["/login"]
    with get_db() as db:
        assert db.query(Task).count() == 0

    # Deactivated manager cannot save a task
    _deactivate(users["manager"])
    session_env.storage["user_id"] = users["manager"]
    add_task_page._save(state, None, "/tasks")
    assert session_env.navigated == ["/login", "/login"]
    with get_db() as db:
        assert db.query(Task).count() == 0

    # Active admin can save a task
    session_env.storage["user_id"] = users["admin"]
    add_task_page._save(state, None, "/tasks")
    assert session_env.navigated == ["/login", "/login", "/tasks"]
    with get_db() as db:
        assert [t.name for t in db.query(Task).all()] == ["Nueva tarea"]
