"""
Database models — Python classes that map to SQLite tables.

Each class = one table. Each class attribute = one column.
SQLAlchemy generates the SQL for us automatically.
"""
import secrets
from datetime import datetime
from sqlalchemy import (
    Column, Integer, String, Date, DateTime, Boolean, Float, ForeignKey, Index, JSON, Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql.expression import false as sa_false, true as sa_true
import bcrypt

from app.database import Base
from app.household_scope import InHousehold, household_id as current_household_id

# bcrypt only uses the first 72 bytes of a password. bcrypt 5 raises
# ValueError for longer input instead of silently ignoring the rest.
# (Accented letters like "ñ" take 2 bytes in UTF-8.)
BCRYPT_MAX_PASSWORD_BYTES = 72

# User roles. Each one decides which pages a user can open (see app/main.py).
ROLE_ADMIN = "admin"              # sees everything, creates manager/housekeeper accounts
ROLE_MANAGER = "manager"          # reviews the housekeeper's work
ROLE_HOUSEKEEPER = "housekeeper"  # does the chores, proves 2 of them with a photo each day
ROLE_FAMILY = "family"            # lives in the house (children, relatives): their own tasks, shopping, health
ROLES = [ROLE_ADMIN, ROLE_MANAGER, ROLE_HOUSEKEEPER, ROLE_FAMILY]

# How each role is called in the UI.
ROLE_LABELS = {
    ROLE_ADMIN: "Administrador",
    ROLE_MANAGER: "Supervisor",
    ROLE_HOUSEKEEPER: "Ama de llaves",
    ROLE_FAMILY: "Familiar",
}


# ============================================================
# HOUSEHOLDS  (each row of every other table belongs to one)
# ============================================================
# The first one: migration 0009 creates it, in new databases too. The MCP
# server's shared key (MCP_API_KEY) is this one's.
DEFAULT_HOUSEHOLD_ID = 1


def new_invite_code() -> str:
    """A random code that can't be guessed: whoever has it can open the household's login page."""
    return secrets.token_urlsafe(12)


class Household(Base):
    """
    A home, with its own people and data. See app/household_scope.py for how
    they're kept apart and app/services/household_service.py for what can be
    done with one. Nothing reads the time zone yet: they all use LOCAL_TZ.
    """
    __tablename__ = "households"

    id = Column(Integer, primary_key=True)
    name = Column(String(100), nullable=False)
    timezone = Column(String(50), nullable=False)  # IANA name, e.g. "America/Costa_Rica"
    invite_code = Column(String(32), nullable=False, unique=True, default=new_invite_code)
    created_at = Column(DateTime, default=datetime.utcnow)

    def __repr__(self):
        return f"<Household {self.name}>"


def household_column(**options) -> Column:
    """
    The household_id column of a table. New rows go to the household in use
    (an error if there's none).
    """
    return Column(Integer, ForeignKey("households.id"), nullable=False,
                  default=lambda: current_household_id(), **options)


# ============================================================
# USERS
# ============================================================
class User(InHousehold, Base):
    __tablename__ = "users"
    # Two households can each have an "Ana"; one household can't have two.
    __table_args__ = (Index("ix_users_household_id_name", "household_id", "name", unique=True),)

    id = Column(Integer, primary_key=True)
    household_id = household_column()
    name = Column(String(50), nullable=False)
    password_hash = Column(String(200), nullable=False)
    avatar_color = Column(String(20), default="blue")  # for UI badges
    # One of ROLES. Users that existed before roles were added became admins
    # (see the baseline migration, app/migrations/versions/0001_baseline.py).
    role = Column(String(20), nullable=False, default=ROLE_HOUSEKEEPER)
    # False: a profile, someone who doesn't use the app (a small child, an older
    # adult). They can't log in; their caregivers keep their health information
    # (app/services/health_service.py). Setting a password gives them an account.
    has_login = Column(Boolean, nullable=False, default=True, server_default=sa_true())
    # Deactivated users can't log in, but their history is kept.
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    # The id of the newest entry of app/changelog.py this person has seen.
    # None = they haven't seen the guide yet, so it opens on their next page
    # (see app/onboarding.py).
    news_seen = Column(Integer, nullable=True)
    # True: only this person sees their health information (the Salud page),
    # whatever each item says. See app/services/health_service.py.
    health_private = Column(Boolean, nullable=False, default=False, server_default=sa_false())

    # Relationships — let us do `user.task_logs` to get all their completions
    task_logs = relationship("TaskLog", back_populates="user")
    shopping_additions = relationship("ActiveShoppingItem", back_populates="added_by")

    # --- Password helpers (encapsulating bcrypt here keeps the rest of the code clean) ---
    def set_password(self, plain_password: str) -> None:
        """
        Hash and store the password. Never store the plain text. A profile
        that gets one becomes an account.
        Raises ValueError if it is longer than BCRYPT_MAX_PASSWORD_BYTES.
        """
        salt = bcrypt.gensalt()
        self.password_hash = bcrypt.hashpw(plain_password.encode("utf-8"), salt).decode("utf-8")
        self.has_login = True

    def check_password(self, plain_password: str) -> bool:
        """Verify a login attempt against the stored hash."""
        # Truncate to bcrypt's limit, as bcrypt < 5 did silently: hashes of
        # longer passwords created back then keep working, and an over-long
        # login attempt just fails instead of raising ValueError.
        return bcrypt.checkpw(
            plain_password.encode("utf-8")[:BCRYPT_MAX_PASSWORD_BYTES],
            self.password_hash.encode("utf-8"),
        )

    def __repr__(self):
        return f"<User {self.name} ({self.role})>"


# ============================================================
# TASKS  (the "template" — recurring rules)
# ============================================================
class Task(InHousehold, Base):
    __tablename__ = "tasks"

    id = Column(Integer, primary_key=True)
    household_id = household_column()
    name = Column(String(100), nullable=False)
    description = Column(Text, default="")

    # Frequency rules — see task_service.py for evaluation logic
    # Possible values: "once", "daily", "weekly", "specific_days"
    frequency_type = Column(String(20), nullable=False, default="once")

    # JSON config holding the details. Examples:
    #   "once":          {"date": "2026-05-01"}
    #   "daily":         {}
    #   "weekly":        {"weekday": 1}   (0=Monday, 6=Sunday)
    #   "specific_days": {"weekdays": [0, 2, 4]}  (Mon, Wed, Fri)
    frequency_config = Column(JSON, default=dict)

    is_active = Column(Boolean, default=True)  # Soft-delete flag
    created_at = Column(DateTime, default=datetime.utcnow)

    # Whose task it is. None = anyone's (shown to everyone). An assigned task
    # only shows on that person's list (admins and managers see all of them),
    # and only unassigned or housekeeper tasks are drawn for photo checks.
    assigned_to_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)

    logs = relationship("TaskLog", back_populates="task", cascade="all, delete-orphan")
    assigned_to = relationship("User")

    def __repr__(self):
        return f"<Task {self.name} ({self.frequency_type})>"


