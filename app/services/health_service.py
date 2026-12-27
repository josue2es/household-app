"""
Health: each person's treatments and ailments (the Salud page and the MCP server).

Who sees what:
- Everyone sees their own entries.
- Everyone sees the others' entries too, except those marked private
  (only their owner sees them) and all the entries of a person who chose
  to hide their health information (users.health_private).
- Only the owner (in the app, or their agent with their key) can add,
  change or delete their entries.

Caregivers: a person can name others in the household who look after them
(a child's parent, an older adult's relative). Only the person names them,
not even an admin can; either side can end it. A caregiver sees the
person's entries even when they hide them from the household, sees and
marks their doses, and is told when one isn't marked in time
(missed_doses; sent by push_service). Private entries stay out of all of it.
Caring for someone gives nothing to the caregiver's agent.

A treatment is medical (prescribed for an ailment) or a supplement
(`kind`). Both work the same way; the Salud page lists them apart.

Entries come from the app or from the person's agent (`source`), so the
Salud page can say which ones the agent wrote.

Doses: a treatment can have dose times ("08:00", "20:00"). Each day it's
current, each time is a dose to take; taking one is a DoseLog. Extra doses
(taken as needed, outside the times) are logged too, with no time. Only
the owner and their caregivers see the doses. At each time, if the dose isn't taken yet,
the owner gets a reminder (due_reminders; sent by push_service).
"""
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    KIND_MEDICAL, KIND_SUPPLEMENT, SOURCE_AGENT, SOURCE_APP, Ailment, Caregiver, DoseLog, DoseReminder,
    MissedDoseAlert, Treatment, User,
)
from app.services.check_service import local_today
from app.services.task_service import LOCAL_TZ

SOURCES = (SOURCE_APP, SOURCE_AGENT)
KINDS = (KIND_MEDICAL, KIND_SUPPLEMENT)  # in the order the Salud page shows them

SEVERITY_LABELS = {1: "Leve", 2: "Moderada", 3: "Fuerte"}

# The longest text each field takes (the columns' sizes in app/models.py)
TREATMENT_LIMITS = {"name": 100, "dose": 100, "schedule": 200, "reason": 200, "notes": 2000}
AILMENT_LIMITS = {"name": 100, "notes": 2000}

MAX_DOSE_TIMES = 12
# A reminder is sent from its time until this much later; after that (the
# app was off, say) it's too late to be useful, and it's skipped.
REMINDER_WINDOW = timedelta(minutes=30)
# A dose still not marked this long after its time counts as missed: the
# caregivers are told, unless ALERT_WINDOW more has passed (the app was off).
MISSED_AFTER = timedelta(minutes=30)
ALERT_WINDOW = timedelta(hours=2)
_TIME_RE = re.compile(r"^(\d{1,2})[:.h](\d{2})$")

# A treatment's state on a given day
CURRENT = "current"      # it's being taken
UPCOMING = "upcoming"    # it starts later
FINISHED = "finished"    # it ended


# ---------- Who sees what ----------

def can_see(viewer_id: int, owner: User, entry: Treatment | Ailment, *, cares: bool = False) -> bool:
    """Whether this person may see this entry (see the module's docstring). cares: they're the owner's caregiver."""
    if owner.id == viewer_id:
        return True
    return not entry.private and (cares or not owner.health_private)


@dataclass
class PersonHealth:
    """What the Salud page shows of one person."""
    user_id: int
    name: str
    avatar_color: str
    is_me: bool
    hides_all: bool                      # they hide their health information from the others
    in_my_care: bool = False             # the viewer is their caregiver
    treatments: list[Treatment] = field(default_factory=list)
    ailments: list[Ailment] = field(default_factory=list)


