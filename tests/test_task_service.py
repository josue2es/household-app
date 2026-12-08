"""Frequency rules, completions and the flexible-task countdown."""
from datetime import date, timedelta

import pytest

from app.database import get_db
from app.models import Task, TaskLog
from app.services import task_service as ts
from factories import local_today, make_task, utc_naive_at_local_noon

WEDNESDAY = date(2026, 10, 14)


def due(frequency_type: str, config: dict, day: date, is_active: bool = True) -> bool:
    task = Task(name="t", frequency_type=frequency_type, frequency_config=config, is_active=is_active)
    return ts.is_task_due_today(task, day)


@pytest.mark.parametrize("frequency_type, config, day, expected", [
    ("daily", {}, WEDNESDAY, True),
    ("weekly", {"weekday": 2}, WEDNESDAY, True),
    ("weekly", {"weekday": 3}, WEDNESDAY, False),
    ("specific_days", {"weekdays": [0, 2, 4]}, WEDNESDAY, True),
    ("specific_days", {"weekdays": [1, 3]}, WEDNESDAY, False),
    ("monthly", {"day": 14}, WEDNESDAY, True),
    ("monthly", {"day": 15}, WEDNESDAY, False),
    ("once", {"date": "2026-10-14"}, WEDNESDAY, True),
    ("once", {"date": "2026-10-15"}, WEDNESDAY, False),
    ("once", {}, WEDNESDAY, False),
    ("weekly_any", {}, WEDNESDAY, True),
    ("every_x_days", {"days": 10}, WEDNESDAY, True),
    ("not_a_type", {}, WEDNESDAY, False),
])
def test_is_task_due(frequency_type, config, day, expected):
    assert due(frequency_type, config, day) is expected


def test_inactive_task_is_never_due():
    assert due("daily", {}, WEDNESDAY, is_active=False) is False


def test_weekly_any_period_is_monday_to_sunday_local_time():
    start, end = ts._period_bounds("weekly_any", WEDNESDAY)
    # Monday 00:00 and Sunday 23:59:59 in UTC-6, stored as UTC
    assert start == ts._local_date_to_utc_bounds(date(2026, 10, 12))[0]
    assert end == ts._local_date_to_utc_bounds(date(2026, 10, 18))[1]


def test_bimonthly_blocks():
    start, end = ts._period_bounds("bimonthly_any", date(2026, 12, 5))
    assert start == ts._local_date_to_utc_bounds(date(2026, 11, 1))[0]
    assert end == ts._local_date_to_utc_bounds(date(2026, 12, 31))[1]


def test_complete_and_undo_a_daily_task(users):
    task_id = make_task("Lavar platos")
    with get_db() as db:
        assert [t.id for t in ts.get_pending_tasks_today(db)] == [task_id]
        log_id = ts.complete_task(db, task_id, users["housekeeper"]).id
    with get_db() as db:
        assert ts.get_pending_tasks_today(db) == []
        assert [(t.id, log.id) for t, log in ts.get_completed_tasks_for_today(db)] == [(task_id, log_id)]
        ts.undo_task_completion(db, log_id)
    with get_db() as db:
        assert [t.id for t in ts.get_pending_tasks_today(db)] == [task_id]


def test_weekly_any_done_earlier_this_week_is_not_pending(users):
    today = local_today()
    task_id = make_task("Refrigerador", "weekly_any")
    monday = today - timedelta(days=today.weekday())
    with get_db() as db:
        db.add(TaskLog(task_id=task_id, user_id=users["housekeeper"],
                       completed_at=utc_naive_at_local_noon(monday)))
    with get_db() as db:
        assert ts.get_pending_tasks_today(db) == []


def test_removed_task_disappears():
    task_id = make_task("Regar")
    with get_db() as db:
        ts.remove_task(db, task_id)
    with get_db() as db:
        assert ts.get_pending_tasks_today(db) == []
        assert db.get(Task, task_id).is_active is False  # soft delete keeps history


def test_every_x_days_countdown_and_overdue(users):
    today = local_today()
    on_time = make_task("Ventanas", "every_x_days", {"days": 7})
    late = make_task("Cortinas", "every_x_days", {"days": 7})
    with get_db() as db:
        # Done 9 days ago: it came back 2 days ago and has 4 days left.
        db.add(TaskLog(task_id=on_time, user_id=users["housekeeper"],
                       completed_at=utc_naive_at_local_noon(today - timedelta(days=9))))
        # Done 15 days ago: it came back 8 days ago, more than 7: overdue.
        db.add(TaskLog(task_id=late, user_id=users["housekeeper"],
                       completed_at=utc_naive_at_local_noon(today - timedelta(days=15))))
    with get_db() as db:
        tasks = [db.get(Task, on_time), db.get(Task, late)]
        urgency = ts.get_flexible_urgency(db, tasks, today)
    assert urgency[on_time] == (4, False)
    assert urgency[late] == (0, True)


