"""
Check service — the daily quality checks of the housekeeper's work.

How it works:
  1. The first time a housekeeper opens the app each day, tasks scheduled
     for that day are drawn at random (`ensure_daily_checks`):
       - PHOTO_CHECKS_PER_DAY "photo" checks: the housekeeper completes
         these by taking a photo that proves the work was done.
       - INSPECTIONS_PER_DAY "inspection" checks: a manager inspects these
         in person and takes a photo. The housekeeper doesn't know which
         tasks they are until they have been rated.
     Drawing on the housekeeper's first visit means nothing is drawn on
     days she doesn't work, or while no housekeeper account exists.
  2. A manager rates every check from 1 to 5 stars, with an optional
     comment (`review_check`).
  3. The housekeeper reads the ratings and comments (`get_feedback`).

Checks nobody rated are deleted PENDING_KEEP_DAYS after their day, with
their photos (`purge_stale_checks`); an admin can also delete one sooner
(`delete_check`). Rated checks are kept: they're the housekeeper's history.

Only tasks with a fixed day (SPECIFIC_DATE_TYPES: daily, weekly, ...) are
drawn: a flexible "any day this month" task might not be planned for today.
"""
import logging
import random
from datetime import date, datetime, timedelta

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.household_scope import ALL_HOUSEHOLDS, household_id
from app.models import ROLE_HOUSEKEEPER, Task, TaskCheck, CheckDraw, User
from app.services.day_off_service import is_day_off
from app.services.photo_service import save_photo, delete_photo
from app.services.task_service import (
    LOCAL_TZ,
    SPECIFIC_DATE_TYPES,
    is_task_due_today,
    complete_task,
    get_completion_on,
    get_completions_on,
)

KIND_PHOTO = "photo"
KIND_INSPECTION = "inspection"

PHOTO_CHECKS_PER_DAY = 2
INSPECTIONS_PER_DAY = 2

# Unrated checks are deleted this many days after their day: a check from
# Monday can still be rated on Tuesday and Wednesday, and is gone on Thursday.
PENDING_KEEP_DAYS = 2

MIN_RATING, MAX_RATING = 1, 5

log = logging.getLogger("household.checks")


def local_today() -> date:
    return datetime.now(LOCAL_TZ).date()


# --- The daily draw ---

def ensure_daily_checks(day: date | None = None) -> None:
    """
    Draw the day's checks if that hasn't happened yet. Safe to call on
    every page load: once a day has been drawn, it does nothing, even if
    an admin deleted that day's checks afterwards (see CheckDraw).

    Unlike the other functions here it opens its own DB session, because
    it must be able to roll back on its own: if another process (e.g. the
    MCP server) draws the same day at the same moment, our insert hits the
    unique constraints on CheckDraw and TaskCheck and we keep their draw.
    """
    day = day or local_today()
    try:
        with get_db() as db:
            if db.get(CheckDraw, {"household_id": household_id(), "day": day}) is not None:
                return
            if db.query(TaskCheck.id).filter(TaskCheck.day == day).first():
                # Drawn before check_draws existed: just record it.
                db.add(CheckDraw(day=day))
                return
            if is_day_off(db, day):
                return  # the housekeeper's day off: nothing to check
            checks = _draw(db, day)
            if checks:  # nothing to draw yet: try again on the next visit
                db.add(CheckDraw(day=day))
                db.add_all(checks)
    except IntegrityError:
        pass  # someone else drew this day first


