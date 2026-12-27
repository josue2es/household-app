"""The housekeeper's entries and exits (app/services/shift_service.py)."""
from datetime import date, datetime, timedelta, timezone

import pytest

from app.database import get_db
from app.models import ROLE_FAMILY, User, WorkShift
from app.services import shift_service as ss
from app.services.task_service import LOCAL_TZ

MONDAY = date(2026, 12, 21)


@pytest.fixture
def clock(monkeypatch):
    """`clock("2026-12-21 08:00")` sets the household's local time."""
    def _set(local: str):
        now = datetime.fromisoformat(local).replace(tzinfo=LOCAL_TZ).astimezone(timezone.utc).replace(tzinfo=None)
        monkeypatch.setattr(ss, "_now", lambda: now)
    _set("2026-12-21 08:00")
    return _set


def run(action, *args, **kwargs):
    with get_db() as db:
        return action(db, *args, **kwargs)


def week_of(user_id, monday=MONDAY):
    [person] = run(ss.week, monday, user_id)
    return person


def times(user_id):
    return [(s.start.strftime("%d %H:%M"), s.end and s.end.strftime("%d %H:%M"), s.minutes)
            for s in week_of(user_id).shifts]


@pytest.fixture
def rosa(users, clock):
    return users["housekeeper"]


# ---------- Clocking in and out ----------

def test_a_day_with_a_break(rosa, clock):
    run(ss.clock_in, rosa)
    clock("2026-12-21 12:05")
    assert run(ss.clock_out, rosa).minutes == 245
    clock("2026-12-21 13:00")
    run(ss.clock_in, rosa)
    assert run(ss.current_shift, rosa).ongoing
    clock("2026-12-21 16:30")
    run(ss.clock_out, rosa)
    assert run(ss.current_shift, rosa) is None
    assert times(rosa) == [("21 08:00", "21 12:05", 245), ("21 13:00", "21 16:30", 210)]
    assert week_of(rosa).minutes == 455


def test_in_twice_or_out_without_being_in(rosa, clock):
    with pytest.raises(ValueError, match="No hay una entrada"):
        run(ss.clock_out, rosa)
    run(ss.clock_in, rosa)
    with pytest.raises(ValueError, match="ya está registrada"):
        run(ss.clock_in, rosa)
    assert len(times(rosa)) == 1


def test_a_night_shift_belongs_to_the_day_it_started(rosa, clock):
    clock("2026-12-27 22:00")  # Sunday, the last day of the week
    run(ss.clock_in, rosa)
    clock("2026-12-28 06:00")
    run(ss.clock_out, rosa)
    assert times(rosa) == [("27 22:00", "28 06:00", 480)]
    assert week_of(rosa, MONDAY + timedelta(days=7)).shifts == []


def test_a_forgotten_exit_doesnt_stop_the_next_day(rosa, clock):
    run(ss.clock_in, rosa)
    clock("2026-12-22 00:00")  # exactly 16 hours: still going
    assert run(ss.current_shift, rosa) and not run(ss.missing_exits)
    clock("2026-12-22 08:00")
    assert run(ss.current_shift, rosa) is None
    [missing] = run(ss.missing_exits, rosa)
    assert missing.day == MONDAY and missing.missing_exit and missing.minutes == 0
    run(ss.clock_in, rosa)
    clock("2026-12-22 16:00")
    run(ss.clock_out, rosa)
    assert times(rosa) == [("21 08:00", None, 0), ("22 08:00", "22 16:00", 480)]


def test_undo(rosa, clock):
    entry = run(ss.clock_in, rosa)
    run(ss.undo_clock_in, rosa, entry.id)
    assert times(rosa) == []

    entry = run(ss.clock_in, rosa)
    clock("2026-12-21 12:00")
    run(ss.clock_out, rosa)
    run(ss.undo_clock_out, rosa, entry.id)
    assert run(ss.current_shift, rosa).id == entry.id


def test_undo_only_the_last_own_uncorrected_one(rosa, users, clock):
    first = run(ss.clock_in, rosa)
    clock("2026-12-21 10:00")
    run(ss.clock_out, rosa)
    with pytest.raises(ValueError):
        run(ss.undo_clock_in, rosa, first.id)  # it already has its exit
    with pytest.raises(ValueError):
        run(ss.undo_clock_out, users["manager"], first.id)
    second = run(ss.clock_in, rosa)
    with pytest.raises(ValueError):
        run(ss.undo_clock_out, rosa, first.id)  # they came back since
    run(ss.save_shift, users["manager"], rosa, "2026-12-21", "10:00", shift_id=second.id)
    with pytest.raises(ValueError):
        run(ss.undo_clock_in, rosa, second.id)  # the manager corrected it meanwhile


