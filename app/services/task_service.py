"""
Task service — the "brain" of Module 1.

Key responsibilities:
  - Evaluating frequency rules to decide which tasks are due today.
  - Recording completions (with user attribution and timestamp).
  - Listing tasks that are still pending today.
"""
from datetime import datetime, date, time, timedelta, timezone
from sqlalchemy import func, or_
from sqlalchemy.orm import Session, joinedload

from app.models import Task, TaskLog

# Local timezone used both here (for determining "today") and in the UI (for display).
# All DB timestamps are stored as UTC-naive; we convert boundaries before comparing.
LOCAL_TZ = timezone(timedelta(hours=-6))

# Frequency types that target a specific date/day vs. flexible "any day this period" types.
SPECIFIC_DATE_TYPES = {"once", "daily", "weekly", "specific_days", "monthly"}
FLEXIBLE_TYPES = {"weekly_any", "monthly_any", "bimonthly_any", "every_x_days"}


# --- Helpers ---

def _local_date_to_utc_bounds(d: date) -> tuple[datetime, datetime]:
    """Convert a local calendar date to UTC-naive start/end for DB queries."""
    start = datetime.combine(d, time.min, tzinfo=LOCAL_TZ).astimezone(timezone.utc).replace(tzinfo=None)
    end = datetime.combine(d, time.max, tzinfo=LOCAL_TZ).astimezone(timezone.utc).replace(tzinfo=None)
    return start, end


def _today_bounds() -> tuple[datetime, datetime]:
    """Return UTC-naive start/end of the user's current local day."""
    return _local_date_to_utc_bounds(datetime.now(LOCAL_TZ).date())