def _draw(db: Session, day: date) -> list[TaskCheck]:
    # Only the housekeepers' work is checked: tasks assigned to an admin or
    # a manager (e.g. "pay the electricity bill") are never drawn.
    housekeepers = {uid for (uid,) in db.query(User.id).filter(User.role == ROLE_HOUSEKEEPER)}
    candidates = [
        t for t in db.query(Task).filter(Task.is_active.is_(True)).all()
        if t.frequency_type in SPECIFIC_DATE_TYPES and is_task_due_today(t, day)
        and (t.assigned_to_user_id is None or t.assigned_to_user_id in housekeepers)
    ]
    random.shuffle(candidates)

    # A task someone already completed today can't get a "before it's done"
    # photo anymore, but it can still be inspected.
    done_ids = get_completions_on(db, [t.id for t in candidates], day, load_user=False)
    not_done = [t for t in candidates if t.id not in done_ids]
    photo_tasks = not_done[:PHOTO_CHECKS_PER_DAY]
    inspection_tasks = [t for t in candidates if t not in photo_tasks][:INSPECTIONS_PER_DAY]

    return (
        [TaskCheck(day=day, kind=KIND_PHOTO, slot=i, task_id=t.id)
         for i, t in enumerate(photo_tasks, start=1)]
        + [TaskCheck(day=day, kind=KIND_INSPECTION, slot=i, task_id=t.id)
           for i, t in enumerate(inspection_tasks, start=1)]
    )


# --- Reading checks ---

def get_checks(db: Session, day: date, kind: str | None = None) -> list[TaskCheck]:
    q = (
        db.query(TaskCheck)
        .options(
            joinedload(TaskCheck.task),
            joinedload(TaskCheck.photo_by),
            joinedload(TaskCheck.reviewed_by),
        )
        .filter(TaskCheck.day == day)
    )
    if kind is not None:
        q = q.filter(TaskCheck.kind == kind)
    return q.order_by(TaskCheck.slot).all()


def task_needs_photo(db: Session, task_id: int, day: date) -> bool:
    """True if the task is one of the day's photo checks and has no photo yet."""
    return db.query(TaskCheck.id).filter(
        TaskCheck.day == day,
        TaskCheck.kind == KIND_PHOTO,
        TaskCheck.task_id == task_id,
        TaskCheck.photo_path.is_(None),
    ).first() is not None


def can_review(check: TaskCheck, today: date) -> bool:
    """
    Whether a manager can rate this check now.

    Inspections need the manager's photo first. A photo check can be rated
    once its photo arrives, or from the next day on without one (so the
    manager can say the task wasn't done).
    """
    if check.kind == KIND_INSPECTION:
        return check.photo_path is not None
    return check.photo_path is not None or check.day < today


# --- Photos ---

def submit_photo(check_id: int, user_id: int, image_bytes: bytes) -> None:
    """
    Save a photo for a check: the housekeeper's proof (photo checks) or the
    manager's inspection photo. Opens its own DB sessions.

    Blocking (see photo_service.save_photo): call it via
    `run.io_bound(in_this_household(submit_photo), ...)`.
    """
    with get_db() as db:
        check = db.get(TaskCheck, check_id)
        if check is None:
            raise ValueError("Revisión no encontrada")
        day, kind = check.day, check.kind

    photo_path = save_photo(image_bytes, day, check_id)
    try:
        with get_db() as db:
            if kind == KIND_PHOTO:
                old_path = record_proof_photo(db, check_id, user_id, photo_path)
            else:
                old_path = record_inspection_photo(db, check_id, user_id, photo_path)
    except Exception:
        delete_photo(photo_path)  # not recorded: don't leave the file behind
        raise
    delete_photo(old_path)


def record_proof_photo(db: Session, check_id: int, user_id: int, photo_path: str) -> str | None:
    """
    Attach the housekeeper's proof photo to a photo check and mark the
    task as completed (if it isn't already). Only today's checks accept a
    proof. Returns the replaced photo's path (to delete), if any.
    """
    check = _get_check(db, check_id, KIND_PHOTO)
    if check.day != local_today():
        raise ValueError("Solo se puede enviar la foto el mismo día")
    if check.rating is not None:
        raise ValueError("Esta tarea ya fue evaluada")
    old_path = _set_photo(check, user_id, photo_path)
    if get_completion_on(db, check.task_id, check.day) is None:
        complete_task(db, check.task_id, user_id)
    return old_path


