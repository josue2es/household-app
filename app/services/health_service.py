"""
Health: each person's treatments and ailments (the Salud page and the MCP server).

Who sees what:
- Everyone sees their own entries.
- Everyone sees the others' entries too, except those marked private
  (only their owner sees them) and all the entries of a person who chose
  to hide their health information (users.health_private).
- Only the owner (in the app, or their agent with their key) can add,
  change or delete their entries.

Entries come from the app or from the person's agent (`source`), so the
Salud page can say which ones the agent wrote.
"""
from dataclasses import dataclass, field
from datetime import date, datetime

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import SOURCE_AGENT, SOURCE_APP, Ailment, Treatment, User
from app.services.check_service import local_today

SOURCES = (SOURCE_APP, SOURCE_AGENT)

SEVERITY_LABELS = {1: "Leve", 2: "Moderada", 3: "Fuerte"}

# The longest text each field takes (the columns' sizes in app/models.py)
TREATMENT_LIMITS = {"name": 100, "dose": 100, "schedule": 200, "reason": 200, "notes": 2000}
AILMENT_LIMITS = {"name": 100, "notes": 2000}

# A treatment's state on a given day
CURRENT = "current"      # it's being taken
UPCOMING = "upcoming"    # it starts later
FINISHED = "finished"    # it ended


# ---------- Who sees what ----------

def can_see(viewer_id: int, owner: User, entry: Treatment | Ailment) -> bool:
    """Whether this person may see this entry (see the module's docstring)."""
    if owner.id == viewer_id:
        return True
    return not owner.health_private and not entry.private


@dataclass
class PersonHealth:
    """What the Salud page shows of one person."""
    user_id: int
    name: str
    avatar_color: str
    is_me: bool
    hides_all: bool                      # they hide their health information from the others
    treatments: list[Treatment] = field(default_factory=list)
    ailments: list[Ailment] = field(default_factory=list)


def household_health(db: Session, viewer_id: int) -> list[PersonHealth]:
    """
    The viewer first, then everyone else who has something the viewer may
    see, by name. Entries are newest first.
    """
    users = db.query(User).filter(User.is_active.is_(True)).order_by(User.name).all()
    treatments = db.query(Treatment).order_by(Treatment.start_date.desc().nullslast(), Treatment.id.desc()).all()
    ailments = db.query(Ailment).order_by(Ailment.started_on.desc(), Ailment.id.desc()).all()

    people = {
        u.id: PersonHealth(u.id, u.name, u.avatar_color, u.id == viewer_id, bool(u.health_private))
        for u in users
    }
    by_id = {u.id: u for u in users}
    for t in treatments:
        owner = by_id.get(t.user_id)
        if owner is not None and can_see(viewer_id, owner, t):
            people[owner.id].treatments.append(t)
    for a in ailments:
        owner = by_id.get(a.user_id)
        if owner is not None and can_see(viewer_id, owner, a):
            people[owner.id].ailments.append(a)

    me = [p for p in people.values() if p.is_me]
    others = [p for p in people.values() if not p.is_me and (p.treatments or p.ailments)]
    return me + others


def own_health(db: Session, user_id: int) -> tuple[list[Treatment], list[Ailment]]:
    """All of one person's entries, newest first (for their agent)."""
    treatments = (db.query(Treatment).filter(Treatment.user_id == user_id)
                  .order_by(Treatment.start_date.desc().nullslast(), Treatment.id.desc()).all())
    ailments = (db.query(Ailment).filter(Ailment.user_id == user_id)
                .order_by(Ailment.started_on.desc(), Ailment.id.desc()).all())
    return treatments, ailments


def set_health_private(db: Session, user_id: int, private: bool) -> None:
    """Hide (or show again) all of this person's health information from the others."""
    user = db.get(User, user_id)
    if user is None:
        raise ValueError("Usuario no encontrado")
    user.health_private = private


def health_fingerprint(db: Session) -> tuple:
    """Changes whenever something the Salud page shows changes (app/live.py)."""
    def summary(model):
        return db.query(func.count(model.id), func.max(model.id), func.max(model.updated_at)).one()
    hidden = tuple(uid for (uid,) in db.query(User.id).filter(User.health_private.is_(True)).order_by(User.id))
    return tuple(summary(Treatment)), tuple(summary(Ailment)), hidden


# ---------- State on a given day ----------

