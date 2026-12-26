"""
User service — account management for the admin's "Usuarios" page.

From the web, admins manage manager, housekeeper and family accounts only
(MANAGED_ROLES). Admin accounts are managed with the Admin CLI
(`python -m app.admin`), so nobody can lock the admins out from the web.
"""
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import (
    BCRYPT_MAX_PASSWORD_BYTES, DEFAULT_HOUSEHOLD_ID, ROLE_FAMILY, ROLE_HOUSEKEEPER, ROLE_MANAGER,
    ActiveShoppingItem, AppState, PushSubscription, TaskLog, User,
)

MANAGED_ROLES = [ROLE_MANAGER, ROLE_HOUSEKEEPER, ROLE_FAMILY]

MIN_PASSWORD_LENGTH = 6

# app_state: the highest id of a deleted user (see next_user_id)
LAST_DELETED_ID_KEY = "last_deleted_user_id"

# Quasar avatar colors that look reasonable (also used by the Admin CLI)
AVATAR_COLORS = ["red", "pink", "purple", "deep-purple", "indigo", "blue",
                 "light-blue", "cyan", "teal", "green", "amber", "orange"]


def password_problem(password: str) -> str | None:
    """Why a password can't be used (in Spanish), or None if it's fine."""
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"La contraseña debe tener al menos {MIN_PASSWORD_LENGTH} caracteres"
    if len(password.encode("utf-8")) > BCRYPT_MAX_PASSWORD_BYTES:
        return "La contraseña es demasiado larga"
    return None


def list_users(db: Session) -> list[User]:
    """All users: active first, then by name."""
    return db.query(User).order_by(User.is_active.desc(), User.name).all()


def _last_deleted_id(db: Session) -> AppState | None:
    # Ids are shared by every household, so this is kept once, under household 1.
    return db.get(AppState, {"household_id": DEFAULT_HOUSEHOLD_ID, "key": LAST_DELETED_ID_KEY})


def next_user_id(db: Session) -> int:
    """
    An id no user ever had. SQLite would give the last user's id again after
    they're deleted, and the new person would inherit what still points to it:
    the old phone's login and notifications, and the history of tasks.
    Use it wherever a user is created.
    """
    state = _last_deleted_id(db)
    used = [int(state.value) if state is not None else 0]
    # The other tables cover users deleted before that id was remembered.
    for column in (User.id, PushSubscription.user_id, TaskLog.user_id, ActiveShoppingItem.added_by_user_id):
        used.append(db.query(func.max(column)).scalar() or 0)
    return max(used) + 1


def remember_deleted_id(db: Session, user_id: int) -> None:
    """Call it when deleting a user, so next_user_id never gives their id to someone else."""
    state = _last_deleted_id(db)
    if state is None:
        state = AppState(household_id=DEFAULT_HOUSEHOLD_ID, key=LAST_DELETED_ID_KEY, value="0")
        db.add(state)
    state.value = str(max(int(state.value), user_id))


def create_user(db: Session, name: str, role: str, avatar_color: str, password: str) -> User:
    """Create a manager, housekeeper or family account. Raises ValueError with a message for the user."""
    name = name.strip()
    if not name:
        raise ValueError("Escribe un nombre")
    if role not in MANAGED_ROLES:
        raise ValueError("Rol no válido")
    if db.query(User).filter(func.lower(User.name) == name.lower()).first():
        raise ValueError(f"Ya existe un usuario llamado '{name}'")
    problem = password_problem(password)
    if problem:
        raise ValueError(problem)

    user = User(id=next_user_id(db), name=name, role=role, avatar_color=avatar_color, is_active=True)
    user.set_password(password)
    db.add(user)
    db.flush()
    return user


def set_password(db: Session, user_id: int, password: str) -> None:
    problem = password_problem(password)
    if problem:
        raise ValueError(problem)
    _managed_user(db, user_id).set_password(password)


def set_role(db: Session, user_id: int, role: str) -> None:
    if role not in MANAGED_ROLES:
        raise ValueError("Rol no válido")
    _managed_user(db, user_id).role = role


def set_active(db: Session, user_id: int, active: bool) -> None:
    """Deactivated users can't log in (and are logged out); their history is kept."""
    _managed_user(db, user_id).is_active = active


def _managed_user(db: Session, user_id: int) -> User:
    user = db.get(User, user_id)
    if user is None or user.role not in MANAGED_ROLES:
        raise ValueError("Este usuario no se puede modificar desde aquí")
    return user


# ---------- The guide and the news (app/onboarding.py) ----------

def mark_news_seen(db: Session, user_id: int, entry_id: int) -> None:
    """
    Remember that this person has seen the guide and the news up to `entry_id`
    (an id of app/changelog.py). It never goes back, so a phone that still
    shows an older page can't make the news show up again.
    """
    user = db.get(User, user_id)
    if user is not None and (user.news_seen is None or user.news_seen < entry_id):
        user.news_seen = entry_id
