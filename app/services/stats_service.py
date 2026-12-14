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


def _summarize_weeks(
    first_monday: date,
    weeks: int,
    by_day: dict[date, list[tuple[Task, bool]]],
    rating_rows: list[tuple[date, float, int]],
) -> list[Week]:
    ratings: dict[date, tuple[float, int]] = {}
    for day, avg, count in rating_rows:
        if day < first_monday:
            continue
        monday = day - timedelta(days=day.weekday())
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


def _summarize_skipped(
    by_day: dict[date, list[tuple[Task, bool]]], start: date, limit: int
) -> list[SkippedTask]:
    counts: dict[int, SkippedTask] = {}
    for day, tasks in by_day.items():
        if day < start:
            continue
        for task, was_done in tasks:
            entry = counts.setdefault(task.id, SkippedTask(task.name, 0, 0))
            entry.due += 1
            if not was_done:
                entry.missed += 1
    skipped = [s for s in counts.values() if s.missed]
    skipped.sort(key=lambda s: (-s.missed / s.due, -s.missed, s.name.lower()))
    return skipped[:limit]


def summary(
    db: Session, today: date, weeks: int = 8, skipped_days: int = 30, skipped_limit: int = 5
) -> tuple[list[Week], list[SkippedTask], float | None, int]:
    """
    Everything the Estadísticas page needs, querying tasks/logs/days-off/ratings
    once instead of repeating the same window for weekly(), most_skipped(), and
    the 30-day average rating.
    """
    this_monday = today - timedelta(days=today.weekday())
    first_monday = this_monday - timedelta(weeks=weeks - 1)
    skipped_start = today - timedelta(days=skipped_days)
    avg_start = today - timedelta(days=29)
    yesterday = today - timedelta(days=1)

    earliest_day = min(first_monday, skipped_start)
    by_day = _due_and_done(db, earliest_day, yesterday) if yesterday >= earliest_day else {}

    rating_rows = (
        db.query(TaskCheck.day, func.avg(TaskCheck.rating), func.count(TaskCheck.rating))
        .filter(TaskCheck.day >= min(first_monday, avg_start), TaskCheck.rating.isnot(None))
        .group_by(TaskCheck.day)
        .all()
    )

    week_list = _summarize_weeks(first_monday, weeks, by_day, rating_rows)
    skipped = _summarize_skipped(by_day, skipped_start, skipped_limit)

    total_score = sum(float(avg) * count for day, avg, count in rating_rows if day >= avg_start)
    rated_count = sum(count for day, _, count in rating_rows if day >= avg_start)
    avg_rating = (total_score / rated_count) if rated_count else None
    return week_list, skipped, avg_rating, rated_count


def weekly(db: Session, today: date, weeks: int = 8) -> list[Week]:
    """The last `weeks` weeks (Monday to Sunday), oldest first; the current one counts up to yesterday."""
    this_monday = today - timedelta(days=today.weekday())
    first_monday = this_monday - timedelta(weeks=weeks - 1)
    yesterday = today - timedelta(days=1)
    by_day = _due_and_done(db, first_monday, yesterday) if yesterday >= first_monday else {}

    rating_rows = (
        db.query(TaskCheck.day, func.avg(TaskCheck.rating), func.count(TaskCheck.rating))
        .filter(TaskCheck.day >= first_monday, TaskCheck.rating.isnot(None))
        .group_by(TaskCheck.day)
        .all()
    )
    return _summarize_weeks(first_monday, weeks, by_day, rating_rows)


def most_skipped(db: Session, today: date, days: int = 30, limit: int = 5) -> list[SkippedTask]:
    """The tasks left undone most often in the last `days` days (not counting today), worst first."""
    start = today - timedelta(days=days)
    by_day = _due_and_done(db, start, today - timedelta(days=1))
    return _summarize_skipped(by_day, start, limit)