# ============================================================
# TASK_LOGS  (history of completions)
# ============================================================
class TaskLog(InHousehold, Base):
    __tablename__ = "task_logs"

    id = Column(Integer, primary_key=True)
    household_id = household_column()
    task_id = Column(Integer, ForeignKey("tasks.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    completed_at = Column(DateTime, default=datetime.utcnow, index=True)

    task = relationship("Task", back_populates="logs")
    user = relationship("User", back_populates="task_logs")


# ============================================================
# TASK_CHECKS  (tasks drawn at random each day for a quality check)
# ============================================================
class TaskCheck(InHousehold, Base):
    """
    One task picked at random to be checked on a given day.

    kind = "photo":      the housekeeper proves the task with a photo,
                         then a manager rates it.
    kind = "inspection": a manager inspects the task in person, takes a
                         photo and rates it. The housekeeper doesn't see
                         it until it has been rated.

    See app/services/check_service.py for the rules.
    """
    __tablename__ = "task_checks"
    __table_args__ = (
        # `slot` (1, 2, ...) numbers a household's checks of one kind on one day. If two
        # processes draw the same day at the same moment, the second insert
        # breaks this constraint and is rolled back, so a day is drawn once.
        UniqueConstraint("household_id", "day", "kind", "slot"),
        UniqueConstraint("day", "task_id"),  # never the same task twice a day
    )

    id = Column(Integer, primary_key=True)
    household_id = household_column()
    day = Column(Date, nullable=False, index=True)  # local calendar day (LOCAL_TZ)
    kind = Column(String(20), nullable=False)
    slot = Column(Integer, nullable=False)
    task_id = Column(Integer, ForeignKey("tasks.id"), nullable=False)

    # The photo: the housekeeper's proof, or the manager's inspection photo.
    # Path relative to data/photos/ (see app/services/photo_service.py).
    photo_path = Column(String(200), nullable=True)
    photo_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    photo_at = Column(DateTime, nullable=True)

    # The manager's review.
    rating = Column(Integer, nullable=True)  # 1-5 stars; None = not reviewed yet
    comment = Column(Text, default="")
    reviewed_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    reviewed_at = Column(DateTime, nullable=True)
    # When the housekeeper opened the review (None = not seen yet).
    seen_at = Column(DateTime, nullable=True)

    task = relationship("Task")
    photo_by = relationship("User", foreign_keys=[photo_by_user_id])
    reviewed_by = relationship("User", foreign_keys=[reviewed_by_user_id])

    def __repr__(self):
        return f"<TaskCheck {self.day} {self.kind}#{self.slot} task={self.task_id}>"


class CheckDraw(InHousehold, Base):
    """
    A day whose checks have been drawn (see check_service.ensure_daily_checks).

    Kept apart from the checks themselves, so that deleting a day's checks
    (an admin on the Revisión page) doesn't make the app draw new ones.
    """
    __tablename__ = "check_draws"

    household_id = household_column(primary_key=True)
    day = Column(Date, primary_key=True)  # local calendar day (LOCAL_TZ)
    drawn_at = Column(DateTime, default=datetime.utcnow)

    def __repr__(self):
        return f"<CheckDraw {self.day}>"


# ============================================================
# DAYS OFF  (days the housekeeper doesn't work)
# ============================================================
class DayOff(InHousehold, Base):
    """
    A day the housekeeper doesn't work: no checks are drawn, no morning
    reminder is sent, and the day doesn't count as missed in the stats.
    Admins and managers mark them on the "Días libres" page.
    """
    __tablename__ = "days_off"

    household_id = household_column(primary_key=True)
    day = Column(Date, primary_key=True)  # local calendar day (LOCAL_TZ)
    created_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    def __repr__(self):
        return f"<DayOff {self.day}>"


# ============================================================
# WORK SHIFTS  (when the housekeeper arrives and leaves)
# ============================================================
class WorkShift(InHousehold, Base):
    """
    One stretch of work of a housekeeper, from their entry to their exit.
    See app/services/shift_service.py for the rules.
    """
    __tablename__ = "work_shifts"
    __table_args__ = (Index("ix_work_shifts_user_id_started_at", "user_id", "started_at"),)

    id = Column(Integer, primary_key=True)
    household_id = household_column()
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    started_at = Column(DateTime, nullable=False)  # UTC, to the minute
    ended_at = Column(DateTime, nullable=True)     # None: still working, or the exit was forgotten
    # The admin or manager who last corrected it (or added it), and when.
    corrected_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    corrected_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    def __repr__(self):
        return f"<WorkShift user={self.user_id} {self.started_at} - {self.ended_at}>"


# ============================================================
# PUSH NOTIFICATIONS
# ============================================================
class PushSubscription(InHousehold, Base):
    """
    One phone (or browser) that turned notifications on, for one user.
    The endpoint is the address of that phone at its push service (Google,
    Apple, Mozilla); p256dh and auth encrypt the messages for it.
    See app/services/push_service.py.
    """
    __tablename__ = "push_subscriptions"

    id = Column(Integer, primary_key=True)
    household_id = household_column()
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    endpoint = Column(String(500), nullable=False, unique=True)
    p256dh = Column(String(200), nullable=False)
    auth = Column(String(100), nullable=False)
    user_agent = Column(String(300), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    def __repr__(self):
        return f"<PushSubscription user={self.user_id}>"


class AppState(InHousehold, Base):
    """Small values the app must remember across restarts (e.g. the last reminder sent)."""
    __tablename__ = "app_state"

    household_id = household_column(primary_key=True)
    key = Column(String(50), primary_key=True)
    value = Column(String(200), nullable=True)


# ============================================================
# GROCERY_ITEMS  (the "library" of all known items)
# ============================================================
class GroceryItem(InHousehold, Base):
    __tablename__ = "grocery_items"
    # Each household has its own catalog, with its own "Leche".
    __table_args__ = (Index("ix_grocery_items_household_id_name", "household_id", "name", unique=True),)

    id = Column(Integer, primary_key=True)
    household_id = household_column()
    name = Column(String(100), nullable=False)
    category = Column(String(50), default="Food")  # Food, Groceries, House, Pet, etc.

    # The magic field — drives the "most-bought first" sorting
    purchase_count = Column(Integer, default=0)
    last_purchased_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    shopping_entries = relationship("ActiveShoppingItem", back_populates="item")

    def __repr__(self):
        return f"<GroceryItem {self.name} (bought {self.purchase_count}x)>"


# ============================================================
# ACTIVE_SHOPPING_LIST  (current pending list)
# ============================================================
class ActiveShoppingItem(InHousehold, Base):
    __tablename__ = "active_shopping_list"

    id = Column(Integer, primary_key=True)
    household_id = household_column()
    item_id = Column(Integer, ForeignKey("grocery_items.id"), nullable=False)
    added_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)

    added_at = Column(DateTime, default=datetime.utcnow)
    is_purchased = Column(Boolean, default=False, index=True)
    purchased_at = Column(DateTime, nullable=True)
    # Quantity or details for this time, e.g. "2 L, sin lactosa" (optional)
    note = Column(String(100), nullable=True)

    item = relationship("GroceryItem", back_populates="shopping_entries")
    added_by = relationship("User", back_populates="shopping_additions")

# ============================================================
# AGENT KEYS  (each person's AI agent talks to the MCP server with its own key)
# ============================================================
class AgentKey(InHousehold, Base):
    """
    A personal key for the MCP server: whoever uses it acts as this user,
    with this user's role (see app/services/agent_key_service.py). Only a
    hash is kept: the key itself is shown once, when it's made.
    """
    __tablename__ = "agent_keys"

    id = Column(Integer, primary_key=True)
    household_id = household_column()
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    label = Column(String(50), nullable=False)               # "Claude en mi teléfono"
    key_hash = Column(String(64), nullable=False, unique=True)  # sha256 of the key, in hex
    hint = Column(String(20), nullable=False)                # its first characters, to tell keys apart
    created_at = Column(DateTime, default=datetime.utcnow)
    last_used_at = Column(DateTime, nullable=True)
    revoked_at = Column(DateTime, nullable=True)             # set: the key no longer works

    user = relationship("User")

    def __repr__(self):
        return f"<AgentKey {self.hint}… of user {self.user_id}>"


class Invite(InHousehold, Base):
    """
    A one-use link to create an account (see app/services/invite_service.py).
    Only a hash of its token is kept. closed_at: used or cancelled.
    """
    __tablename__ = "invites"

    id = Column(Integer, primary_key=True)
    household_id = household_column()
    label = Column(String(50), nullable=False)                    # who it's for: "Carmen, enfermera"
    token_hash = Column(String(64), nullable=False, unique=True)  # sha256 of the token, in hex
    created_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    expires_at = Column(DateTime, nullable=False)
    closed_at = Column(DateTime, nullable=True)


# ============================================================
# HEALTH  (the Salud page: treatments and ailments of each person)
# ============================================================
# Who wrote an entry: the person in the app, or their agent through the MCP server.
SOURCE_APP = "app"
SOURCE_AGENT = "agent"

# What a treatment is: prescribed for an ailment, or a supplement taken daily
# (on a nutritionist's advice or one's own choice).
KIND_MEDICAL = "medical"
KIND_SUPPLEMENT = "supplement"


class Treatment(InHousehold, Base):
    """
    A medical treatment or a supplement (`kind`) of one person: what they
    take, how much and how often.
    It's current from start_date (None: already going) to end_date (None:
    no planned end). See app/services/health_service.py.
    """
    __tablename__ = "treatments"

    id = Column(Integer, primary_key=True)
    household_id = household_column()
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    kind = Column(String(12), nullable=False, default=KIND_MEDICAL)  # KIND_MEDICAL or KIND_SUPPLEMENT
    name = Column(String(100), nullable=False)        # "Amoxicilina 500 mg"
    dose = Column(String(100), nullable=False, default="")       # "1 cápsula"
    schedule = Column(String(200), nullable=False, default="")   # "Cada 8 horas, con comida"
    reason = Column(String(200), nullable=False, default="")     # what it's for
    start_date = Column(Date, nullable=True)
    end_date = Column(Date, nullable=True)
    notes = Column(Text, nullable=False, default="")
    private = Column(Boolean, nullable=False, default=False)     # only its owner sees it
    source = Column(String(10), nullable=False, default=SOURCE_APP)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow)
    # The times of day of each dose, local time, sorted: ["08:00", "20:00"].
    # Empty: no fixed times (as needed, or described only in `schedule`).
    dose_times = Column(JSON, nullable=False, default=list)
    # Send a notification at each dose time, if it hasn't been taken yet.
    reminders = Column(Boolean, nullable=False, default=True)
    # Since when dose_times are the current ones (UTC): the history counts
    # missed doses only from here on.
    dose_times_since = Column(DateTime, nullable=False, default=datetime.utcnow)
    # How many units (tablets, ml...) are left, None if nobody counts them,
    # and how many each dose uses. Taking a dose lowers the count.
    stock = Column(Float, nullable=True)
    units_per_dose = Column(Float, nullable=False, default=1)
    # The low-stock notification was already sent (off again after a refill).
    low_stock_alerted = Column(Boolean, nullable=False, default=False)

    user = relationship("User")
    # The ailments it was prescribed or taken for, newest first
    ailments = relationship("Ailment", secondary="ailment_treatments", back_populates="treatments",
                            order_by="Ailment.started_on.desc(), Ailment.id.desc()")

    def __repr__(self):
        return f"<Treatment {self.name} of user {self.user_id}>"


class DoseLog(InHousehold, Base):
    """
    One dose taken, or skipped on purpose (`skipped`). `slot` is the dose time it was for ("08:00"); None for
    an extra dose, outside the dose times (a medicine taken as needed).
    """
    __tablename__ = "dose_logs"
    __table_args__ = (
        # A dose time is taken once a day. (Extra doses, slot None, can repeat:
        # SQLite doesn't count NULLs as equal.)
        UniqueConstraint("treatment_id", "day", "slot"),
    )

    id = Column(Integer, primary_key=True)
    household_id = household_column()
    treatment_id = Column(Integer, ForeignKey("treatments.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    day = Column(Date, nullable=False, index=True)    # local calendar day (LOCAL_TZ)
    slot = Column(String(5), nullable=True)
    taken_at = Column(DateTime, nullable=False, default=datetime.utcnow)  # if skipped, when it was marked
    source = Column(String(10), nullable=False, default=SOURCE_APP)
    # The caregiver who marked it; None: the person themselves (or their agent).
    marked_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    skipped = Column(Boolean, nullable=False, default=False)
    units_used = Column(Float, nullable=True)  # what it took from the treatment's stock, to give back on undo

    def __repr__(self):
        return f"<DoseLog treatment={self.treatment_id} {self.day} {self.slot or 'extra'}>"


class DoseReminder(InHousehold, Base):
    """A dose time that was already reminded: each one is sent once (app/services/push_service.py)."""
    __tablename__ = "dose_reminders"

    treatment_id = Column(Integer, ForeignKey("treatments.id"), primary_key=True)
    day = Column(Date, primary_key=True)
    slot = Column(String(5), primary_key=True)
    household_id = household_column()
    sent_at = Column(DateTime, default=datetime.utcnow)


class MissedDoseAlert(InHousehold, Base):
    """A dose not marked in time that the person's caregivers were told about: once each."""
    __tablename__ = "missed_dose_alerts"

    treatment_id = Column(Integer, ForeignKey("treatments.id"), primary_key=True)
    day = Column(Date, primary_key=True)
    slot = Column(String(5), primary_key=True)
    household_id = household_column()
    sent_at = Column(DateTime, default=datetime.utcnow)


class Caregiver(InHousehold, Base):
    """
    `caregiver_id` looks after `person_id`: they see the person's health
    information, mark their doses and hear about missed ones. The person
    names them. See app/services/health_service.py.
    """
    __tablename__ = "caregivers"

    person_id = Column(Integer, ForeignKey("users.id"), primary_key=True)
    caregiver_id = Column(Integer, ForeignKey("users.id"), primary_key=True)
    household_id = household_column()
    created_at = Column(DateTime, default=datetime.utcnow)


class Ailment(InHousehold, Base):
    """
    Something one person felt or had (a headache, the flu, back pain), from
    started_on to ended_on (None: still going).
    """
    __tablename__ = "ailments"

    id = Column(Integer, primary_key=True)
    household_id = household_column()
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    name = Column(String(100), nullable=False)        # "Dolor de cabeza"
    started_on = Column(Date, nullable=False)
    ended_on = Column(Date, nullable=True)
    severity = Column(Integer, nullable=True)         # 1 leve, 2 moderada, 3 fuerte; None = not said
    notes = Column(Text, nullable=False, default="")
    private = Column(Boolean, nullable=False, default=False)     # only its owner sees it
    source = Column(String(10), nullable=False, default=SOURCE_APP)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow)

    user = relationship("User")
    # What was prescribed or taken for it, in the order it was started
    treatments = relationship("Treatment", secondary="ailment_treatments", back_populates="ailments",
                              order_by="Treatment.start_date, Treatment.id")

    def __repr__(self):
        return f"<Ailment {self.name} of user {self.user_id}>"


class AilmentTreatment(InHousehold, Base):
    """
    This treatment was prescribed or taken for this ailment. Many to many: an
    ailment can need several medicines, and the same one can serve again.
    SQLAlchemy keeps the rows, through Ailment.treatments and Treatment.ailments.
    """
    __tablename__ = "ailment_treatments"

    ailment_id = Column(Integer, ForeignKey("ailments.id"), primary_key=True)
    treatment_id = Column(Integer, ForeignKey("treatments.id"), primary_key=True, index=True)
    household_id = household_column()


# What a vital sign measures.
VITAL_PRESSURE = "pressure"
VITAL_GLUCOSE = "glucose"
VITAL_WEIGHT = "weight"
VITAL_TEMPERATURE = "temperature"


class VitalSign(InHousehold, Base):
    """
    One measurement of one person: blood pressure, glucose, weight or
    temperature (`kind`). See app/services/vitals_service.py.
    """
    __tablename__ = "vital_signs"
    __table_args__ = (Index("ix_vital_signs_user_id_kind_measured_at", "user_id", "kind", "measured_at"),)

    id = Column(Integer, primary_key=True)
    household_id = household_column()
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    kind = Column(String(12), nullable=False)
    measured_at = Column(DateTime, nullable=False)    # UTC
    value = Column(Float, nullable=False)             # for the pressure, the systolic ("la alta")
    value2 = Column(Float, nullable=True)             # only for the pressure: the diastolic ("la baja")
    unit = Column(String(10), nullable=False)         # as it was typed: a weight can be in kg or lb
    moment = Column(String(12), nullable=True)        # only for glucose: "fasting" or "after_meal"
    notes = Column(String(300), nullable=False, default="")
    private = Column(Boolean, nullable=False, default=False)     # only its owner sees it, not their caregivers
    source = Column(String(10), nullable=False, default=SOURCE_APP)
    # The caregiver who noted it; None: the person themselves (or their agent).
    noted_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow)

    def __repr__(self):
        return f"<VitalSign {self.kind} {self.value:g} of user {self.user_id}>"
