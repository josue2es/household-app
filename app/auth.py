"""
Authentication helpers.

We use NiceGUI's `app.storage.user` for session storage — it's a
per-browser dictionary that persists across page reloads.

The session only remembers *who* is logged in. Their role and whether
their account is still active are read from the database on every page
load (see `current_user`), so an admin's changes take effect right away.

Too many wrong passwords lock that user out from that address for a while
(see `login_wait`), so nobody can guess a password by trying them all.
"""
import logging
from datetime import datetime, timedelta

from nicegui import app
from app.database import get_db
from app.household_scope import ALL_HOUSEHOLDS, current_household, household_id, set_session_source
from app.models import Household, User, ROLE_ADMIN, ROLE_FAMILY, ROLE_MANAGER, ROLE_HOUSEKEEPER

log = logging.getLogger("household.auth")

# After this many wrong passwords within LOCKOUT, the same user can't log in
# from the same address until LOCKOUT has passed since the last attempt.
MAX_FAILED_LOGINS = 5
LOCKOUT = timedelta(minutes=15)

# (household, user name in lowercase, address) -> times of recent wrong passwords.
# Kept in memory: a restart forgets them, which is fine for a household app.
_failed_logins: dict[tuple[int, str, str], list[datetime]] = {}

# The page each role lands on after logging in.
HOME_PAGES = {
    ROLE_ADMIN: "/tasks",
    ROLE_MANAGER: "/review",
    ROLE_HOUSEKEEPER: "/tasks",
    ROLE_FAMILY: "/tasks",
}


def login(user_data: dict) -> None:
    """Mark the user as logged in for this browser session."""
    app.storage.user["user_id"] = user_data["id"]
    app.storage.user["user_name"] = user_data["name"]
    app.storage.user["avatar_color"] = user_data["avatar_color"]


def logout() -> None:
    """Clear the session. What's the phone's, not the person's, stays: light/dark, and whose login page it opens."""
    remember_household(_session_household_code())
    kept = {key: app.storage.user.get(key) for key in ("theme", "household_code")}
    app.storage.user.clear()
    app.storage.user.update({key: value for key, value in kept.items() if value})


# ---------- Whose data this browser sees (app/household_scope.py) ----------

def _session_household() -> int | None:
    """The household of the person logged in on this browser. None: nobody, or not inside a web request."""
    try:
        user_id = current_user_id()
    except RuntimeError:  # a background job: there's no browser
        return None
    if user_id is None:
        return None
    with get_db(ALL_HOUSEHOLDS) as db:
        return db.query(User.household_id).filter(User.id == user_id).scalar()


set_session_source(_session_household)


def _session_household_code() -> str | None:
    household = _session_household()
    if household is None:
        return None
    with get_db(ALL_HOUSEHOLDS) as db:
        return db.get(Household, household).invite_code


def remember_household(code: str | None) -> None:
    """This browser's login page is this household's from now on (household_service.login_household)."""
    if code:
        app.storage.user["household_code"] = code


def remembered_household() -> str | None:
    return app.storage.user.get("household_code")


def is_authenticated() -> bool:
    return current_user() is not None


def current_user_id() -> int | None:
    return app.storage.user.get("user_id")


def current_user_name() -> str | None:
    return app.storage.user.get("user_name")


def current_avatar_color() -> str:
    return app.storage.user.get("avatar_color", "blue")


def current_user() -> dict | None:
    """
    The logged-in user as a dict (id, name, avatar_color, role), or None
    if nobody is logged in or their account was deleted or deactivated.
    """
    user_id = current_user_id()
    if user_id is None or current_household() is None:
        return None
    with get_db() as db:
        user = db.get(User, user_id)
        if user is None or not user.is_active:
            return None
        return _user_dict(user)


def home_page(role: str) -> str:
    return HOME_PAGES.get(role, "/tasks")


def authenticate(username: str, password: str, household: int | None = None) -> dict | None:
    """
    Verify credentials in this household (the one in use, if not given):
    another one can have someone with the same name. Returns a dict of user data on success, None on failure.

    Why a dict instead of the User object? Because the DB session closes
    at the end of this function. If we returned the User object, accessing
    user.id later would crash with DetachedInstanceError — the object is
    no longer connected to a session that can load its data.
    """
    with get_db(household) as db:
        user = db.query(User).filter(User.name == username, User.is_active.is_(True),
                                     User.has_login.is_(True)).first()
        if user and user.check_password(password):
            # Copy what we need INTO A PLAIN DICT while session is still open
            return _user_dict(user)
    return None


def _user_dict(user: User) -> dict:
    return {
        "id": user.id,
        "name": user.name,
        "avatar_color": user.avatar_color,
        "role": user.role,
        "news_seen": user.news_seen,  # the guide and the news (app/onboarding.py)
    }


def list_users(household: int | None = None) -> list[tuple[int, str, str]]:
    """For a household's login page: returns [(id, name, color), ...] of active users (not the profiles)."""
    with get_db(household) as db:
        users = db.query(User).filter(User.is_active.is_(True), User.has_login.is_(True)).order_by(User.name).all()
        return [(u.id, u.name, u.avatar_color) for u in users]


# ---------- Too many wrong passwords ----------

def client_address(request) -> str:
    """
    The visitor's IP address. Behind a reverse proxy on this machine (Caddy,
    see the README) every request comes from 127.0.0.1, and the proxy appends
    the peer address to the right of X-Forwarded-For. Taking the rightmost
    entry ensures a client cannot spoof the header to bypass the lockout.
    """
    host = request.client.host if request.client else "unknown"
    if host in ("127.0.0.1", "::1"):
        forwarded = request.headers.get("x-forwarded-for", "")
        parts = [p.strip() for p in forwarded.split(",") if p.strip()]
        if parts:
            return parts[-1]
    return host


def _recent_failures(key: tuple[int, str, str], now: datetime) -> list[datetime]:
    recent = [t for t in _failed_logins.get(key, []) if now - t < LOCKOUT]
    if recent:
        _failed_logins[key] = recent
    else:
        _failed_logins.pop(key, None)
    return recent


def _failures_key(username: str, address: str, household: int | None) -> tuple[int, str, str]:
    return (household or household_id(), username.lower(), address)


def login_wait(username: str, address: str, now: datetime | None = None, *,
               household: int | None = None) -> timedelta | None:
    """How long this user must wait to try again from this address, or None if they can try now."""
    now = now or datetime.now()
    recent = _recent_failures(_failures_key(username, address, household), now)
    if len(recent) >= MAX_FAILED_LOGINS:
        return recent[-1] + LOCKOUT - now
    return None


def record_failed_login(username: str, address: str, now: datetime | None = None, *,
                        household: int | None = None) -> int:
    """Count a wrong password. Returns how many attempts are left before the lock."""
    now = now or datetime.now()
    key = _failures_key(username, address, household)
    recent = _recent_failures(key, now) + [now]
    _failed_logins[key] = recent
    if len(recent) == MAX_FAILED_LOGINS:
        log.warning("Login for %r locked for %d minutes after %d wrong passwords from %s",
                    username, LOCKOUT.seconds // 60, MAX_FAILED_LOGINS, address)
    return max(0, MAX_FAILED_LOGINS - len(recent))


def clear_failed_logins(username: str, address: str, *, household: int | None = None) -> None:
    """After a successful login, start counting from zero again."""
    _failed_logins.pop(_failures_key(username, address, household), None)