# ---------- Corrections ----------

def test_a_manager_notes_the_forgotten_exit(rosa, users, clock):
    entry = run(ss.clock_in, rosa)
    clock("2026-12-23 09:00")
    with pytest.raises(ValueError, match="Falta la hora de salida"):
        run(ss.save_shift, users["manager"], rosa, "2026-12-21", "08:00", "", shift_id=entry.id)
    run(ss.save_shift, users["manager"], rosa, "2026-12-21", "08:00", "16:00", shift_id=entry.id)
    [shift] = week_of(rosa).shifts
    assert (shift.minutes, shift.missing_exit, shift.corrected_by) == (480, False, "Marta")
    assert run(ss.missing_exits) == []


def test_adding_a_shift(rosa, users, clock):
    clock("2026-12-23 09:00")
    run(ss.save_shift, users["admin"], rosa, "2026-12-21", "20:00", "02:30")  # until the next day
    assert times(rosa) == [("21 20:00", "22 02:30", 390)]
    run(ss.save_shift, users["admin"], rosa, "2026-12-23", "08:00")  # today, still working
    clock("2026-12-23 12:00")
    assert run(ss.clock_out, rosa).minutes == 240


@pytest.mark.parametrize("day, start, end, message", [
    ("2026-12-21", "12:00", "14:00", "Se cruza"),
    ("2026-12-21", "07:00", "17:00", "Se cruza"),
    ("2026-12-21", "15:59", "18:00", "Se cruza"),
    ("2026-12-21", "18:00", "18:00", "misma hora"),
    ("2026-12-21", "18:00", "17:00", "más de 16 horas"),
    ("2026-12-22", "08:00", "12:00", "todavía no llega"),
    ("2026-12-22", "10:00", "", "todavía no llega"),
    ("2026-12-21", "", "12:00", "Escribe el día"),
    ("", "08:00", "12:00", "Escribe el día"),
    (None, None, None, "Escribe el día"),
    ("2026-12-21", "18:00", "25:00", "Escribe bien"),
])
def test_impossible_times_are_refused(rosa, users, clock, day, start, end, message):
    clock("2026-12-22 09:00")
    run(ss.save_shift, users["manager"], rosa, "2026-12-21", "08:00", "16:00")
    with pytest.raises(ValueError, match=message):
        run(ss.save_shift, users["manager"], rosa, day, start, end)
    assert len(times(rosa)) == 1


def test_shifts_that_touch_dont_overlap(rosa, users, clock):
    clock("2026-12-21 20:00")
    run(ss.save_shift, users["manager"], rosa, "2026-12-21", "08:00", "12:00")
    run(ss.save_shift, users["manager"], rosa, "2026-12-21", "12:00", "16:00")
    run(ss.save_shift, users["manager"], rosa, "2026-12-21", "06:00", "08:00")
    assert week_of(rosa).minutes == 600


def test_a_shift_cannot_cover_the_current_one(rosa, users, clock):
    run(ss.clock_in, rosa)
    clock("2026-12-21 12:00")
    with pytest.raises(ValueError, match="Se cruza"):
        run(ss.save_shift, users["manager"], rosa, "2026-12-21", "09:00", "10:00")
    run(ss.save_shift, users["manager"], rosa, "2026-12-21", "06:00", "08:00")


def test_shifts_are_only_for_active_housekeepers(users, clock):
    with pytest.raises(ValueError, match="ama de llaves"):
        run(ss.save_shift, users["admin"], users["manager"], "2026-12-21", "07:00", "08:00")


def test_another_persons_shift_isnt_mixed_up(rosa, users, clock):
    entry = run(ss.clock_in, rosa)
    with pytest.raises(ValueError, match="ya no existe"):
        run(ss.save_shift, users["admin"], users["admin"], "2026-12-21", "07:00", "08:00", shift_id=entry.id)


def test_deleting(rosa, clock):
    entry = run(ss.clock_in, rosa)
    run(ss.delete_shift, entry.id)
    assert times(rosa) == []
    with pytest.raises(ValueError, match="ya no existe"):
        run(ss.delete_shift, entry.id)


