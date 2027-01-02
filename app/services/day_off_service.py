"""
Days off — days the housekeeper doesn't work.

On a day off no checks are drawn (check_service.ensure_daily_checks), no
morning reminder is sent, and the day doesn't count as missed in the stats.
Admins and managers mark them on the "Días libres" page.
"""
from datetime import date

from sqlalchemy.orm import Session

from app.household_scope import household_id
from app.models import DayOff


def is_day_off(db: Session, day: date) -> bool:
    return db.get(DayOff, {"household_id": household_id(), "day": day}) is not None


def days_off_between(db: Session, start: date, end: date) -> set[date]:
    """The days off from `start` to `end`, both included."""
    rows = db.query(DayOff.day).filter(DayOff.day >= start, DayOff.day <= end)
    return {row.day for row in rows}


def all_days_off(db: Session) -> list[date]:
    return [row.day for row in db.query(DayOff.day).order_by(DayOff.day)]


def set_days_off(db: Session, days: set[date], user_id: int | None) -> tuple[int, int]:
    """
    Make `days` the complete set of days off (what the calendar shows).
    Returns (how many were added, how many removed).
    """
    current = set(all_days_off(db))
    for day in days - current:
        db.add(DayOff(day=day, created_by_user_id=user_id))
    removed = current - days
    if removed:
        db.query(DayOff).filter(DayOff.day.in_(removed)).delete(synchronize_session=False)
    return len(days - current), len(removed)