def treatment_state(treatment: Treatment, today: date | None = None) -> str:
    today = today or local_today()
    if treatment.start_date and treatment.start_date > today:
        return UPCOMING
    if treatment.end_date and treatment.end_date < today:
        return FINISHED
    return CURRENT


def ailment_is_current(ailment: Ailment, today: date | None = None) -> bool:
    today = today or local_today()
    return ailment.ended_on is None or ailment.ended_on >= today


# ---------- Checking what comes in (from the app or from an agent) ----------

def _date(value, label: str) -> date | None:
    """A date, an ISO date text ("2026-12-19"), or empty (None)."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip())
    except ValueError:
        raise ValueError(f"{label}: fecha no válida «{value}» (usa AAAA-MM-DD)") from None


def _text(fields: dict, name: str, limit: int, label: str, *, required: bool = False) -> None:
    """Strip a text field in place and check its length."""
    if name not in fields:
        return
    value = (fields[name] or "").strip()
    if required and not value:
        raise ValueError(f"Escribe {label}")
    if len(value) > limit:
        raise ValueError(f"{label.capitalize()}: hasta {limit} caracteres")
    fields[name] = value


def _source(source: str) -> str:
    if source not in SOURCES:
        raise ValueError(f"Origen no válido: {source}")
    return source


def _clean_treatment(fields: dict) -> dict:
    fields = dict(fields)
    unknown = set(fields) - {"name", "dose", "schedule", "reason", "start_date", "end_date", "notes", "private"}
    if unknown:
        raise ValueError(f"Campos desconocidos: {', '.join(sorted(unknown))}")
    _text(fields, "name", TREATMENT_LIMITS["name"], "el nombre del tratamiento", required=True)
    for name, label in [("dose", "la dosis"), ("schedule", "cada cuánto"), ("reason", "para qué es"),
                        ("notes", "las notas")]:
        _text(fields, name, TREATMENT_LIMITS[name], label)
    if "start_date" in fields:
        fields["start_date"] = _date(fields["start_date"], "Inicio")
    if "end_date" in fields:
        fields["end_date"] = _date(fields["end_date"], "Fin")
    if "private" in fields:
        fields["private"] = bool(fields["private"])
    return fields


def _clean_ailment(fields: dict) -> dict:
    fields = dict(fields)
    unknown = set(fields) - {"name", "started_on", "ended_on", "severity", "notes", "private"}
    if unknown:
        raise ValueError(f"Campos desconocidos: {', '.join(sorted(unknown))}")
    _text(fields, "name", AILMENT_LIMITS["name"], "qué sientes o tienes", required=True)
    _text(fields, "notes", AILMENT_LIMITS["notes"], "las notas")
    if "started_on" in fields:
        fields["started_on"] = _date(fields["started_on"], "Desde")
    if "ended_on" in fields:
        fields["ended_on"] = _date(fields["ended_on"], "Hasta")
    if "severity" in fields:
        severity = fields["severity"]
        if severity in ("", 0):
            severity = None
        if severity is not None:
            try:
                severity = int(severity)
            except (TypeError, ValueError):
                severity = -1
            if severity not in SEVERITY_LABELS:
                raise ValueError("Intensidad: 1 (leve), 2 (moderada) o 3 (fuerte)")
        fields["severity"] = severity
    if "private" in fields:
        fields["private"] = bool(fields["private"])
    return fields


def _owned(db: Session, model, entry_id: int, owner_id: int):
    """One of this person's entries. Someone else's reads as not found: it doesn't say it exists."""
    entry = db.get(model, entry_id)
    if entry is None or entry.user_id != owner_id:
        raise ValueError("No se encontró ese registro")
    return entry


def _check_dates(start: date | None, end: date | None, start_label: str, end_label: str) -> None:
    if start and end and end < start:
        raise ValueError(f"{end_label} no puede ser antes de {start_label.lower()}")


# ---------- Treatments ----------

def add_treatment(db: Session, owner_id: int, *, source: str = SOURCE_APP, **fields) -> Treatment:
    """
    A new treatment for this person. Fields: name (required), dose, schedule,
    reason, start_date, end_date, notes, private. Raises ValueError with a
    message for the user.
    """
    fields = _clean_treatment(fields)
    if "name" not in fields:
        raise ValueError("Escribe el nombre del tratamiento")
    _check_dates(fields.get("start_date"), fields.get("end_date"), "El inicio", "El fin")
    now = datetime.utcnow()
    treatment = Treatment(user_id=owner_id, source=_source(source), created_at=now, updated_at=now,
                          **{"dose": "", "schedule": "", "reason": "", "notes": "", "private": False, **fields})
    db.add(treatment)
    db.flush()
    return treatment


