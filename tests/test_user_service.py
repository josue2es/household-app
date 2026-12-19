"""Accounts the admin manages from the Usuarios page, and logging in."""
import pytest

from app import auth
from app.database import get_db
from app.models import ROLE_ADMIN, ROLE_HOUSEKEEPER, ROLE_MANAGER, User
from app.services import user_service as us


def create(name="Lucía", role=ROLE_HOUSEKEEPER, password="secret123"):
    with get_db() as db:
        return us.create_user(db, name, role, "teal", password).id


def test_create_and_log_in():
    create()
    assert auth.authenticate("Lucía", "secret123")["role"] == ROLE_HOUSEKEEPER
    assert auth.authenticate("Lucía", "wrong") is None


@pytest.mark.parametrize("name, role, password, message", [
    ("", ROLE_HOUSEKEEPER, "secret123", "nombre"),
    ("Lucía", ROLE_ADMIN, "secret123", "Rol no válido"),
    ("Lucía", ROLE_HOUSEKEEPER, "123", "al menos"),
    ("Lucía", ROLE_HOUSEKEEPER, "ñ" * 40, "demasiado larga"),  # 80 bytes > bcrypt's 72
])
def test_create_rejects(name, role, password, message):
    with pytest.raises(ValueError, match=message):
        create(name, role, password)


def test_names_are_unique_ignoring_case():
    create("Lucía")
    with pytest.raises(ValueError, match="Ya existe"):
        create("lucía")


def test_deactivated_user_cannot_log_in():
    user_id = create()
    with get_db() as db:
        us.set_active(db, user_id, False)
    assert auth.authenticate("Lucía", "secret123") is None


def test_role_switch_between_managed_roles_only():
    user_id = create()
    with get_db() as db:
        us.set_role(db, user_id, ROLE_MANAGER)
    with pytest.raises(ValueError):
        with get_db() as db:
            us.set_role(db, user_id, ROLE_ADMIN)


def test_admins_cannot_be_changed_from_the_web(users):
    with pytest.raises(ValueError, match="no se puede modificar"):
        with get_db() as db:
            us.set_active(db, users[ROLE_ADMIN], False)
    with get_db() as db:
        assert db.get(User, users[ROLE_ADMIN]).is_active is True


def test_admins_create_family_accounts_from_the_web():
    from app.models import ROLE_FAMILY
    user_id = create(role=ROLE_FAMILY)
    with get_db() as db:
        assert db.get(User, user_id).role == ROLE_FAMILY
        us.set_role(db, user_id, ROLE_MANAGER)
        us.set_role(db, user_id, ROLE_FAMILY)
        assert db.get(User, user_id).role == ROLE_FAMILY
