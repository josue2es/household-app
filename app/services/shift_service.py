"""
Work shifts — when the housekeeper arrives and leaves, and the hours worked.

- The housekeeper clocks in and out on Tareas (or on their hours page).
  Several shifts a day are fine (a long lunch out of the house).
- Admins and managers see everyone's shifts, and correct them: a forgotten
  exit, a wrong time, a day without the phone. A corrected shift says who
  corrected it, also to the housekeeper, who can't change past times.
- A shift belongs to the day it started, in the household's time (LOCAL_TZ),
  even if it ends after midnight.
- An entry without an exit after MAX_SHIFT is taken as a forgotten exit: it
  doesn't stop the next entry, and counts no hours until someone corrects it.

Times are kept to the minute, so the hours shown always add up.
"""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.models import ROLE_HOUSEKEEPER, User, WorkShift
from app.services.task_service import LOCAL_TZ

# Longer than any real shift: past it, the exit was forgotten (or a time is mistyped)
MAX_SHIFT = timedelta(hours=16)

# How far back the forgotten exits are listed
MISSING_EXIT_DAYS = 60


@dataclass(frozen=True)
class Shift:
    """A shift as the pages show it, in local time."""
    id: int
    user_id: int
    start: datetime
    end: datetime | None
    missing_exit: bool        # no exit, and it's too late for it to be still going
    corrected_by: str | None  # who corrected or added it ("" if that person was deleted)

    @property
    def day(self) -> date:
        return self.start.date()

    @property
    def ongoing(self) -> bool:
        return self.end is None and not self.missing_exit

    @property
    def minutes(self) -> int:
        """Time worked; 0 until there is an exit."""
        return int((self.end - self.start).total_seconds()) // 60 if self.end else 0


@dataclass(frozen=True)
class PersonWeek:
    user_id: int
    name: str
    color: str
    active: bool          # still a housekeeper with an account: shifts can be added
    shifts: list[Shift]   # oldest first

    @property
    def minutes(self) -> int:
        return sum(s.minutes for s in self.shifts)


# ---------- Time ----------

def _now() -> datetime:
    """The current minute, in UTC without a zone, as the database keeps it."""
    return datetime.now(timezone.utc).replace(second=0, microsecond=0, tzinfo=None)


def _local(utc_naive: datetime) -> datetime:
    return utc_naive.replace(tzinfo=timezone.utc).astimezone(LOCAL_TZ)


def _utc(local: datetime) -> datetime:
    return local.replace(tzinfo=LOCAL_TZ).astimezone(timezone.utc).replace(tzinfo=None)


def week_start(day: date) -> date:
    """That week's Monday."""
    return day - timedelta(days=day.weekday())


def hours_text(minutes: int) -> str:
    """'8 h 5 min', '8 h' or '45 min'."""
    hours, rest = divmod(minutes, 60)
    if not hours:
        return f"{rest} min"
    return f"{hours} h {rest} min" if rest else f"{hours} h"


# ---------- Clocking in and out ----------

def _current_row(db: Session, user_id: int, now: datetime | None = None) -> WorkShift | None:
    return (db.query(WorkShift)
            .filter(WorkShift.user_id == user_id, WorkShift.ended_at.is_(None),
                    WorkShift.started_at >= (now or _now()) - MAX_SHIFT)
            .order_by(WorkShift.started_at.desc()).first())


def clock_in(db: Session, user_id: int) -> Shift:
    now = _now()
    if _current_row(db, user_id, now):
        raise ValueError("Tu entrada ya está registrada")
    if _overlapping(db, user_id, now, None):
        raise ValueError("Ya hay un turno anotado a esta hora")
    row = WorkShift(user_id=user_id, started_at=now)
    db.add(row)
    db.flush()
    return _shift(row, None, now)


def clock_out(db: Session, user_id: int) -> Shift:
    now = _now()
    row = _current_row(db, user_id, now)
    if row is None:
        raise ValueError("No hay una entrada registrada")
    row.ended_at = max(now, row.started_at)
    db.flush()
    return _shift(row, None, now)


def undo_clock_in(db: Session, user_id: int, shift_id: int) -> None:
    """Take back an entry tapped by mistake, while it's still the current one."""
    row = _current_row(db, user_id)
    if row is None or row.id != shift_id or row.corrected_at:
        raise ValueError("Esta entrada ya no se puede deshacer")
    db.delete(row)


def undo_clock_out(db: Session, user_id: int, shift_id: int) -> None:
    """Take back an exit tapped by mistake: the shift goes on."""
    row = db.get(WorkShift, shift_id)
    last = (db.query(WorkShift.id).filter(WorkShift.user_id == user_id)
            .order_by(WorkShift.started_at.desc(), WorkShift.id.desc()).first())
    if row is None or last is None or last.id != shift_id or row.corrected_at:
        raise ValueError("Esta salida ya no se puede deshacer")
    row.ended_at = None


# ---------- Corrections (admins and managers; the pages check the role) ----------

