"""
Vital signs: blood pressure, glucose, weight and temperature (the Salud
page, its charts, and the MCP server).

Who sees what: like the doses, only the person and their caregivers, never
the rest of the household. A reading marked private is only the person's.

Who writes: the person (in the app, or their agent with their key), and their
caregivers, who are often the ones measuring. A caregiver changes or deletes
only the readings they noted themselves; for a profile (someone without an
account), its caregivers keep them all.

The app shows the numbers and doesn't judge them: what's normal depends on
the person (a child, an older adult, a treatment), and that's for their doctor.

`by`, in every function: who asks; None is the person themselves.
"""
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone

from sqlalchemy.orm import Session

from app.models import (
    SOURCE_AGENT, SOURCE_APP, VITAL_GLUCOSE, VITAL_PRESSURE, VITAL_TEMPERATURE, VITAL_WEIGHT, User, VitalSign,
)
from app.services.check_service import local_today
from app.services.health_service import SOURCES, is_caregiver
from app.services.task_service import LOCAL_TZ

KINDS = (VITAL_PRESSURE, VITAL_GLUCOSE, VITAL_WEIGHT, VITAL_TEMPERATURE)  # in the order the pages show them
KIND_LABELS = {VITAL_PRESSURE: "Presión", VITAL_GLUCOSE: "Glucosa", VITAL_WEIGHT: "Peso",
               VITAL_TEMPERATURE: "Temperatura"}
# The units each kind can be typed in; the first is the usual one.
UNITS = {VITAL_PRESSURE: ("mmHg",), VITAL_GLUCOSE: ("mg/dL",), VITAL_WEIGHT: ("kg", "lb"),
         VITAL_TEMPERATURE: ("°C",)}
MOMENTS = {"fasting": "En ayunas", "after_meal": "Después de comer"}

# What each value can be, to catch typing mistakes (not what's healthy).
SYSTOLIC_RANGE = (40, 300)
DIASTOLIC_RANGE = (20, 200)
RANGES = {(VITAL_GLUCOSE, "mg/dL"): (10, 1000), (VITAL_WEIGHT, "kg"): (0.3, 400), (VITAL_WEIGHT, "lb"): (0.6, 880),
          (VITAL_TEMPERATURE, "°C"): (30, 45)}

KG_PER_LB = 0.45359237
MAX_NOTES = 300
# How many of the last readings the small line on the Salud page shows
RECENT = 12

NOT_FOUND = "No se encontró esa medición"


@dataclass(frozen=True)
class Reading:
    """One reading as a page or an agent gets it (plain data, safe after the session)."""
    id: int
    kind: str
    at: datetime            # local time
    value: float
    value2: float | None
    unit: str
    moment: str | None
    notes: str
    private: bool
    by_agent: bool
    noted_by: str | None    # the caregiver who noted it; None: the person themselves
    editable: bool          # the viewer may change or delete it

    @property
    def text(self) -> str:
        """'128/82', '36,5'."""
        return number(self.value) + (f"/{number(self.value2)}" if self.value2 is not None else "")


def number(value: float) -> str:
    """A number as people write it here: '30', '0,5'."""
    return f"{round(value, 1):g}".replace(".", ",")


# ---------- Who may do what ----------

def _keeps_all(db: Session, owner_id: int, by: int | None) -> bool:
    """The person themselves, or a caregiver of a profile: they may change every reading."""
    if by is None or by == owner_id:
        return True
    owner = db.get(User, owner_id)
    return owner is not None and not owner.has_login and is_caregiver(db, by, owner_id)


def may_see(db: Session, owner_id: int, by: int | None) -> bool:
    return by is None or by == owner_id or is_caregiver(db, by, owner_id)


def _visible(db: Session, owner_id: int, by: int | None):
    """The query for the readings of this person that `by` may see. Raises ValueError if they may see none."""
    if not may_see(db, owner_id, by):
        raise ValueError(NOT_FOUND)
    query = db.query(VitalSign).filter(VitalSign.user_id == owner_id)
    return query if by is None or by == owner_id else query.filter(VitalSign.private.is_(False))


