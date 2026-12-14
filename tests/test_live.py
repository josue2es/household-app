"""Pinning tests for live-update fingerprints and LiveView change detection."""
from datetime import timedelta

from app.database import get_db
from app.live import LiveView
from app.models import TaskCheck
from app.services import check_service as cs, grocery_service as gs, task_service as ts
from factories import local_today, make_task


def test_tasks_fingerprint_changes_on_task_or_completion(users):
    with get_db() as db:
        fp0 = ts.tasks_fingerprint(db)
    task_id = make_task("Barrer")
    with get_db() as db:
        fp1 = ts.tasks_fingerprint(db)
        assert fp1 != fp0
        ts.update_task(db, task_id, "Barrer sala", "Con escoba", "daily", {})
    with get_db() as db:
        fp2 = ts.tasks_fingerprint(db)
        assert fp2 != fp1
        log_id = ts.complete_task(db, task_id, users["housekeeper"]).id
    with get_db() as db:
        fp3 = ts.tasks_fingerprint(db)
        assert fp3 != fp2
        ts.undo_task_completion(db, log_id)
    with get_db() as db:
        fp4 = ts.tasks_fingerprint(db)
        assert fp4 != fp3


def test_checks_and_feedback_fingerprints_detect_changes(users):
    today = local_today()
    task_id = make_task("Cocina")
    with get_db() as db:
        c0 = cs.checks_fingerprint(db, today)
        f0 = cs.feedback_fingerprint(db, today - timedelta(days=60))
        check = TaskCheck(day=today, kind=cs.KIND_PHOTO, slot=1, task_id=task_id)
        db.add(check)
        db.flush()
        check_id = check.id
    with get_db() as db:
        c1 = cs.checks_fingerprint(db, today)
        assert c1 != c0
        assert cs.feedback_fingerprint(db, today - timedelta(days=60)) == f0
        cs.record_proof_photo(db, check_id, users["housekeeper"], "2026-10-12/a.jpg")
    with get_db() as db:
        c2 = cs.checks_fingerprint(db, today)
        assert c2 != c1
        cs.review_check(db, check_id, users["manager"], 5, "Muy bien")
    with get_db() as db:
        c3 = cs.checks_fingerprint(db, today)
        f1 = cs.feedback_fingerprint(db, today - timedelta(days=60))
        assert c3 != c2
        assert f1 != f0


def test_list_fingerprint_changes_on_add_note_purchase(users):
    with get_db() as db:
        fp0 = gs.list_fingerprint(db)
        entry_id = gs.add_to_active_list(db, "Leche", users["housekeeper"], "Carnes y Lácteos").id
    with get_db() as db:
        fp1 = gs.list_fingerprint(db)
        assert fp1 != fp0
        gs.set_note(db, entry_id, "2 L")
    with get_db() as db:
        fp2 = gs.list_fingerprint(db)
        assert fp2 != fp1
        gs.mark_as_purchased(db, entry_id)
    with get_db() as db:
        fp3 = gs.list_fingerprint(db)
        assert fp3 == fp0


def test_live_view_redraws_only_on_change_and_skips_when_popup_open(monkeypatch):
    import app.live as live_mod

    state = {"fp": 1, "redraws": 0, "popup": False}
    timers = []

    from types import SimpleNamespace

    class FakeClient:
        elements = {}
        layout = None

    monkeypatch.setattr(live_mod, "context", SimpleNamespace(client=FakeClient()))
    monkeypatch.setattr(live_mod.ui, "timer", lambda sec, cb: timers.append((sec, cb)))

    lv = LiveView(
        lambda: state["fp"],
        lambda: state.__setitem__("redraws", state["redraws"] + 1),
        epoch=None,
    )
    monkeypatch.setattr(lv, "_popup_open", lambda: state["popup"])

    assert len(timers) == 1
    lv._check()
    assert state["redraws"] == 0

    state["fp"] = 2
    state["popup"] = True
    lv._check()
    assert state["redraws"] == 0  # deferred while popup open

    state["popup"] = False
    lv._check()
    assert state["redraws"] == 1

    # Self-triggered refresh updates _last so the next check does not redraw again
    state["fp"] = 3
    lv.refresh()
    assert state["redraws"] == 2
    lv._check()
    assert state["redraws"] == 2


def test_live_view_db_epoch_skips_idle_and_catches_external_writes(monkeypatch, users):
    import sqlite3
    from types import SimpleNamespace
    import app.live as live_mod
    from app.database import DB_PATH

    class FakeClient:
        elements = {}
        layout = None

    monkeypatch.setattr(live_mod, "context", SimpleNamespace(client=FakeClient()))
    monkeypatch.setattr(live_mod.ui, "timer", lambda sec, cb: None)

    calls = {"fp": 0, "redraw": 0}

    def fp():
        calls["fp"] += 1
        with get_db() as db:
            return gs.list_fingerprint(db)

    lv = LiveView(fp, lambda: calls.__setitem__("redraw", calls["redraw"] + 1))
    assert calls["fp"] == 1

    # Idle tick: DB untouched -> fingerprint is NOT called
    lv._check()
    assert calls["fp"] == 1
    assert calls["redraw"] == 0

    # In-process write -> epoch changes -> fingerprint runs and redraws
    with get_db() as db:
        gs.add_to_active_list(db, "Leche", users["housekeeper"], "Carnes y Lácteos")
    lv._check()
    assert calls["fp"] == 2
    assert calls["redraw"] == 1

    # Next idle tick -> skipped again
    lv._check()
    assert calls["fp"] == 2

    # External SQLite write (like MCP server) -> file change counter bumps -> redraws
    conn = sqlite3.connect(DB_PATH)
    try:
        conn.execute("UPDATE active_shopping_list SET note = '2 L'")
        conn.commit()
    finally:
        conn.close()
    lv._check()
    assert calls["fp"] == 3
    assert calls["redraw"] == 2