def record_inspection_photo(db: Session, check_id: int, user_id: int, photo_path: str) -> str | None:
    """Attach the manager's inspection photo. Returns the replaced photo's path, if any."""
    check = _get_check(db, check_id, KIND_INSPECTION)
    return _set_photo(check, user_id, photo_path)


def undo_proof(db: Session, check_id: int) -> str | None:
    """
    Take back a proof photo that hasn't been rated yet: the photo is
    removed and the task goes back to pending. Returns the photo's path
    (to delete).
    """
    check = _get_check(db, check_id, KIND_PHOTO)
    if check.rating is not None:
        raise ValueError("Esta tarea ya fue evaluada")
    log = get_completion_on(db, check.task_id, check.day)
    if log is not None:
        db.delete(log)
    old_path = check.photo_path
    check.photo_path = None
    check.photo_by_user_id = None
    check.photo_at = None
    return old_path


def _set_photo(check: TaskCheck, user_id: int, photo_path: str) -> str | None:
    old_path = check.photo_path
    check.photo_path = photo_path
    check.photo_by_user_id = user_id
    check.photo_at = datetime.utcnow()
    return old_path


def _get_check(db: Session, check_id: int, kind: str) -> TaskCheck:
    check = db.get(TaskCheck, check_id)
    if check is None or check.kind != kind:
        raise ValueError("Revisión no encontrada")
    return check


# --- Reviews ---

def review_check(db: Session, check_id: int, reviewer_id: int, rating: int, comment: str) -> None:
    """Save (or replace) a manager's rating and comment."""
    check = db.get(TaskCheck, check_id)
    if check is None:
        raise ValueError("Revisión no encontrada")
    if not can_review(check, local_today()):
        raise ValueError("Primero se necesita la foto")
    if not (rating and MIN_RATING <= int(rating) <= MAX_RATING):
        raise ValueError(f"Elige de {MIN_RATING} a {MAX_RATING} estrellas")
    check.rating = int(rating)
    check.comment = (comment or "").strip()
    check.reviewed_by_user_id = reviewer_id
    check.reviewed_at = datetime.utcnow()
    check.seen_at = None  # new or edited: the housekeeper should read it


def _pending_filter(today: date):
    """SQL condition for checks that wait on a manager (see pending_review_*)."""
    return (
        # Older ones are about to be deleted (purge_stale_checks).
        (TaskCheck.day >= today - timedelta(days=PENDING_KEEP_DAYS))
        & TaskCheck.rating.is_(None)
        & (
            # Today's inspections, still to be done.
            ((TaskCheck.kind == KIND_INSPECTION) & (TaskCheck.day == today))
            # Inspections from earlier days that were photographed but not rated.
            | ((TaskCheck.kind == KIND_INSPECTION) & TaskCheck.photo_path.isnot(None))
            # Photo checks with a photo, or from earlier days (photo or not).
            | ((TaskCheck.kind == KIND_PHOTO)
               & (TaskCheck.photo_path.isnot(None) | (TaskCheck.day < today)))
        )
    )


def pending_review_count(db: Session, today: date) -> int:
    """How many checks wait on a manager: shown as a badge on 'Revisión'."""
    return db.query(func.count(TaskCheck.id)).filter(_pending_filter(today)).scalar()


def pending_review_days(db: Session, today: date) -> list[date]:
    """Earlier days that still have checks waiting on a manager, oldest first."""
    rows = (
        db.query(TaskCheck.day)
        .filter(_pending_filter(today), TaskCheck.day < today)
        .distinct()
        .order_by(TaskCheck.day)
        .all()
    )
    return [row[0] for row in rows]


def average_rating(db: Session, since: date) -> tuple[float | None, int]:
    """(average stars, number of ratings) for checks since a day."""
    avg, count = (
        db.query(func.avg(TaskCheck.rating), func.count(TaskCheck.rating))
        .filter(TaskCheck.day >= since, TaskCheck.rating.isnot(None))
        .one()
    )
    return (float(avg) if avg is not None else None), count