# ---------- The week ----------

def test_who_is_in_a_week(rosa, users, clock):
    with get_db() as db:
        luz = User(name="Luz", role="housekeeper", avatar_color="teal", is_active=True, password_hash="x")
        db.add(luz)
        db.flush()
        luz_id = luz.id
    run(ss.clock_in, luz_id)
    assert [(p.name, len(p.shifts)) for p in run(ss.week, MONDAY)] == [("Luz", 1), ("Rosa", 0)]
    with get_db() as db:
        db.get(User, luz_id).is_active = False
    # Someone who left stays in the weeks they worked, and only there
    assert [(p.name, p.active) for p in run(ss.week, MONDAY)] == [("Luz", False), ("Rosa", True)]
    assert [p.name for p in run(ss.week, MONDAY - timedelta(days=7))] == ["Rosa"]


def test_hours_text():
    assert [ss.hours_text(m) for m in (0, 45, 60, 485)] == ["0 min", "45 min", "1 h", "8 h 5 min"]


def test_the_fingerprint_follows_every_change(rosa, users, clock):
    seen = [run(ss.shifts_fingerprint)]

    def changed():
        seen.append(run(ss.shifts_fingerprint))
        return seen[-1] != seen[-2]

    entry = run(ss.clock_in, rosa)
    assert changed()
    clock("2026-12-22 08:00")
    assert changed()  # nobody wrote anything, but now the exit is missing
    run(ss.save_shift, users["manager"], rosa, "2026-12-21", "08:00", "15:00", shift_id=entry.id)
    assert changed()
    run(ss.save_shift, users["manager"], rosa, "2026-12-21", "09:00", "15:00", shift_id=entry.id)
    assert changed()
    run(ss.delete_shift, entry.id)
    assert changed()


# ---------- The agent's tool ----------

def test_who_reads_the_hours_through_the_agent(rosa, users, clock, monkeypatch):
    from app import mcp_server as ms
    run(ss.clock_in, rosa)
    clock("2026-12-21 16:00")
    run(ss.clock_out, rosa)
    with get_db() as db:
        db.add(User(name="Luz", role="housekeeper", avatar_color="teal", is_active=True, password_hash="x"))

    def names(caller):
        monkeypatch.setattr(ms, "_caller", lambda ctx: caller)
        result = ms.get_work_hours("2026-12-24")
        return result.get("error") or [(p["name"], p["total_minutes"]) for p in result["people"]]

    everyone = [("Luz", 0), ("Rosa", 480)]
    assert names(ms.HOUSEHOLD) == everyone
    assert names(ms.Caller(users["manager"], "Marta", "manager")) == everyone
    assert names(ms.Caller(rosa, "Rosa", "housekeeper")) == [("Rosa", 480)]
    assert "Leo can't" in names(ms.Caller(99, "Leo", ROLE_FAMILY))

    monkeypatch.setattr(ms, "_caller", lambda ctx: ms.HOUSEHOLD)
    result = ms.get_work_hours("2026-12-21")
    assert (result["week_start"], result["week_end"]) == ("2026-12-21", "2026-12-27")
    assert result["people"][1]["shifts"] == [{"day": "2026-12-21", "entry": "08:00", "exit": "16:00", "minutes": 480,
                                              "state": "finished", "corrected": False}]
    assert "Invalid date" in ms.get_work_hours("mañana")["error"]
    assert "Invalid date" in ms.get_work_hours("9999-12-31")["error"]


# ---------- Deleting a person (Admin CLI) ----------

def test_deleting_a_person_deletes_their_shifts_only(rosa, users, clock, monkeypatch):
    from app import admin
    clock("2026-12-22 09:00")
    run(ss.save_shift, users["manager"], rosa, "2026-12-21", "08:00", "16:00")

    def delete(user_id, name):
        monkeypatch.setattr(admin, "pick_user", lambda message: {"id": user_id, "name": name})
        monkeypatch.setattr(admin, "prompt", lambda message: name)
        admin.delete_user()

    delete(users["manager"], "Marta")
    [shift] = week_of(rosa).shifts
    assert shift.corrected_by == ""  # still marked as corrected
    delete(rosa, "Rosa")
    with get_db() as db:
        assert db.query(WorkShift).count() == 0
