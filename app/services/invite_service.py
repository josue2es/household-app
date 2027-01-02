"""
Invites: a link an admin sends so someone (a caregiver, say) creates their
own account, choosing their name and password.

There's no open sign-up: whoever has an account sees data of the house. So
each link holds a long random text nobody can guess, works once, expires,
can be cancelled, and stops working if the admin who made it is no longer
one. As with the agent keys, only its hash is stored. The account is always
a Familiar (the role that sees the least); an admin can change it later.

Opening the link doesn't use it up (messaging apps open links to preview
them): only creating the account does.
"""
import hashlib
import secrets
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.database import get_db
from app.household_scope import ALL_HOUSEHOLDS
from app.models import ROLE_ADMIN, ROLE_FAMILY, Invite, User
from app.services.user_service import AVATAR_COLORS, create_user, next_user_id

VALID_FOR = timedelta(days=3)
MAX_LABEL = 50
NOT_VALID = "Este enlace ya no sirve: se usó, venció o lo anularon. Pide otro a quien te invitó."


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _active_admin(db: Session, user_id: int) -> User | None:
    user = db.get(User, user_id)
    return user if user is not None and user.is_active and user.role == ROLE_ADMIN else None


def create_invite(db: Session, admin_id: int, label: str) -> tuple[Invite, str]:
    """A new invite and its token: it can't be read back later. label: who it's for. Raises ValueError."""
    admin = _active_admin(db, admin_id)
    if admin is None:
        raise ValueError("Solo un administrador puede invitar")
    label = label.strip()
    if not label:
        raise ValueError("Escribe para quién es")
    if len(label) > MAX_LABEL:
        raise ValueError(f"Hasta {MAX_LABEL} caracteres")
    token = secrets.token_urlsafe(32)
    now = datetime.utcnow()
    invite = Invite(label=label, token_hash=_hash(token),
                    created_by_user_id=admin.id, created_at=now, expires_at=now + VALID_FOR)
    db.add(invite)
    db.flush()
    return invite, token


def household_of_invite(token: str) -> int | None:
    """Which household this link is for, or None if it can't be used. Use its data for the rest."""
    with get_db(ALL_HOUSEHOLDS) as db:
        invite = find_invite(db, token)
        return invite.household_id if invite is not None else None


def _open(db: Session, now: datetime | None = None):
    return db.query(Invite).filter(Invite.closed_at.is_(None), Invite.expires_at > (now or datetime.utcnow()))


def find_invite(db: Session, token: str, now: datetime | None = None) -> Invite | None:
    """The invite of this token, if it can still be used."""
    invite = _open(db, now).filter(Invite.token_hash == _hash(token)).first()
    return invite if invite is not None and _active_admin(db, invite.created_by_user_id) else None


def pending_invites(db: Session) -> list[Invite]:
    """The invites that can still be used, newest first."""
    return [i for i in _open(db).order_by(Invite.id.desc()) if _active_admin(db, i.created_by_user_id)]


def cancel_invite(db: Session, invite_id: int) -> None:
    invite = db.get(Invite, invite_id)
    if invite is not None and invite.closed_at is None:
        invite.closed_at = datetime.utcnow()


def accept_invite(db: Session, token: str, name: str, password: str, now: datetime | None = None) -> User:
    """
    Create the account and use the invite up. Raises ValueError with a message
    for the person; if so, get_db undoes it all and the link still works.
    """
    invite = find_invite(db, token, now)
    # Checked again while closing it: of two people using it at once, only one gets in
    if invite is None or not (db.query(Invite).filter(Invite.id == invite.id, Invite.closed_at.is_(None))
                              .update({"closed_at": datetime.utcnow()})):
        raise ValueError(NOT_VALID)
    color = AVATAR_COLORS[next_user_id(db) % len(AVATAR_COLORS)]
    return create_user(db, name, ROLE_FAMILY, color, password)
