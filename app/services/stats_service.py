"""
Stats for admins and managers: how much of the housekeeper's work gets
done, how it's rated, and which chores get skipped most.

What counts as "due": tasks with a fixed day (SPECIFIC_DATE_TYPES; a
flexible "any day this week" task has no day to miss), that are
unassigned or assigned to a housekeeper, on days that are over (not
today), from the day the task was created, and not on a day off.
Deleted tasks don't count: when a task was deleted isn't recorded.
"""
from dataclasses import dataclass
from datetime import date, timedelta, timezone

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import ROLE_HOUSEKEEPER, Task, TaskCheck, TaskLog, User
from app.services.day_off_service import days_off_between
from app.services.task_service import LOCAL_TZ, SPECIFIC_DATE_TYPES, _local_date_to_utc_bounds, is_task_due_today


@dataclass
class Week:
    start: date      # Monday
    done: int        # tasks done on their day
    due: int         # tasks that were due
    rating: float | None   # average stars of the week's reviews
    ratings: int     # how many reviews

    @property
    def percent(self) -> int | None:
        return round(100 * self.done / self.due) if self.due else None


@dataclass
class SkippedTask:
    name: str
    missed: int  # days it was due and not done
    due: int


def _local_date(utc_naive):
    return utc_naive.replace(tzinfo=timezone.utc).astimezone(LOCAL_TZ).date()


def _housekeeper_tasks(db: Session) -> list[Task]:
    housekeepers = {uid for (uid,) in db.query(User.id).filter(User.role == ROLE_HOUSEKEEPER)}
    return [
        t for t in db.query(Task).filter(Task.is_active.is_(True))
        if t.frequency_type in SPECIFIC_DATE_TYPES
        and (t.assigned_to_user_id is None or t.assigned_to_user_id in housekeepers)
    ]


def _due_and_done(db: Session, start: date, end: date) -> dict[date, list[tuple[Task, bool]]]:
    """For each day from start to end (both included): [(task due that day, done that day?)]."""
    tasks = _housekeeper_tasks(db)
    days_off = days_off_between(db, start, end)
    first, _ = _local_date_to_utc_bounds(start)
    _, last = _local_date_to_utc_bounds(end)
    done = {
        (log.task_id, _local_date(log.completed_at))
        for log in db.query(TaskLog.task_id, TaskLog.completed_at)
        .filter(TaskLog.completed_at >= first, TaskLog.completed_at <= last)
    }
    result = {}
    day = start
    while day <= end:
        if day not in days_off:
            result[day] = [
                (t, (t.id, day) in done) for t in tasks
                if (t.created_at is None or _local_date(t.created_at) <= day) and is_task_due_today(t, day)
            ]
        day += timedelta(days=1)
    return result


def weekly(db: Session, today: date, weeks: int = 8) -> list[Week]:
    """The last `weeks` weeks (Monday to Sunday), oldest first; the current one counts up to yesterday."""
    this_monday = today - timedelta(days=today.weekday())
    first_monday = this_monday - timedelta(weeks=weeks - 1)
    yesterday = today - timedelta(days=1)
    by_day = _due_and_done(db, first_monday, yesterday) if yesterday >= first_monday else {}

    ratings = {}
    for week_start, avg, count in (
        db.query(TaskCheck.day, func.avg(TaskCheck.rating), func.count(TaskCheck.rating))
        .filter(TaskCheck.day >= first_monday, TaskCheck.rating.isnot(None))
        .group_by(TaskCheck.day)
    ):
        monday = week_start - timedelta(days=week_start.weekday())
        total, n = ratings.get(monday, (0.0, 0))
        ratings[monday] = (total + float(avg) * count, n + count)

    result = []
    for i in range(weeks):
        monday = first_monday + timedelta(weeks=i)
        days = [by_day.get(monday + timedelta(days=d), []) for d in range(7)]
        due = sum(len(tasks) for tasks in days)
        done = sum(1 for tasks in days for _, was_done in tasks if was_done)
        total, n = ratings.get(monday, (0.0, 0))
        result.append(Week(monday, done, due, round(total / n, 1) if n else None, n))
    return result


def most_skipped(db: Session, today: date, days: int = 30, limit: int = 5) -> list[SkippedTask]:
    """The tasks left undone most often in the last `days` days (not counting today), worst first."""
    by_day = _due_and_done(db, today - timedelta(days=days), today - timedelta(days=1))
    counts: dict[int, SkippedTask] = {}
    for tasks in by_day.values():
        for task, was_done in tasks:
            entry = counts.setdefault(task.id, SkippedTask(task.name, 0, 0))
            entry.due += 1
            if not was_done:
                entry.missed += 1
    skipped = [s for s in counts.values() if s.missed]
    skipped.sort(key=lambda s: (-s.missed / s.due, -s.missed, s.name.lower()))
    return skipped[:limit]
