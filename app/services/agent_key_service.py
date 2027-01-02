"""
Each person's agent keys: how an AI agent tells the MCP server whose agent it is.

A key is a long random text, shown once when it's made (on the Salud page or
with the Admin CLI). The agent sends it as `Authorization: Bearer <key>`;
the MCP server looks it up here and then acts as that person, with that
person's role (see app/mcp_server.py). Only a hash of the key is stored, so
a copy of the database doesn't hold working keys.

Why sha256 and not bcrypt, as for passwords? A key is 32 random bytes:
nobody can guess it, so a slow hash adds nothing, and every MCP request
looks one up.
"""
import hashlib
import secrets
from datetime import datetime

from sqlalchemy.orm import Session

from app.models import AgentKey, User

KEY_PREFIX = "hogar_"
MAX_LABEL = 50
# How many characters of the key are kept to tell keys apart ("hogar_Ab3x…")
HINT_LENGTH = len(KEY_PREFIX) + 4


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def create_key(db: Session, user_id: int, label: str) -> tuple[AgentKey, str]:
    """
    Make a new key for this person. Returns (the stored key, the key itself):
    show the key once, it can't be read back later.
    Raises ValueError with a message for the user.
    """
    label = label.strip()
    if not label:
        raise ValueError("Ponle un nombre a la clave (por ejemplo, «Claude en mi teléfono»)")
    if len(label) > MAX_LABEL:
        raise ValueError(f"El nombre puede tener hasta {MAX_LABEL} caracteres")
    user = db.get(User, user_id)
    if user is None or not user.is_active or not user.has_login:
        raise ValueError("Usuario no encontrado")

    key = KEY_PREFIX + secrets.token_urlsafe(32)
    stored = AgentKey(user_id=user_id, label=label, key_hash=_hash(key), hint=key[:HINT_LENGTH])
    db.add(stored)
    db.flush()
    return stored, key


def user_for_key(db: Session, key: str | None, *, touch: bool = True) -> User | None:
    """
    The active person this key belongs to, or None (unknown, revoked, or the
    person was deactivated). With `touch`, remembers when it was last used.
    The key says whose household it is, so give it a get_db(ALL_HOUSEHOLDS).
    """
    if not key or not key.startswith(KEY_PREFIX):
        return None
    stored = db.query(AgentKey).filter(AgentKey.key_hash == _hash(key)).first()
    if stored is None or stored.revoked_at is not None:
        return None
    user = db.get(User, stored.user_id)
    if user is None or not user.is_active:
        return None
    if touch:
        now = datetime.utcnow()
        # Once a minute is enough to say "used today", and saves a write per request.
        if stored.last_used_at is None or (now - stored.last_used_at).total_seconds() > 60:
            stored.last_used_at = now
    return user


def list_keys(db: Session, user_id: int | None = None, *, include_revoked: bool = False) -> list[AgentKey]:
    """This person's keys (everyone's when user_id is None), newest first."""
    q = db.query(AgentKey)
    if user_id is not None:
        q = q.filter(AgentKey.user_id == user_id)
    if not include_revoked:
        q = q.filter(AgentKey.revoked_at.is_(None))
    return q.order_by(AgentKey.created_at.desc(), AgentKey.id.desc()).all()


def revoke_key(db: Session, key_id: int, user_id: int | None = None) -> AgentKey:
    """
    Stop a key from working, right away. With `user_id`, only that person's
    own key (the Salud page); without it, anyone's (the Admin CLI).
    """
    stored = db.get(AgentKey, key_id)
    if stored is None or (user_id is not None and stored.user_id != user_id):
        raise ValueError("Clave no encontrada")
    if stored.revoked_at is None:
        stored.revoked_at = datetime.utcnow()
    return stored