def test_weekly_any_overdue_when_last_week_was_missed():
    today = local_today()
    task_id = make_task("Refrigerador", "weekly_any", created_days_ago=21)
    with get_db() as db:
        urgency = ts.get_flexible_urgency(db, [db.get(Task, task_id)], today)
    days_remaining, is_overdue = urgency[task_id]
    assert days_remaining == 6 - today.weekday()  # until Sunday
    assert is_overdue is True


def test_new_weekly_any_task_is_not_overdue():
    today = local_today()
    task_id = make_task("Refrigerador", "weekly_any", created_days_ago=0)
    with get_db() as db:
        urgency = ts.get_flexible_urgency(db, [db.get(Task, task_id)], today)
    assert urgency[task_id][1] is False


def test_create_task_trims_text():
    with get_db() as db:
        task = ts.create_task(db, name="  Barrer  ", description=" sala ",
                              frequency_type="daily", frequency_config={})
        assert (task.name, task.description) == ("Barrer", "sala")


# ---------- Editing and assigning (the "Todas las tareas" page) ----------

def test_update_task(users):
    task_id = make_task("Barrer")
    with get_db() as db:
        ts.update_task(db, task_id, " Barrer y trapear ", "sala", "weekly", {"weekday": 0},
                       assigned_to_user_id=users["housekeeper"])
    with get_db() as db:
        task = db.get(Task, task_id)
        assert (task.name, task.description, task.frequency_type, task.frequency_config,
                task.assigned_to_user_id) == ("Barrer y trapear", "sala", "weekly", {"weekday": 0},
                                              users["housekeeper"])


def test_deleted_task_cannot_be_edited():
    task_id = make_task("Barrer")
    with get_db() as db:
        ts.remove_task(db, task_id)
    with pytest.raises(ValueError, match="no encontrada"):
        with get_db() as db:
            ts.update_task(db, task_id, "x", "", "daily", {})


def test_each_person_sees_their_tasks_and_unassigned_ones(users):
    anyones = make_task("Barrer")
    rosas = make_task("Planchar", assigned_to_user_id=users["housekeeper"])
    anas = make_task("Pagar la luz", assigned_to_user_id=users["admin"])
    with get_db() as db:
        def pending(user_id):
            return {t.id for t in ts.get_pending_tasks_today(db, user_id)}
        assert pending(users["housekeeper"]) == {anyones, rosas}
        assert pending(users["admin"]) == {anyones, anas}
        assert pending(None) == {anyones, rosas, anas}  # admins and managers see everything


def test_completed_list_follows_the_same_rule(users):
    anas = make_task("Pagar la luz", assigned_to_user_id=users["admin"])
    with get_db() as db:
        ts.complete_task(db, anas, users["admin"])
    with get_db() as db:
        assert ts.get_completed_tasks_for_today(db, users["housekeeper"]) == []
        assert len(ts.get_completed_tasks_for_today(db, users["admin"])) == 1


@pytest.mark.parametrize("frequency_type, config, plain, detailed", [
    ("daily", {}, "Diario", "Diario"),
    ("weekly", {"weekday": 0}, "Semanal", "Semanal · lunes"),
    ("specific_days", {"weekdays": [4, 0, 2]}, "Días específicos", "Lun · Mié · Vie"),
    ("monthly", {"day": 5}, "Mensual", "Mensual · día 5"),
    ("once", {"date": "2026-08-20"}, "Una vez", "Una vez · 20 ago"),
    ("every_x_days", {"days": 10}, "Cada 10 días", "Cada 10 días"),
    ("weekly", {}, "Semanal", "Semanal"),  # incomplete: no crash
])
def test_frequency_labels(frequency_type, config, plain, detailed):
    assert ts.frequency_label(frequency_type, config) == plain
    assert ts.frequency_label(frequency_type, config, detailed=True) == detailed


def test_tasks_due_on_each_day_of_the_week(users):
    monday = date(2026, 12, 7)
    make_task("Barrer")                                            # every day
    make_task("Planchar", "weekly", {"weekday": 2})                # Wednesdays
    make_task("Dentista", "once", {"date": "2026-12-11"})          # that Friday only
    make_task("Refrigerador", "weekly_any")                        # flexible: not on a day
    make_task("Pagar la luz", assigned_to_user_id=users["admin"])  # not Rosa's
    with get_db() as db:
        week = {(monday + timedelta(days=i)).strftime("%a"): [t.name for t in ts.tasks_due_on(
            db, monday + timedelta(days=i), users["housekeeper"])] for i in range(7)}
    assert week["Mon"] == ["Barrer"]
    assert week["Wed"] == ["Barrer", "Planchar"]
    assert week["Fri"] == ["Barrer", "Dentista"]