def household_health(db: Session, viewer_id: int) -> list[PersonHealth]:
    """
    The viewer first, then the people in their care, then everyone else who
    has something the viewer may see, by name. Entries are newest first.
    """
    in_care = {u.id for u in people_in_care(db, viewer_id)}
    users = db.query(User).filter(User.is_active.is_(True)).order_by(User.name).all()
    treatments = db.query(Treatment).order_by(Treatment.start_date.desc().nullslast(), Treatment.id.desc()).all()
    ailments = db.query(Ailment).order_by(Ailment.started_on.desc(), Ailment.id.desc()).all()

    people = {
        u.id: PersonHealth(u.id, u.name, u.avatar_color, u.id == viewer_id, bool(u.health_private), u.id in in_care)
        for u in users
    }
    by_id = {u.id: u for u in users}
    for t in treatments:
        owner = by_id.get(t.user_id)
        if owner is not None and can_see(viewer_id, owner, t, cares=owner.id in in_care):
            people[owner.id].treatments.append(t)
    for a in ailments:
        owner = by_id.get(a.user_id)
        if owner is not None and can_see(viewer_id, owner, a, cares=owner.id in in_care):
            people[owner.id].ailments.append(a)

    me = [p for p in people.values() if p.is_me]
    others = [p for p in people.values() if not p.is_me and (p.in_my_care or p.treatments or p.ailments)]
    return me + sorted(others, key=lambda p: not p.in_my_care)  # stable: by name within each group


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


# ---------- Caregivers ----------

def caregivers_of(db: Session, person_id: int) -> list[User]:
    """The active people who look after this person, by name."""
    return (db.query(User).join(Caregiver, Caregiver.caregiver_id == User.id)
            .filter(Caregiver.person_id == person_id, User.is_active.is_(True)).order_by(User.name).all())


def people_in_care(db: Session, caregiver_id: int) -> list[User]:
    """The active people this person looks after, by name."""
    return (db.query(User).join(Caregiver, Caregiver.person_id == User.id)
            .filter(Caregiver.caregiver_id == caregiver_id, User.is_active.is_(True)).order_by(User.name).all())


def possible_caregivers(db: Session, person_id: int) -> list[User]:
    """Who this person could name: the active people of their household who don't look after them yet."""
    person = db.get(User, person_id)
    if person is None:
        return []
    already = {u.id for u in caregivers_of(db, person_id)}
    users = (db.query(User).filter(User.is_active.is_(True), User.household_id == person.household_id,
                                   User.id != person_id).order_by(User.name))
    return [u for u in users if u.id not in already]


def add_caregiver(db: Session, person_id: int, caregiver_id: int) -> None:
    """This person names someone who looks after them. Call it only for the person themselves."""
    if person_id == caregiver_id:
        raise ValueError("Elige a otra persona")
    person, caregiver = db.get(User, person_id), db.get(User, caregiver_id)
    if (person is None or caregiver is None or not caregiver.is_active
            or caregiver.household_id != person.household_id):
        raise ValueError("Usuario no encontrado")
    if db.get(Caregiver, {"person_id": person_id, "caregiver_id": caregiver_id}) is None:
        db.add(Caregiver(person_id=person_id, caregiver_id=caregiver_id, household_id=person.household_id))
        db.flush()


def remove_caregiver(db: Session, person_id: int, caregiver_id: int, *, by: int) -> None:
    """End it, right away. `by` is who asks: the person or the caregiver, nobody else."""
    row = db.get(Caregiver, {"person_id": person_id, "caregiver_id": caregiver_id})
    if row is None or by not in (person_id, caregiver_id):
        raise ValueError("No se encontró ese cuidador")
    db.delete(row)
    db.flush()


def is_caregiver(db: Session, caregiver_id: int, person_id: int) -> bool:
    return any(u.id == person_id for u in people_in_care(db, caregiver_id))


def _check_may_mark(db: Session, by: int | None, treatment: Treatment) -> None:
    """The owner (by=None) or their caregiver; to anyone else, and for private ones, it reads as not found."""
    if by is None or by == treatment.user_id:
        return
    if treatment.private or not is_caregiver(db, by, treatment.user_id):
        raise ValueError("No se encontró ese registro")