def _changeable(db: Session, owner_id: int, reading_id: int, by: int | None) -> VitalSign:
    """A reading `by` may change. Any other reads as not found: it doesn't say it exists."""
    reading = _visible(db, owner_id, by).filter(VitalSign.id == reading_id).first()
    if reading is None or not (_keeps_all(db, owner_id, by) or reading.noted_by_user_id == by):
        raise ValueError(NOT_FOUND)
    return reading


# ---------- Checking what comes in ----------

def _measure(value, low: float, high: float, label: str, unit: str) -> float:
    try:
        result = float(str(value if value is not None else "").strip().replace(",", "."))
    except ValueError:
        raise ValueError(f"{label}: escribe un número") from None
    if not low <= result <= high:  # also refuses nan
        raise ValueError(f"{label}: revisa el número (entre {number(low)} y {number(high)} {unit})")
    return round(result, 2)


def _when(value) -> datetime:
    """
    A local date and time (a datetime, or "2026-12-27 08:30"), as stored: UTC.
    Empty: now. Raises ValueError.
    """
    now = datetime.now(timezone.utc)
    if value is None or value == "":
        return now.replace(tzinfo=None)
    if not isinstance(value, datetime):
        text = str(value).strip()
        try:
            if len(text) <= 10:  # only a date: the reading would claim to be from midnight
                raise ValueError
            value = datetime.fromisoformat(text)
        except ValueError:
            raise ValueError(f"Cuándo: fecha y hora no válidas «{text}» (usa AAAA-MM-DD HH:MM)") from None
    if not 2000 <= value.year <= now.year + 1:
        raise ValueError("Cuándo: revisa el año")
    if value.tzinfo is None:
        value = value.replace(tzinfo=LOCAL_TZ)
    value = value.astimezone(timezone.utc)
    if value > now + timedelta(minutes=5):  # the phone's clock may be a little ahead
        raise ValueError("Cuándo: esa hora todavía no llega")
    return value.replace(tzinfo=None)


def _clean(kind: str, value, value2, unit: str | None, moment: str | None, notes: str | None) -> dict:
    """The columns that hold the measurement itself, checked."""
    if kind not in KINDS:
        raise ValueError(f"Tipo no válido «{kind}»: usa {', '.join(KINDS)}")
    unit = unit or UNITS[kind][0]
    if unit not in UNITS[kind]:
        raise ValueError(f"{KIND_LABELS[kind]}: unidad no válida «{unit}» (usa {' o '.join(UNITS[kind])})")
    moment = moment or None
    if moment is not None and (kind != VITAL_GLUCOSE or moment not in MOMENTS):
        raise ValueError(f"Momento no válido «{moment}»: solo para la glucosa, {' o '.join(MOMENTS)}")
    notes = (notes or "").strip()
    if len(notes) > MAX_NOTES:
        raise ValueError(f"Las notas: hasta {MAX_NOTES} caracteres")
    if kind == VITAL_PRESSURE:
        value = _measure(value, *SYSTOLIC_RANGE, "La alta (sistólica)", unit)
        value2 = _measure(value2, *DIASTOLIC_RANGE, "La baja (diastólica)", unit)
        if value2 >= value:
            raise ValueError("La alta (sistólica) tiene que ser mayor que la baja (diastólica)")
    else:
        if value2 not in (None, ""):
            raise ValueError("Solo la presión lleva dos números")
        value, value2 = _measure(value, *RANGES[kind, unit], KIND_LABELS[kind], unit), None
    return {"kind": kind, "value": value, "value2": value2, "unit": unit, "moment": moment, "notes": notes}


# ---------- Writing ----------

def add_reading(db: Session, owner_id: int, kind: str, value, value2=None, *, unit: str | None = None,
                at=None, moment: str | None = None, notes: str = "", private: bool = False,
                source: str = SOURCE_APP, by: int | None = None) -> VitalSign:
    """
    Note a reading of this person. value2: the diastolic, for the pressure.
    at: local date and time (now by default). Raises ValueError with a message for the user.
    """
    if not may_see(db, owner_id, by):
        raise ValueError(NOT_FOUND)
    if source not in SOURCES:
        raise ValueError(f"Origen no válido: {source}")
    theirs = by is not None and by != owner_id
    reading = VitalSign(user_id=owner_id, measured_at=_when(at), source=source,
                        private=bool(private) and not theirs,  # or whoever notes it couldn't see it
                        noted_by_user_id=by if theirs else None,
                        **_clean(kind, value, value2, unit, moment, notes))
    db.add(reading)
    db.flush()
    return reading


