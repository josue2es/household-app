"""Days off: the housekeeper's days without checks."""
from datetime import timedelta

from app.database import get_db
from app.models import DEFAULT_HOUSEHOLD_ID, CheckDraw, TaskCheck
from app.services import check_service as cs
from app.services import day_off_service as ds
from factories import local_today, make_task


def test_no_checks_are_drawn_on_a_day_off(users):
    today = local_today()
    for i in range(6):
        make_task(f"Tarea {i}")
    with get_db() as db:
        ds.set_days_off(db, {today}, users["manager"])
    cs.ensure_daily_checks(today)
    with get_db() as db:
        assert db.query(TaskCheck).count() == 0
        assert db.get(CheckDraw, {"household_id": DEFAULT_HOUSEHOLD_ID, "day": today}) is None  # if the day off is removed, the draw still happens

    with get_db() as db:
        ds.set_days_off(db, set(), users["manager"])
    cs.ensure_daily_checks(today)
    with get_db() as db:
        assert db.query(TaskCheck).count() == 4


def test_the_calendar_sets_the_whole_list(users):
    today = local_today()
    a, b, c = today, today + timedelta(days=1), today + timedelta(days=2)
    with get_db() as db:
        assert ds.set_days_off(db, {a, b}, users["admin"]) == (2, 0)
    with get_db() as db:
        assert ds.set_days_off(db, {b, c}, users["admin"]) == (1, 1)
    with get_db() as db:
        assert ds.all_days_off(db) == [b, c]
        assert ds.is_day_off(db, c) and not ds.is_day_off(db, a)
        assert ds.days_off_between(db, a, b) == {b}