# --- Deleting checks ---

def delete_check(db: Session, check_id: int) -> str | None:
    """
    Delete a check nobody has rated yet (an admin's "Eliminar" on the
    Revisión page). If the housekeeper already completed the task, it stays
    completed. Returns the check's photo path (to delete), if any.
    """
    check = db.get(TaskCheck, check_id)
    if check is None:
        raise ValueError("Revisión no encontrada")
    if check.rating is not None:
        raise ValueError("Esta revisión ya fue evaluada")
    photo_path = check.photo_path
    db.delete(check)
    return photo_path


def delete_unrated_checks_of_task(db: Session, task_id: int) -> list[str]:
    """
    When a task is deleted: its checks nobody rated go too (rated ones stay
    in the history). Returns their photo paths (to delete).
    """
    checks = db.query(TaskCheck).filter(TaskCheck.task_id == task_id, TaskCheck.rating.is_(None)).all()
    photo_paths = [c.photo_path for c in checks if c.photo_path]
    for check in checks:
        db.delete(check)
    return photo_paths


def purge_stale_checks(today: date | None = None) -> int:
    """
    Delete the checks nobody rated within PENDING_KEEP_DAYS after their day,
    with their photos, in every household. Returns how many were deleted.
    Opens its own DB session.
    """
    today = today or local_today()
    with get_db(ALL_HOUSEHOLDS) as db:
        stale = db.query(TaskCheck).filter(
            TaskCheck.rating.is_(None),
            TaskCheck.day < today - timedelta(days=PENDING_KEEP_DAYS),
        ).all()
        photo_paths = [check.photo_path for check in stale]
        for check in stale:
            db.delete(check)
    # Only once the deletion is committed: a failed commit keeps the photos.
    for path in photo_paths:
        delete_photo(path)
    if stale:
        log.info("Deleted %d check(s) not rated within %d days", len(stale), PENDING_KEEP_DAYS)
    return len(stale)


# --- The housekeeper's feedback ---

def get_feedback(db: Session, since: date) -> list[TaskCheck]:
    """Rated checks (both kinds) since a day, most recently rated first."""
    return (
        db.query(TaskCheck)
        .options(joinedload(TaskCheck.task), joinedload(TaskCheck.reviewed_by))
        .filter(TaskCheck.day >= since, TaskCheck.rating.isnot(None))
        .order_by(TaskCheck.reviewed_at.desc())
        .all()
    )


def unseen_feedback_count(db: Session) -> int:
    """Ratings the housekeeper hasn't opened yet: shown as a badge on 'Evaluaciones'."""
    return db.query(func.count(TaskCheck.id)).filter(
        TaskCheck.rating.isnot(None), TaskCheck.seen_at.is_(None)
    ).scalar()


def mark_feedback_seen(db: Session, check_ids: list[int]) -> None:
    if check_ids:
        db.query(TaskCheck).filter(
            TaskCheck.id.in_(check_ids), TaskCheck.seen_at.is_(None)
        ).update({TaskCheck.seen_at: datetime.utcnow()}, synchronize_session=False)


# --- Live updates (see app/live.py) ---

def checks_fingerprint(db: Session, day: date) -> tuple:
    """Changes whenever one of the day's checks does: a photo, a rating, a deletion."""
    return tuple(tuple(row) for row in db.query(
        TaskCheck.id, TaskCheck.photo_path, TaskCheck.rating, TaskCheck.comment, TaskCheck.reviewed_at,
    ).filter(TaskCheck.day == day).order_by(TaskCheck.id))


def feedback_fingerprint(db: Session, since: date) -> tuple:
    """Changes whenever a rating since that day does."""
    return tuple(tuple(row) for row in db.query(
        TaskCheck.id, TaskCheck.rating, TaskCheck.comment, TaskCheck.reviewed_at,
    ).filter(TaskCheck.day >= since, TaskCheck.rating.isnot(None)).order_by(TaskCheck.id))