def save_shift(db: Session, by: int, user_id: int, day: str, start: str, end: str = "",
               shift_id: int | None = None) -> WorkShift:
    """
    Correct a shift, or add one (shift_id None). day "2026-12-28", times
    "08:00"; an exit earlier than the entry is on the next day. The exit can
    be empty only while the person may still be working.
    """
    now = _now()
    if shift_id is None:
        person = db.get(User, user_id)
        if person is None or person.role != ROLE_HOUSEKEEPER or not person.is_active:
            raise ValueError("Solo se anotan turnos de una ama de llaves con cuenta activa")
        row = WorkShift(user_id=user_id)
    else:
        row = db.get(WorkShift, shift_id)
        if row is None or row.user_id != user_id:
            raise ValueError("Ese turno ya no existe")

    try:
        on = date.fromisoformat((day or "").strip())
        starts = datetime.combine(on, time.fromisoformat((start or "").strip()))
    except ValueError:
        raise ValueError("Escribe el día y la hora de entrada") from None
    ends = None
    if (end or "").strip():
        try:
            ends = datetime.combine(on, time.fromisoformat(end.strip()))
        except ValueError:
            raise ValueError("Escribe bien la hora de salida") from None
        if ends == starts:
            raise ValueError("La entrada y la salida son a la misma hora")
        if ends < starts:
            ends += timedelta(days=1)
        if ends - starts > MAX_SHIFT:
            raise ValueError(f"Son más de {MAX_SHIFT.seconds // 3600} horas seguidas: revisa la entrada y la salida")

    started_at, ended_at = _utc(starts), _utc(ends) if ends else None
    if (ended_at or started_at) > now:
        raise ValueError("Esa hora todavía no llega")
    if ended_at is None and started_at < now - MAX_SHIFT:
        raise ValueError("Falta la hora de salida")
    if _overlapping(db, user_id, started_at, ended_at, except_id=shift_id):
        raise ValueError("Se cruza con otro turno de ese día")

    row.started_at, row.ended_at = started_at, ended_at
    row.corrected_by_user_id, row.corrected_at = by, datetime.utcnow()
    db.add(row)
    db.flush()
    return row


def delete_shift(db: Session, shift_id: int) -> None:
    row = db.get(WorkShift, shift_id)
    if row is None:
        raise ValueError("Ese turno ya no existe")
    db.delete(row)


def _overlapping(db: Session, user_id: int, start: datetime, end: datetime | None,
                 except_id: int | None = None) -> bool:
    """
    Whether another of their shifts shares time with this one. A shift that
    is still going has no end yet; one with a forgotten exit only counts as
    the moment it started.
    """
    going_since = _now() - MAX_SHIFT
    others = db.query(WorkShift).filter(
        WorkShift.user_id == user_id,
        or_(WorkShift.ended_at.is_(None), WorkShift.ended_at > start),
    )
    if except_id is not None:
        others = others.filter(WorkShift.id != except_id)
    if end is not None:
        others = others.filter(WorkShift.started_at < end)
    return any(o.ended_at is not None or o.started_at >= going_since or o.started_at >= start for o in others)


# ---------- Reading ----------

def _shift(row: WorkShift, corrected_by: str | None, now: datetime) -> Shift:
    return Shift(
        id=row.id, user_id=row.user_id, start=_local(row.started_at),
        end=_local(row.ended_at) if row.ended_at else None,
        missing_exit=row.ended_at is None and row.started_at < now - MAX_SHIFT,
        corrected_by=(corrected_by or "") if row.corrected_at else None,
    )


def _shifts(db: Session, *conditions) -> list[Shift]:
    now = _now()
    rows = (db.query(WorkShift, User.name)
            .outerjoin(User, User.id == WorkShift.corrected_by_user_id)
            .filter(*conditions).order_by(WorkShift.started_at, WorkShift.id))
    return [_shift(row, name, now) for row, name in rows]


def shifts_between(db: Session, first: date, last: date, user_id: int | None = None) -> list[Shift]:
    """The shifts that started from `first` to `last`, both included; of one person or of everyone."""
    conditions = [WorkShift.started_at >= _utc(datetime.combine(first, time())),
                  WorkShift.started_at < _utc(datetime.combine(last + timedelta(days=1), time()))]
    if user_id is not None:
        conditions.append(WorkShift.user_id == user_id)
    return _shifts(db, *conditions)


def current_shift(db: Session, user_id: int) -> Shift | None:
    """The shift they're working now, if any (it may have started yesterday)."""
    now = _now()
    row = _current_row(db, user_id, now)
    return _shift(row, None, now) if row else None


def missing_exits(db: Session, user_id: int | None = None) -> list[Shift]:
    """Entries of the last MISSING_EXIT_DAYS whose exit was forgotten, oldest first."""
    now = _now()
    conditions = [WorkShift.ended_at.is_(None), WorkShift.started_at < now - MAX_SHIFT,
                  WorkShift.started_at >= now - timedelta(days=MISSING_EXIT_DAYS)]
    if user_id is not None:
        conditions.append(WorkShift.user_id == user_id)
    return _shifts(db, *conditions)


def housekeepers(db: Session) -> list[User]:
    return (db.query(User).filter(User.role == ROLE_HOUSEKEEPER, User.is_active.is_(True), User.has_login.is_(True))
            .order_by(User.name).all())


def week(db: Session, monday: date, user_id: int | None = None) -> list[PersonWeek]:
    """
    Each housekeeper's week, by name; or only one person's. People who no
    longer are housekeepers appear in the weeks they worked.
    """
    by_person: dict[int, list[Shift]] = {}
    for shift in shifts_between(db, monday, monday + timedelta(days=6), user_id):
        by_person.setdefault(shift.user_id, []).append(shift)
    active = {u.id for u in housekeepers(db)}
    ids = {user_id} if user_id is not None else active | set(by_person)
    people = db.query(User).filter(User.id.in_(ids)).order_by(User.name)
    return [PersonWeek(u.id, u.name, u.avatar_color or "blue", u.id in active, by_person.get(u.id, []))
            for u in people]


def shifts_fingerprint(db: Session) -> tuple:
    """Changes whenever a shift does, or one becomes a forgotten exit (live updates, see app/live.py)."""
    counts = db.query(func.count(WorkShift.id), func.max(WorkShift.id), func.count(WorkShift.ended_at),
                      func.max(WorkShift.ended_at), func.max(WorkShift.corrected_at)).one()
    return tuple(counts), len(missing_exits(db))
