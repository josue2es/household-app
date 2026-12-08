"""The numbers on the stats page."""
from datetime import timedelta

from app.database import get_db
from app.models import TaskCheck, TaskLog
from app.services import stats_service as st
from app.services.day_off_service import set_days_off
from factories import local_today, make_task, utc_naive_at_local_noon


def done_on(task_id, day, user_id):
    with get_db() as db:
        db.add(TaskLog(task_id=task_id, user_id=user_id, completed_at=utc_naive_at_local_noon(day)))


def test_only_the_housekeepers_fixed_day_tasks_count(users):
    today = local_today()
    barrer = make_task("Barrer")
    make_task("Refrigerador", "weekly_any")                         # flexible: no day to miss
    make_task("Pagar la luz", assigned_to_user_id=users["admin"])   # not the housekeeper's
    for ago in (1, 2, 4):
        done_on(barrer, today - timedelta(days=ago), users["housekeeper"])
    with get_db() as db:
        skipped = st.most_skipped(db, today, days=7)
    assert [(s.name, s.missed, s.due) for s in skipped] == [("Barrer", 4, 7)]


def test_days_off_and_new_tasks_are_not_missed(users):
    today = local_today()
    barrer = make_task("Barrer")
    make_task("Nueva", created_days_ago=0)  # created today: nothing due yet
    with get_db() as db:
        set_days_off(db, {today - timedelta(days=1), today - timedelta(days=2)}, users["admin"])
    done_on(barrer, today - timedelta(days=3), users["housekeeper"])
    with get_db() as db:
        skipped = st.most_skipped(db, today, days=3)
    assert skipped == []  # the only working day was done


def test_weeks(users):
    today = local_today()
    barrer = make_task("Barrer")
    this_monday = today - timedelta(days=today.weekday())
    last_week = [this_monday - timedelta(days=7 - d) for d in range(7)]
    for day in last_week[:5]:  # done Monday to Friday
        done_on(barrer, day, users["housekeeper"])
    with get_db() as db:
        db.add_all([
            TaskCheck(day=last_week[0], kind="photo", slot=1, task_id=barrer, rating=4),
            TaskCheck(day=last_week[1], kind="photo", slot=1, task_id=barrer, rating=5),
        ])
    with get_db() as db:
        weeks = st.weekly(db, today, weeks=2)
    previous, current = weeks
    assert previous.start == last_week[0]
    assert (previous.done, previous.due, previous.percent) == (5, 7, 71)
    assert (previous.rating, previous.ratings) == (4.5, 2)
    assert current.start == this_monday
    assert current.due == today.weekday()  # up to yesterday
    assert current.rating is None
