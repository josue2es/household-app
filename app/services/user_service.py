"""
User service — account management for the admin's "Usuarios" page.

From the web, admins manage manager, housekeeper and family accounts only
(MANAGED_ROLES). Admin accounts are managed with the Admin CLI
(`python -m app.admin`), so nobody can lock the admins out from the web.
"""
import secrets

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.household_scope import household_id
from app.models import (
    BCRYPT_MAX_PASSWORD_BYTES, ROLE_ADMIN, ROLE_FAMILY, ROLE_HOUSEKEEPER, ROLE_MANAGER,
    ActiveShoppingItem, AppState, PushSubscription, TaskLog, User,
)

MANAGED_ROLES = [ROLE_MANAGER, ROLE_HOUSEKEEPER, ROLE_FAMILY]

MIN_PASSWORD_LENGTH = 6
MAX_NAME = 50  # the column's size in app/models.py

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


def next_user_id(db: Session) -> int:
    """
    An id no user ever had. SQLite would give the last user's id again after
    they're deleted, and the new person would inherit what still points to it:
    the old phone's login and notifications, and the history of tasks.
    Use it wherever a user is created.
    Ids are shared by every household, so it looks in all of them.
    """
    deleted = db.query(AppState.value).filter(AppState.key == LAST_DELETED_ID_KEY)
    used = [int(value) for (value,) in deleted.execution_options(all_households=True)]
    # The other tables cover users deleted before that id was remembered.
    for column in (User.id, PushSubscription.user_id, TaskLog.user_id, ActiveShoppingItem.added_by_user_id):
        used.append(db.query(func.max(column)).execution_options(all_households=True).scalar() or 0)
    return max(used) + 1


def remember_deleted_id(db: Session, user_id: int) -> None:
    """Call it when deleting a user, so next_user_id never gives their id to someone else."""
    state = db.get(AppState, {"household_id": household_id(), "key": LAST_DELETED_ID_KEY})
    if state is None:
        state = AppState(key=LAST_DELETED_ID_KEY, value="0")
        db.add(state)
    state.value = str(max(int(state.value), user_id))


def _free_name(db: Session, name: str, user_id: int | None = None) -> str:
    """The name without outer spaces, if nobody else (but user_id) has it. Raises ValueError."""
    name = name.strip()
    if not name:
        raise ValueError("Escribe un nombre")
    if len(name) > MAX_NAME:
        raise ValueError(f"El nombre puede tener hasta {MAX_NAME} caracteres")
    if db.query(User).filter(func.lower(User.name) == name.lower(), User.id != user_id).first():
        raise ValueError(f"Ya existe alguien llamado '{name}' (puede estar desactivado)")
    return name


def create_profile(db: Session, name: str) -> User:
    """Someone who doesn't use the app: no login, nor a password anyone knows. Raises ValueError."""
    name = _free_name(db, name)
    user_id = next_user_id(db)
    user = User(id=user_id, name=name, role=ROLE_FAMILY,
                avatar_color=AVATAR_COLORS[user_id % len(AVATAR_COLORS)], is_active=True)
    user.set_password(secrets.token_urlsafe(32))
    user.has_login = False
    db.add(user)
    db.flush()
    return user


def rename_profile(db: Session, user: User, name: str) -> None:
    user.name = _free_name(db, name, user.id)


def create_user(db: Session, name: str, role: str, avatar_color: str, password: str) -> User:
    """Create a manager, housekeeper or family account. Raises ValueError with a message for the user."""
    if role not in MANAGED_ROLES:
        raise ValueError("Rol no válido")
    return _create_user(db, name, role, avatar_color, password)


def create_first_admin(db: Session, name: str, password: str) -> User:
    """The admin a new household starts with (household_service.create_household). Raises ValueError."""
    return _create_user(db, name, ROLE_ADMIN, "indigo", password)


def _create_user(db: Session, name: str, role: str, avatar_color: str, password: str) -> User:
    name = _free_name(db, name)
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