def health_fingerprint(db: Session) -> tuple:
    """Changes whenever something the Salud page shows changes (app/live.py)."""
    def summary(model):
        return db.query(func.count(model.id), func.max(model.id), func.max(model.updated_at)).one()
    hidden = tuple(uid for (uid,) in db.query(User.id).filter(User.health_private.is_(True)).order_by(User.id))
    doses = db.query(func.count(DoseLog.id), func.max(DoseLog.id)).one()
    care = tuple(tuple(row) for row in db.query(Caregiver.person_id, Caregiver.caregiver_id)
                 .order_by(Caregiver.person_id, Caregiver.caregiver_id))
    return tuple(summary(Treatment)), tuple(summary(Ailment)), hidden, tuple(doses), care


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


def parse_dose_times(value) -> list[str]:
    """
    Dose times as sorted "HH:MM" texts, from a list or a text such as
    "8:00, 20:00" (also "8.00", "8h00"; "24:00" is midnight, "00:00").
    Raises ValueError with a message for the user.
    """
    if value is None or value == "":
        return []
    parts = value if isinstance(value, (list, tuple)) else re.split(r"[,;\s]+", str(value))
    times = set()
    for part in (str(p).strip() for p in parts):
        if not part:
            continue
        match = _TIME_RE.match(part)
        hour, minute = (int(match[1]), int(match[2])) if match else (-1, -1)
        if (hour, minute) == (24, 0):
            hour = 0
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ValueError(f"Hora no válida «{part}» (usa HH:MM, por ejemplo 08:00)")
        times.add(f"{hour:02d}:{minute:02d}")
    if len(times) > MAX_DOSE_TIMES:
        raise ValueError(f"Hasta {MAX_DOSE_TIMES} tomas al día")
    return sorted(times)