def update_reading(db: Session, owner_id: int, reading_id: int, kind: str, value, value2=None, *,
                   unit: str | None = None, at=None, moment: str | None = None, notes: str = "",
                   private: bool = False, by: int | None = None) -> VitalSign:
    """Replace a reading's measurement and notes (as in add_reading), and its time (empty: as it was)."""
    reading = _changeable(db, owner_id, reading_id, by)
    fields = _clean(kind, value, value2, unit, moment, notes)
    if at not in (None, ""):
        reading.measured_at = _when(at)
    for name, new in fields.items():
        setattr(reading, name, new)
    if by is None or by == owner_id:
        reading.private = bool(private)
    reading.updated_at = datetime.utcnow()
    db.flush()
    return reading


def delete_reading(db: Session, owner_id: int, reading_id: int, *, by: int | None = None) -> None:
    db.delete(_changeable(db, owner_id, reading_id, by))
    db.flush()


# ---------- Reading ----------

def _as_readings(db: Session, owner_id: int, rows: list[VitalSign], by: int | None) -> list[Reading]:
    noter_ids = {r.noted_by_user_id for r in rows if r.noted_by_user_id}
    names = {u.id: u.name for u in db.query(User).filter(User.id.in_(noter_ids))} if noter_ids else {}
    keeps_all = _keeps_all(db, owner_id, by)
    return [Reading(r.id, r.kind, r.measured_at.replace(tzinfo=timezone.utc).astimezone(LOCAL_TZ), r.value, r.value2,
                    r.unit, r.moment, r.notes, r.private, r.source == SOURCE_AGENT, names.get(r.noted_by_user_id),
                    keeps_all or r.noted_by_user_id == by)
            for r in rows]


def readings(db: Session, owner_id: int, kind: str, days: int | None = None, *,
             by: int | None = None) -> list[Reading]:
    """This person's readings of one kind, oldest first: of the last `days` days, today included, or all (None)."""
    if kind not in KINDS:
        raise ValueError(f"Tipo no válido «{kind}»: usa {', '.join(KINDS)}")
    query = _visible(db, owner_id, by).filter(VitalSign.kind == kind)
    if days is not None:
        first = datetime.combine(local_today() - timedelta(days=max(1, days) - 1), time(), tzinfo=LOCAL_TZ)
        query = query.filter(VitalSign.measured_at >= first.astimezone(timezone.utc).replace(tzinfo=None))
    return _as_readings(db, owner_id, query.order_by(VitalSign.measured_at, VitalSign.id).all(), by)


def recent(db: Session, owner_id: int, *, by: int | None = None) -> dict[str, list[Reading]]:
    """The last RECENT readings of each kind this person has any of, oldest first."""
    result = {}
    for kind in KINDS:
        rows = (_visible(db, owner_id, by).filter(VitalSign.kind == kind)
                .order_by(VitalSign.measured_at.desc(), VitalSign.id.desc()).limit(RECENT).all())
        if rows:
            result[kind] = _as_readings(db, owner_id, rows[::-1], by)
    return result


def in_unit(value: float, unit: str, wanted: str) -> float:
    """A weight in the other unit, so one chart can hold readings typed in both."""
    if unit == wanted:
        return value
    return round(value * KG_PER_LB if wanted == "kg" else value / KG_PER_LB, 1)


def reading_dict(r: Reading) -> dict:
    """For agents."""
    values = {"systolic": r.value, "diastolic": r.value2} if r.kind == VITAL_PRESSURE else {"value": r.value}
    return {"id": r.id, "measured_at": r.at.strftime("%Y-%m-%d %H:%M"), **values, "unit": r.unit,
            "moment": r.moment, "notes": r.notes, "private": r.private,
            "written_by": "caregiver" if r.noted_by else SOURCE_AGENT if r.by_agent else SOURCE_APP}
