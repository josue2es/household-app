"""One-use links to create an account (app/services/invite_service.py)."""
from datetime import datetime, timedelta

import pytest

from app import auth
from app.database import get_db
from app.models import ROLE_ADMIN, ROLE_FAMILY, ROLE_HOUSEKEEPER, ROLE_MANAGER, Invite, User
from app.services import invite_service as inv


@pytest.fixture
def token(users) -> str:
    with get_db() as db:
        return inv.create_invite(db, users[ROLE_ADMIN], "Carmen, cuidadora")[1]


def accept(token, name="Carmen", password="secret123", now=None):
    with get_db() as db:
        return inv.accept_invite(db, token, name, password, now).id


@pytest.mark.parametrize("role", [ROLE_MANAGER, ROLE_HOUSEKEEPER])
def test_only_admins_invite(users, role):
    with get_db() as db, pytest.raises(ValueError, match="administrador"):
        inv.create_invite(db, users[role], "Carmen")


def test_it_creates_a_family_account_once(token):
    user_id = accept(token)
    user = auth.authenticate("Carmen", "secret123")
    assert (user["id"], user["role"]) == (user_id, ROLE_FAMILY)
    with pytest.raises(ValueError, match="ya no sirve"):
        accept(token, "Otra")
    with get_db() as db:
        assert inv.pending_invites(db) == [] and db.query(User).count() == 4


def test_only_the_hash_is_stored(token):
    with get_db() as db:
        invite = db.query(Invite).one()
        assert token not in (invite.token_hash, invite.label) and len(token) > 40
        assert inv.find_invite(db, invite.token_hash) is None


@pytest.mark.parametrize("name, password", [("", "secret123"), ("rosa", "secret123"), ("Carmen", "corta")])
def test_a_mistake_does_not_use_it_up(token, name, password):
    with pytest.raises(ValueError):
        accept(token, name, password)
    assert accept(token)


def test_it_expires(token):
    with pytest.raises(ValueError, match="ya no sirve"):
        accept(token, now=datetime.utcnow() + inv.VALID_FOR + timedelta(minutes=1))


def test_a_cancelled_or_unknown_one_does_not_work(token):
    with get_db() as db:
        inv.cancel_invite(db, inv.pending_invites(db)[0].id)
    for bad in (token, "", "nope"):
        with pytest.raises(ValueError, match="ya no sirve"):
            accept(bad)


@pytest.mark.parametrize("change", [{"is_active": False}, {"role": ROLE_MANAGER}])
def test_it_dies_with_its_admin(users, token, change):
    with get_db() as db:
        for field, value in change.items():
            setattr(db.get(User, users[ROLE_ADMIN]), field, value)
    with pytest.raises(ValueError, match="ya no sirve"):
        accept(token)
    with get_db() as db:
        assert inv.pending_invites(db) == []