def update_treatment(db: Session, owner_id: int, treatment_id: int, *, source: str = SOURCE_APP,
                     **fields) -> Treatment:
    """Change the given fields of one of this person's treatments (a date set to None clears it)."""
    treatment = _owned(db, Treatment, treatment_id, owner_id)
    fields = _clean_treatment(fields)
    start = fields.get("start_date", treatment.start_date)
    end = fields.get("end_date", treatment.end_date)
    _check_dates(start, end, "El inicio", "El fin")
    for name, value in fields.items():
        setattr(treatment, name, value)
    treatment.source = _source(source)
    treatment.updated_at = datetime.utcnow()
    return treatment


def end_treatment(db: Session, owner_id: int, treatment_id: int, day: date | str | None = None, *,
                  source: str = SOURCE_APP) -> Treatment:
    """Mark a treatment as finished on `day` (today by default)."""
    day = _date(day, "Fin") or local_today()
    treatment = _owned(db, Treatment, treatment_id, owner_id)
    if treatment.start_date and treatment.start_date > day:
        raise ValueError("Ese tratamiento todavía no empieza: bórralo si ya no va")
    return update_treatment(db, owner_id, treatment_id, source=source, end_date=day)


def delete_treatment(db: Session, owner_id: int, treatment_id: int) -> None:
    db.delete(_owned(db, Treatment, treatment_id, owner_id))


# ---------- Ailments ----------

def add_ailment(db: Session, owner_id: int, *, source: str = SOURCE_APP, **fields) -> Ailment:
    """
    Note an ailment for this person. Fields: name (required), started_on
    (today by default), ended_on, severity (1-3), notes, private.
    """
    fields = _clean_ailment(fields)
    if "name" not in fields:
        raise ValueError("Escribe qué sientes o tienes")
    fields["started_on"] = fields.get("started_on") or local_today()
    _check_dates(fields["started_on"], fields.get("ended_on"), "Desde", "Hasta")
    now = datetime.utcnow()
    ailment = Ailment(user_id=owner_id, source=_source(source), created_at=now, updated_at=now,
                      **{"notes": "", "private": False, **fields})
    db.add(ailment)
    db.flush()
    return ailment


def update_ailment(db: Session, owner_id: int, ailment_id: int, *, source: str = SOURCE_APP,
                   **fields) -> Ailment:
    """Change the given fields of one of this person's ailments."""
    ailment = _owned(db, Ailment, ailment_id, owner_id)
    fields = _clean_ailment(fields)
    if "started_on" in fields and fields["started_on"] is None:
        raise ValueError("Desde: falta la fecha")
    _check_dates(fields.get("started_on", ailment.started_on), fields.get("ended_on", ailment.ended_on),
                 "Desde", "Hasta")
    for name, value in fields.items():
        setattr(ailment, name, value)
    ailment.source = _source(source)
    ailment.updated_at = datetime.utcnow()
    return ailment


def end_ailment(db: Session, owner_id: int, ailment_id: int, day: date | str | None = None, *,
                source: str = SOURCE_APP) -> Ailment:
    """It's over: mark the ailment as ended on `day` (today by default)."""
    day = _date(day, "Hasta") or local_today()
    return update_ailment(db, owner_id, ailment_id, source=source, ended_on=day)


def delete_ailment(db: Session, owner_id: int, ailment_id: int) -> None:
    db.delete(_owned(db, Ailment, ailment_id, owner_id))


# ---------- For agents (plain data) ----------

def treatment_dict(t: Treatment, today: date | None = None) -> dict:
    return {
        "id": t.id, "name": t.name, "dose": t.dose, "schedule": t.schedule, "reason": t.reason,
        "start_date": t.start_date.isoformat() if t.start_date else None,
        "end_date": t.end_date.isoformat() if t.end_date else None,
        "state": treatment_state(t, today), "notes": t.notes, "private": t.private,
        "written_by": t.source,
    }


def ailment_dict(a: Ailment, today: date | None = None) -> dict:
    return {
        "id": a.id, "name": a.name,
        "started_on": a.started_on.isoformat(),
        "ended_on": a.ended_on.isoformat() if a.ended_on else None,
        "current": ailment_is_current(a, today),
        "severity": a.severity, "severity_label": SEVERITY_LABELS.get(a.severity),
        "notes": a.notes, "private": a.private, "written_by": a.source,
    }