def _period_bounds(ftype: str, today: date, config: dict | None = None) -> tuple[datetime, datetime]:
    """
    Return the UTC-naive completion window for a task based on its frequency type.

    Specific-date tasks only care about today; flexible tasks care about the
    whole week, month, two-month block, or X-day rolling window so a single
    completion hides the task for the rest of the period.
    """
    config = config or {}

    if ftype in SPECIFIC_DATE_TYPES:
        return _local_date_to_utc_bounds(today)

    if ftype == "weekly_any":
        week_start = today - timedelta(days=today.weekday())  # Monday
        week_end = week_start + timedelta(days=6)             # Sunday
        start, _ = _local_date_to_utc_bounds(week_start)
        _, end = _local_date_to_utc_bounds(week_end)
        return start, end

    if ftype == "monthly_any":
        month_start = today.replace(day=1)
        if today.month == 12:
            month_end = date(today.year + 1, 1, 1) - timedelta(days=1)
        else:
            month_end = date(today.year, today.month + 1, 1) - timedelta(days=1)
        start, _ = _local_date_to_utc_bounds(month_start)
        _, end = _local_date_to_utc_bounds(month_end)
        return start, end

    if ftype == "bimonthly_any":
        # Fixed two-month blocks: Jan-Feb, Mar-Apr, May-Jun, Jul-Aug, Sep-Oct, Nov-Dec
        block_start_month = ((today.month - 1) // 2) * 2 + 1
        block_end_month = block_start_month + 1
        period_start = date(today.year, block_start_month, 1)
        if block_end_month == 12:
            period_end = date(today.year, 12, 31)
        else:
            period_end = date(today.year, block_end_month + 1, 1) - timedelta(days=1)
        start, _ = _local_date_to_utc_bounds(period_start)
        _, end = _local_date_to_utc_bounds(period_end)
        return start, end

    if ftype == "every_x_days":
        # Task is hidden for X days after the last completion.
        # Window = [today - (X-1), today]: if any completion falls here, it's still done.
        x = max(config.get("days", 1), 1)
        period_start = today - timedelta(days=x - 1)
        start, _ = _local_date_to_utc_bounds(period_start)
        _, end = _local_date_to_utc_bounds(today)
        return start, end

    # Fallback: treat as today-only
    return _local_date_to_utc_bounds(today)


def _period_end_date(ftype: str, today: date, config: dict) -> date | None:
    """Last calendar day of the current period. Returns None for every_x_days (no fixed deadline)."""
    if ftype == "weekly_any":
        return today + timedelta(days=6 - today.weekday())  # Sunday of current week
    if ftype == "monthly_any":
        if today.month == 12:
            return date(today.year + 1, 1, 1) - timedelta(days=1)
        return date(today.year, today.month + 1, 1) - timedelta(days=1)
    if ftype == "bimonthly_any":
        block_start_month = ((today.month - 1) // 2) * 2 + 1
        block_end_month = block_start_month + 1
        if block_end_month == 12:
            return date(today.year, 12, 31)
        return date(today.year, block_end_month + 1, 1) - timedelta(days=1)
    return None


def _prev_period_utc_bounds(ftype: str, today: date) -> tuple[datetime, datetime] | None:
    """UTC-naive bounds for the period immediately before the current one. None for every_x_days."""
    if ftype == "weekly_any":
        week_start = today - timedelta(days=today.weekday())  # Monday of this week
        prev_end = week_start - timedelta(days=1)             # Sunday of last week
        prev_start = prev_end - timedelta(days=6)             # Monday of last week
        s, _ = _local_date_to_utc_bounds(prev_start)
        _, e = _local_date_to_utc_bounds(prev_end)
        return s, e
    if ftype == "monthly_any":
        first_of_month = today.replace(day=1)
        prev_end = first_of_month - timedelta(days=1)
        prev_start = prev_end.replace(day=1)
        s, _ = _local_date_to_utc_bounds(prev_start)
        _, e = _local_date_to_utc_bounds(prev_end)
        return s, e
    if ftype == "bimonthly_any":
        block_start_month = ((today.month - 1) // 2) * 2 + 1
        block_start = date(today.year, block_start_month, 1)
        prev_end = block_start - timedelta(days=1)
        prev_block_start_month = ((prev_end.month - 1) // 2) * 2 + 1
        prev_start = date(prev_end.year, prev_block_start_month, 1)
        s, _ = _local_date_to_utc_bounds(prev_start)
        _, e = _local_date_to_utc_bounds(prev_end)
        return s, e
    return None


def get_flexible_urgency(
    db: Session, tasks: list[Task], today: date
) -> dict[int, tuple[int | None, bool]]:
    """
    For a list of flexible pending tasks, return display metadata.
    Returns {task_id: (days_remaining, is_overdue)}.

    days_remaining: calendar days until the end of the current period.
                    For every_x_days: days left in the X-day window since the
                    task first appeared (0 when the window expires).
    is_overdue:     For period types: True when the previous period had no completion.
                    For every_x_days: True when pending for more than X days.
    """
    flexible = [t for t in tasks if t.frequency_type in FLEXIBLE_TYPES]
    if not flexible:
        return {}

    # Batch-fetch the latest completion for all every_x_days tasks in one query.
    x_ids = [t.id for t in flexible if t.frequency_type == "every_x_days"]
    last_completed: dict[int, datetime] = {}
    if x_ids:
        rows = (
            db.query(TaskLog.task_id, func.max(TaskLog.completed_at))
            .filter(TaskLog.task_id.in_(x_ids))
            .group_by(TaskLog.task_id)
            .all()
        )
        last_completed = {tid: ts for tid, ts in rows if ts is not None}

    # Batch-fetch previous-period completions for period-based flexible tasks in one query.
    prev_windows: dict[int, tuple[datetime, datetime]] = {}
    for t in flexible:
        if t.frequency_type == "every_x_days":
            continue
        prev_bounds = _prev_period_utc_bounds(t.frequency_type, today)
        if prev_bounds and t.created_at is not None and t.created_at <= prev_bounds[1]:
            prev_windows[t.id] = prev_bounds

    done_in_prev_ids: set[int] = set()
    if prev_windows:
        earliest = min(s for s, _ in prev_windows.values())
        latest = max(e for _, e in prev_windows.values())
        prev_logs = (
            db.query(TaskLog.task_id, TaskLog.completed_at)
            .filter(
                TaskLog.task_id.in_(prev_windows),
                TaskLog.completed_at >= earliest,
                TaskLog.completed_at <= latest,
            )
            .all()
        )
        for tid, completed_at in prev_logs:
            prev_start, prev_end = prev_windows[tid]
            if prev_start <= completed_at <= prev_end:
                done_in_prev_ids.add(tid)

    result: dict[int, tuple[int | None, bool]] = {}
    for task in flexible:
        ftype = task.frequency_type
        config = task.frequency_config or {}

        # ── every_x_days: rolling deadline based on last completion ──────────
        if ftype == "every_x_days":
            x = max(config.get("days", 1), 1)
            last_at = last_completed.get(task.id)
            if last_at is not None:
                # Convert stored UTC-naive datetime to local date, then advance by X days.
                last_local = last_at.replace(tzinfo=timezone.utc).astimezone(LOCAL_TZ)
                first_appeared = last_local.date() + timedelta(days=x)
            elif task.created_at:
                created_local = task.created_at.replace(tzinfo=timezone.utc).astimezone(LOCAL_TZ)
                first_appeared = created_local.date()
            else:
                first_appeared = today

            days_pending = max(0, (today - first_appeared).days)
            # User has X days from first appearance to complete the task.
            days_remaining = max(0, x - days_pending - 1)
            is_overdue = days_pending >= x
            result[task.id] = (days_remaining, is_overdue)
            continue

        # ── Period-based flexible types ───────────────────────────────────────
        end_date = _period_end_date(ftype, today, config)
        days_remaining = (end_date - today).days if end_date is not None else None
        is_overdue = task.id in prev_windows and task.id not in done_in_prev_ids
        result[task.id] = (days_remaining, is_overdue)

    return result


def is_task_due_today(task: Task, today: date | None = None) -> bool:
    """
    Decide whether a task should appear on today's list.

    Flexible types (weekly_any, monthly_any, bimonthly_any) always return True —
    the completion-period check in get_pending_tasks_today handles hiding them
    once they've been done within their window.
    """
    if today is None:
        today = datetime.now(LOCAL_TZ).date()

    if not task.is_active:
        return False

    ftype = task.frequency_type

    if ftype in FLEXIBLE_TYPES:
        return True

    config = task.frequency_config or {}

    if ftype == "once":
        target = config.get("date")
        if not target:
            return False
        return date.fromisoformat(target) == today

    if ftype == "daily":
        return True

    if ftype == "weekly":
        return today.weekday() == config.get("weekday")

    if ftype == "specific_days":
        return today.weekday() in config.get("weekdays", [])

    if ftype == "monthly":
        return today.day == config.get("day")

    return False  # Unknown frequency type — fail safe.


# --- Queries the UI will call ---

def _active_tasks(db: Session, for_user_id: int | None = None):
    """
    Active tasks; with `for_user_id`, only those that person should do:
    unassigned ones (anyone's) and those assigned to them.
    """
    q = db.query(Task).filter(Task.is_active.is_(True))
    if for_user_id is not None:
        q = q.filter(or_(Task.assigned_to_user_id.is_(None), Task.assigned_to_user_id == for_user_id))
    return q


def _latest_completions_in_period(
    db: Session, tasks: list[Task], today: date, *, load_user: bool = False
) -> dict[int, TaskLog]:
    """
    Most recent TaskLog within each task's active completion period, fetched in
    a single query instead of one query per task.
    """
    if not tasks:
        return {}
    bounds = {t.id: _period_bounds(t.frequency_type, today, t.frequency_config or {}) for t in tasks}
    earliest = min(start for start, _ in bounds.values())
    latest = max(end for _, end in bounds.values())

    q = (
        db.query(TaskLog)
        .filter(
            TaskLog.task_id.in_(bounds),
            TaskLog.completed_at >= earliest,
            TaskLog.completed_at <= latest,
        )
        .order_by(TaskLog.completed_at.desc())
    )
    if load_user:
        q = q.options(joinedload(TaskLog.user))

    latest_by_task: dict[int, TaskLog] = {}
    for log in q:
        if log.task_id in latest_by_task:
            continue
        period_start, period_end = bounds[log.task_id]
        if period_start <= log.completed_at <= period_end:
            latest_by_task[log.task_id] = log
    return latest_by_task


def get_tasks_for_today(
    db: Session,
    for_user_id: int | None = None,
    today: date | None = None,
    *,
    candidates: list[Task] | None = None,
    load_assignee: bool = False,
    load_user: bool = True,
) -> tuple[list[Task], list[tuple[Task, TaskLog]]]:
    """
    Split today's due tasks into (pending, completed) in two queries total.
    Both lists are ordered: specific-date tasks first, flexible tasks second.
    """
    today = today or datetime.now(LOCAL_TZ).date()
    if candidates is None:
        q = _active_tasks(db, for_user_id)
        if load_assignee:
            q = q.options(joinedload(Task.assigned_to))
        candidates = q.all()
    due_today = [t for t in candidates if is_task_due_today(t, today)]
    completions = _latest_completions_in_period(db, due_today, today, load_user=load_user)

    pending: list[Task] = []
    completed: list[tuple[Task, TaskLog]] = []
    for task in due_today:
        log = completions.get(task.id)
        if log is not None:
            completed.append((task, log))
        else:
            pending.append(task)

    pending.sort(key=lambda t: t.frequency_type in FLEXIBLE_TYPES)
    completed.sort(key=lambda pair: pair[0].frequency_type in FLEXIBLE_TYPES)
    return pending, completed


def get_pending_tasks_today(db: Session, for_user_id: int | None = None) -> list[Task]:
    """
    Return tasks that are due today and not yet completed within their period,
    ordered: specific-date tasks first, flexible tasks second. With
    `for_user_id`, only that person's (see _active_tasks).
    """
    pending, _ = get_tasks_for_today(db, for_user_id, load_user=False)
    return pending


def get_completed_tasks_for_today(db: Session, for_user_id: int | None = None) -> list[tuple[Task, TaskLog]]:
    """
    Return (Task, most-recent TaskLog) for every task that is due today but
    already completed within its own period. Ordered same as pending: specific
    date tasks first, flexible tasks after. With `for_user_id`, only that
    person's (see _active_tasks).
    """
    _, completed = get_tasks_for_today(db, for_user_id, load_user=True)
    return completed


def get_completions_on(
    db: Session, task_ids: list[int], day: date, *, load_user: bool = True
) -> dict[int, TaskLog]:
    """The most recent completion on a given local day for each task in `task_ids`."""
    if not task_ids:
        return {}
    start, end = _local_date_to_utc_bounds(day)
    q = (
        db.query(TaskLog)
        .filter(
            TaskLog.task_id.in_(task_ids),
            TaskLog.completed_at >= start,
            TaskLog.completed_at <= end,
        )
        .order_by(TaskLog.completed_at.desc())
    )
    if load_user:
        q = q.options(joinedload(TaskLog.user))
    by_task: dict[int, TaskLog] = {}
    for log in q:
        by_task.setdefault(log.task_id, log)
    return by_task


def get_completion_on(db: Session, task_id: int, day: date) -> TaskLog | None:
    """The most recent completion of a task on a given local day, or None."""
    start, end = _local_date_to_utc_bounds(day)
    return (
        db.query(TaskLog)
        .filter(
            TaskLog.task_id == task_id,
            TaskLog.completed_at >= start,
            TaskLog.completed_at <= end,
        )
        .order_by(TaskLog.completed_at.desc())
        .first()
    )


def undo_task_completion(db: Session, log_id: int) -> None:
    """Delete a completion log entry, returning the task to the pending list."""
    log = db.query(TaskLog).filter(TaskLog.id == log_id).first()
    if log:
        db.delete(log)


def complete_task(db: Session, task_id: int, user_id: int) -> TaskLog:
    """Record a completion. Returns the new TaskLog."""
    log = TaskLog(task_id=task_id, user_id=user_id, completed_at=datetime.utcnow())
    db.add(log)
    db.flush()  # Push to DB so log.id is populated, but don't commit yet
    return log


def remove_task(db: Session, task_id: int) -> None:
    """
    Soft-delete a task (sets is_active=False).

    Why soft-delete? If we hard-delete and the task has logs,
    the history disappears. Setting is_active=False keeps the
    audit trail intact while removing it from active views.
    """
    task = db.query(Task).filter(Task.id == task_id).first()
    if task:
        task.is_active = False


def create_task(
    db: Session,
    name: str,
    description: str,
    frequency_type: str,
    frequency_config: dict,
    assigned_to_user_id: int | None = None,
) -> Task:
    """Create a new task definition."""
    task = Task(
        name=name.strip(),
        description=description.strip(),
        frequency_type=frequency_type,
        frequency_config=frequency_config,
        assigned_to_user_id=assigned_to_user_id,
        is_active=True,
    )
    db.add(task)
    db.flush()
    return task


def update_task(
    db: Session,
    task_id: int,
    name: str,
    description: str,
    frequency_type: str,
    frequency_config: dict,
    assigned_to_user_id: int | None = None,
) -> Task:
    """Change a task. Its history (completions, reviews) is kept."""
    task = db.get(Task, task_id)
    if task is None or not task.is_active:
        raise ValueError("Tarea no encontrada")
    task.name = name.strip()
    task.description = description.strip()
    task.frequency_type = frequency_type
    task.frequency_config = frequency_config
    task.assigned_to_user_id = assigned_to_user_id
    return task


def tasks_due_on(db: Session, day: date, for_user_id: int | None = None) -> list[Task]:
    """Fixed-day tasks due on `day`, by name (the weekly view). See _active_tasks for `for_user_id`."""
    due = [t for t in _active_tasks(db, for_user_id)
           if t.frequency_type in SPECIFIC_DATE_TYPES and is_task_due_today(t, day)]
    return sorted(due, key=lambda t: t.name.lower())


def get_active_tasks(db: Session) -> list[Task]:
    """Every active task, by name (the admin's "Todas las tareas" page)."""
    return (
        db.query(Task)
        .options(joinedload(Task.assigned_to))
        .filter(Task.is_active.is_(True))
        .order_by(func.lower(Task.name))
        .all()
    )


# --- How a frequency reads in the app ---

FREQUENCY_LABELS = {
    "once": "Una vez",
    "daily": "Diario",
    "weekly": "Semanal",
    "specific_days": "Días específicos",
    "monthly": "Mensual",
    "weekly_any": "Semanal (libre)",
    "monthly_any": "Mensual (libre)",
    "bimonthly_any": "Bimestral (libre)",
    "every_x_days": "Cada X días",
}

WEEKDAY_SHORT = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]
WEEKDAY_NAMES = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MONTH_SHORT = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]


def frequency_label(frequency_type: str, config: dict | None, detailed: bool = False) -> str:
    """
    "Diario", "Cada 10 días", ... With `detailed`, also when exactly:
    "Semanal · lunes", "Lun · Mié · Vie", "Mensual · día 5", "Una vez · 20 ago".
    """
    config = config or {}
    if frequency_type == "every_x_days":
        return f"Cada {config.get('days', '?')} días"
    label = FREQUENCY_LABELS.get(frequency_type, frequency_type)
    if not detailed:
        return label
    try:
        if frequency_type == "weekly":
            return f"{label} · {WEEKDAY_NAMES[config['weekday']]}"
        if frequency_type == "specific_days":
            return " · ".join(WEEKDAY_SHORT[d] for d in sorted(config.get("weekdays", [])))
        if frequency_type == "monthly":
            return f"{label} · día {config['day']}"
        if frequency_type == "once":
            d = date.fromisoformat(config["date"])
            return f"{label} · {d.day} {MONTH_SHORT[d.month - 1]}"
    except (KeyError, IndexError, ValueError, TypeError):
        pass  # incomplete config: the plain label will do
    return label


def tasks_fingerprint(db: Session) -> tuple:
    """Changes whenever a task or a completion does (live updates, see app/live.py)."""
    tasks = tuple(tuple(row) for row in db.query(
        Task.id, Task.name, Task.description, Task.frequency_type, Task.frequency_config, Task.is_active,
        Task.assigned_to_user_id,
    ).order_by(Task.id))
    completions = tuple(db.query(func.count(TaskLog.id), func.max(TaskLog.id)).one())
    return tasks, completions