def _clean_treatment(fields: dict) -> dict:
    fields = dict(fields)
    unknown = set(fields) - {"name", "dose", "schedule", "reason", "start_date", "end_date", "notes", "private",
                             "dose_times", "reminders", "kind"}
    if unknown:
        raise ValueError(f"Campos desconocidos: {', '.join(sorted(unknown))}")
    if "kind" in fields and fields["kind"] not in KINDS:
        raise ValueError(f"Tipo no válido «{fields['kind']}»: usa {' o '.join(KINDS)}")
    _text(fields, "name", TREATMENT_LIMITS["name"], "el nombre", required=True)
    for name, label in [("dose", "la dosis"), ("schedule", "cada cuánto"), ("reason", "para qué es"),
                        ("notes", "las notas")]:
        _text(fields, name, TREATMENT_LIMITS[name], label)
    if "start_date" in fields:
        fields["start_date"] = _date(fields["start_date"], "Inicio")
    if "end_date" in fields:
        fields["end_date"] = _date(fields["end_date"], "Fin")
    if "private" in fields:
        fields["private"] = bool(fields["private"])
    if "dose_times" in fields:
        fields["dose_times"] = parse_dose_times(fields["dose_times"])
    if "reminders" in fields:
        fields["reminders"] = bool(fields["reminders"])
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
    reason, start_date, end_date, notes, private, dose_times, reminders, kind
    (medical by default). Raises ValueError with a message for the user.
    """
    fields = _clean_treatment(fields)
    if "name" not in fields:
        raise ValueError("Escribe el nombre")
    _check_dates(fields.get("start_date"), fields.get("end_date"), "El inicio", "El fin")
    now = datetime.utcnow()
    treatment = Treatment(user_id=owner_id, source=_source(source), created_at=now, updated_at=now,
                          **{"dose": "", "schedule": "", "reason": "", "notes": "", "private": False,
                             "dose_times": [], "reminders": True, "kind": KIND_MEDICAL, **fields})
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
    """Delete it, with its doses and reminders (end_treatment keeps them)."""
    treatment = _owned(db, Treatment, treatment_id, owner_id)
    for model in (DoseLog, DoseReminder, MissedDoseAlert):
        db.query(model).filter(model.treatment_id == treatment.id).delete()
    db.delete(treatment)
    db.flush()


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
    db.flush()


# ---------- For agents (plain data) ----------

def treatment_dict(t: Treatment, today: date | None = None) -> dict:
    return {
        "id": t.id, "kind": t.kind, "name": t.name, "dose": t.dose, "schedule": t.schedule, "reason": t.reason,
        "start_date": t.start_date.isoformat() if t.start_date else None,
        "end_date": t.end_date.isoformat() if t.end_date else None,
        "state": treatment_state(t, today), "notes": t.notes, "private": t.private,
        "dose_times": list(t.dose_times or []), "reminders": t.reminders,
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


# ---------- Doses ----------

@dataclass
class DoseSlot:
    """One dose of the day: a dose time of a treatment (taken or not), or an extra dose taken."""
    treatment_id: int
    name: str
    dose: str
    time: str | None            # "08:00"; None for an extra dose
    private: bool
    kind: str                   # the treatment's
    log_id: int | None = None   # the DoseLog, when taken
    taken_at: datetime | None = None  # UTC-naive, as stored
    marked_by: str | None = None      # the caregiver who marked it; None: the person themselves

    @property
    def taken(self) -> bool:
        return self.log_id is not None


def is_current_on(treatment: Treatment, day: date) -> bool:
    return treatment_state(treatment, day) == CURRENT


def doses_for_day(db: Session, owner_id: int, day: date | None = None) -> list[DoseSlot]:
    """
    This person's doses of the day, by time: every dose time of their treatments
    current that day, taken or not, then the extra doses they took.
    """
    day = day or local_today()
    treatments = {t.id: t for t in db.query(Treatment).filter(Treatment.user_id == owner_id)}
    logs = db.query(DoseLog).filter(DoseLog.user_id == owner_id, DoseLog.day == day).order_by(DoseLog.taken_at).all()
    marker_ids = {log.marked_by_user_id for log in logs if log.marked_by_user_id}
    names = {u.id: u.name for u in db.query(User).filter(User.id.in_(marker_ids))} if marker_ids else {}
    taken = {}
    extras = []
    for log in logs:
        t = treatments.get(log.treatment_id)
        if t is None:
            continue
        if log.slot is None or log.slot not in (t.dose_times or []):
            extras.append(DoseSlot(t.id, t.name, t.dose, None, t.private, t.kind, log.id, log.taken_at,
                                   names.get(log.marked_by_user_id)))
        else:
            taken[(t.id, log.slot)] = log

    slots = []
    for t in treatments.values():
        if not is_current_on(t, day):
            continue
        for time in t.dose_times or []:
            log = taken.get((t.id, time))
            slots.append(DoseSlot(t.id, t.name, t.dose, time, t.private, t.kind,
                                  log.id if log else None, log.taken_at if log else None,
                                  names.get(log.marked_by_user_id) if log else None))
    slots.sort(key=lambda s: (s.time, s.name.lower()))
    return slots + extras


def care_doses_for_day(db: Session, caregiver_id: int, person_id: int, day: date | None = None) -> list[DoseSlot]:
    """The doses of someone in this caregiver's care, as doses_for_day, without the private treatments'."""
    if not is_caregiver(db, caregiver_id, person_id):
        return []
    return [d for d in doses_for_day(db, person_id, day) if not d.private]


def take_dose(db: Session, owner_id: int, treatment_id: int, time: str | None = None, *,
              day: date | str | None = None, source: str = SOURCE_APP, by: int | None = None) -> DoseLog:
    """
    Mark a dose as taken now: the one of `time` (one of its dose times), or
    an extra dose when `time` is None or empty. `by`: who marks it, when it's
    the owner's caregiver. Raises ValueError.
    """
    treatment = _owned(db, Treatment, treatment_id, owner_id)
    _check_may_mark(db, by, treatment)
    day = _date(day, "Día") or local_today()
    if day > local_today():
        raise ValueError("No se puede marcar una toma de un día que no ha llegado")
    if not is_current_on(treatment, day):
        raise ValueError(f"«{treatment.name}» no está en curso ese día")
    slot = None
    if time:
        times = parse_dose_times(time)
        if len(times) != 1:
            raise ValueError("Marca una toma a la vez (una sola hora)")
        slot = times[0]
        if slot not in (treatment.dose_times or []):
            raise ValueError(f"«{treatment.name}» no tiene una toma a las {slot}")
        already = db.query(DoseLog.id).filter(DoseLog.treatment_id == treatment.id, DoseLog.day == day,
                                              DoseLog.slot == slot).first()
        if already:
            raise ValueError(f"La toma de las {slot} ya está marcada")
    log = DoseLog(treatment_id=treatment.id, user_id=owner_id, day=day, slot=slot,
                  taken_at=datetime.utcnow(), source=_source(source),
                  marked_by_user_id=by if by != owner_id else None)
    db.add(log)
    db.flush()
    return log


def untake_dose(db: Session, owner_id: int, log_id: int, *, by: int | None = None) -> None:
    """Undo a dose marked by mistake. `by`: who undoes it, when it's the owner's caregiver."""
    log = db.get(DoseLog, log_id)
    if log is None or log.user_id != owner_id:
        raise ValueError("No se encontró esa toma")
    _check_may_mark(db, by, db.get(Treatment, log.treatment_id))
    db.delete(log)
    db.flush()  # the session doesn't autoflush: later queries in it must not see it


def dose_history(db: Session, owner_id: int, treatment_id: int, days: int = 7) -> dict:
    """
    How the doses of one treatment went over the last `days` days (today
    included): for each day it was current, the dose times taken and missed,
    and the extra doses. Today's not-yet-due times aren't counted as missed.
    """
    treatment = _owned(db, Treatment, treatment_id, owner_id)
    days = max(1, min(int(days), 90))
    today = local_today()
    first = today - timedelta(days=days - 1)
    logs = db.query(DoseLog).filter(DoseLog.treatment_id == treatment.id, DoseLog.day >= first,
                                    DoseLog.day <= today).all()
    now_time = datetime.now(LOCAL_TZ).strftime("%H:%M")
    result, expected_total, taken_total = [], 0, 0
    for offset in range(days):
        day = first + timedelta(days=offset)
        if not is_current_on(treatment, day):
            continue
        day_logs = [log for log in logs if log.day == day]
        taken = sorted(log.slot for log in day_logs if log.slot in (treatment.dose_times or []))
        due = [t for t in treatment.dose_times or [] if day < today or t <= now_time]
        missed = [t for t in due if t not in taken]
        expected_total += len(due)
        taken_total += len([t for t in taken if t in due])
        result.append({"day": day.isoformat(), "taken": taken, "missed": missed,
                       "extra_doses": len([log for log in day_logs if log.slot not in (treatment.dose_times or [])])})
    return {"treatment": treatment.name, "dose_times": list(treatment.dose_times or []),
            "taken": taken_total, "due": expected_total, "days": result}


def dose_dict(slot: DoseSlot) -> dict:
    return {
        "treatment_id": slot.treatment_id, "kind": slot.kind, "name": slot.name, "dose": slot.dose, "time": slot.time,
        "taken": slot.taken, "dose_id": slot.log_id,
        "taken_at": (slot.taken_at.replace(tzinfo=timezone.utc).astimezone(LOCAL_TZ).strftime("%H:%M")
                     if slot.taken_at else None),
    }


# ---------- Reminders ----------

@dataclass
class Reminder:
    user_id: int
    treatment_id: int
    name: str
    dose: str
    time: str
    private: bool
    kind: str
    seconds_left: int  # until REMINDER_WINDOW ends: after that, it must not arrive


def due_reminders(db: Session, now: datetime) -> list[Reminder]:
    """
    The dose reminders to send now (`now` in local time): each dose time
    reached within REMINDER_WINDOW, of a current treatment with reminders
    on, of an active person, not taken and not reminded yet. They're
    recorded as sent, so each is sent once, even by two processes at once.
    """
    day = now.date()
    reminders = []
    treatments = (db.query(Treatment).join(User, User.id == Treatment.user_id)
                  .filter(Treatment.reminders.is_(True), User.is_active.is_(True)).all())
    for t in treatments:
        if not t.dose_times or not is_current_on(t, day):
            continue
        for time in t.dose_times:
            hour, minute = map(int, time.split(":"))
            at = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if not (at <= now < at + REMINDER_WINDOW):
                continue
            taken = db.query(DoseLog.id).filter(DoseLog.treatment_id == t.id, DoseLog.day == day,
                                                DoseLog.slot == time).first()
            if taken:
                continue
            try:
                with db.begin_nested():  # a savepoint: a duplicate only undoes itself
                    db.add(DoseReminder(treatment_id=t.id, day=day, slot=time))
                    db.flush()
            except IntegrityError:
                continue  # already sent
            reminders.append(Reminder(t.user_id, t.id, t.name, t.dose, time, t.private, t.kind,
                                      int((at + REMINDER_WINDOW - now).total_seconds())))
    return reminders


# ---------- Missed doses (for the caregivers) ----------

@dataclass
class MissedDose:
    caregiver_ids: list[int]
    person: str
    treatment_id: int
    name: str
    dose: str
    time: str
    hidden: bool       # the person hides their health information: don't name the medicine
    seconds_left: int  # until ALERT_WINDOW ends: after that, it must not arrive


def missed_doses(db: Session, now: datetime) -> list[MissedDose]:
    """
    The doses to tell caregivers about now (`now` in local time): each dose
    time of a current treatment passed MISSED_AFTER ago (and at most
    ALERT_WINDOW more) and still not marked. Not the private treatments'.
    It doesn't depend on the person's own reminders (they may have no phone).
    Recorded as sent, so each is told once.
    """
    missed = []
    treatments = (db.query(Treatment).join(User, User.id == Treatment.user_id)
                  .filter(Treatment.private.is_(False), User.is_active.is_(True),
                          Treatment.user_id.in_(db.query(Caregiver.person_id))).all())
    for t in treatments:
        # Yesterday too: the 23:45 dose is missed after midnight
        for day in (now.date() - timedelta(days=1), now.date()):
            if not t.dose_times or not is_current_on(t, day):
                continue
            for time in t.dose_times:
                hour, minute = map(int, time.split(":"))
                at = datetime(day.year, day.month, day.day, hour, minute, tzinfo=now.tzinfo)
                since = at + MISSED_AFTER
                if not (since <= now < since + ALERT_WINDOW):
                    continue
                if t.created_at and t.created_at.replace(tzinfo=timezone.utc) > at:
                    continue  # noted after that time: nobody missed it
                taken = db.query(DoseLog.id).filter(DoseLog.treatment_id == t.id, DoseLog.day == day,
                                                    DoseLog.slot == time).first()
                caregiver_ids = [u.id for u in caregivers_of(db, t.user_id)]
                if taken or not caregiver_ids:
                    continue
                try:
                    with db.begin_nested():  # a savepoint: a duplicate only undoes itself
                        db.add(MissedDoseAlert(treatment_id=t.id, day=day, slot=time))
                        db.flush()
                except IntegrityError:
                    continue  # already sent
                missed.append(MissedDose(caregiver_ids, t.user.name, t.id, t.name, t.dose, time,
                                         bool(t.user.health_private),
                                         int((since + ALERT_WINDOW - now).total_seconds())))
    return missed
