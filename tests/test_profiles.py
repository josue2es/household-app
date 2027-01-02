"""
Profiles (app/services/health_service.py): people who don't use the app,
whose caregivers keep their health information.
"""
from datetime import datetime, timedelta

import pytest

from app import auth
from app import mcp_server as ms
from app.database import get_db
from app.models import ROLE_ADMIN, ROLE_HOUSEKEEPER, ROLE_MANAGER, Treatment, User
from app.pages.add_task_page import _assignee_options
from app.services import health_service as hs
from app.services import push_service, user_service
from app.services.agent_key_service import create_key
from app.services.task_service import LOCAL_TZ
from factories import local_today


@pytest.fixture
def rosa(users) -> int:
    return users[ROLE_HOUSEKEEPER]


@pytest.fixture
def tomas(rosa) -> int:
    """Tomás, whom Rosa added."""
    with get_db() as db:
        return hs.add_person_in_care(db, rosa, " Tomás ").id


def seen(db, viewer, person) -> hs.PersonHealth | None:
    return next((p for p in hs.household_health(db, viewer) if p.user_id == person), None)


@pytest.mark.parametrize("role", [ROLE_ADMIN, ROLE_MANAGER, ROLE_HOUSEKEEPER])
def test_anyone_adds_a_person_and_cares_for_them(users, role):
    with get_db() as db:
        person = hs.add_person_in_care(db, users[role], "Tomás")
        assert not person.has_login and hs.is_caregiver(db, users[role], person.id)
        for wrong in ("", "tomás", "Rosa", "x" * 51):
            with pytest.raises(ValueError):
                hs.add_person_in_care(db, users[role], wrong)


def test_a_profile_is_not_an_account(users, tomas):
    assert "Tomás" not in [name for _, name, _ in auth.list_users()]
    assert tomas not in _assignee_options(-1)
    assert ms._resolve_user(1, "Tomás")[1] is not None
    with get_db() as db:
        with pytest.raises(ValueError):
            create_key(db, tomas, "Agente")
        assert tomas not in [u.id for u in hs.possible_caregivers(db, users[ROLE_ADMIN])]
        with pytest.raises(ValueError):
            hs.add_caregiver(db, users[ROLE_ADMIN], tomas)


def test_a_profile_cannot_log_in_even_with_its_password(tomas):
    with get_db() as db:
        user = db.get(User, tomas)
        user.set_password("secret123")
        user.has_login = False
    assert auth.authenticate("Tomás", "secret123") is None


def test_its_caregiver_keeps_the_entries(users, rosa, tomas):
    with get_db() as db:
        t = hs.add_treatment(db, tomas, by=rosa, name="Amoxicilina", dose_times="08:00", private=True)
        assert not t.private  # nobody could see it
        hs.update_treatment(db, tomas, t.id, by=rosa, dose="5 ml")
        hs.take_dose(db, tomas, t.id, "08:00", by=rosa)
        hs.end_treatment(db, tomas, t.id, by=rosa)
        a = hs.add_ailment(db, tomas, by=rosa, name="Tos")
        hs.update_ailment(db, tomas, a.id, by=rosa, severity=1)
        hs.end_ailment(db, tomas, a.id, by=rosa)
        person = seen(db, rosa, tomas)
        assert person.managed and person.treatments[0].dose == "5 ml"
        hs.delete_treatment(db, tomas, t.id, by=rosa)
        hs.delete_ailment(db, tomas, a.id, by=rosa)


def test_nobody_else_reaches_it(users, rosa, tomas):
    admin = users[ROLE_ADMIN]
    with get_db() as db:
        t = hs.add_treatment(db, tomas, by=rosa, name="Amoxicilina").id
        a = hs.add_ailment(db, tomas, by=rosa, name="Tos").id
        for change in (
            lambda: hs.add_treatment(db, tomas, by=admin, name="X"),
            lambda: hs.update_treatment(db, tomas, t, by=admin, name="X"),
            lambda: hs.end_treatment(db, tomas, t, by=admin),
            lambda: hs.delete_treatment(db, tomas, t, by=admin),
            lambda: hs.take_dose(db, tomas, t, by=admin),
            lambda: hs.add_ailment(db, tomas, by=admin, name="X"),
            lambda: hs.update_ailment(db, tomas, a, by=admin, name="X"),
            lambda: hs.end_ailment(db, tomas, a, by=admin),
            lambda: hs.delete_ailment(db, tomas, a, by=admin),
            lambda: hs.add_caregiver(db, tomas, admin, by=admin),
            lambda: hs.remove_caregiver(db, tomas, rosa, by=admin),
            lambda: hs.update_person_in_care(db, tomas, by=admin, name="X", shared=True),
            lambda: hs.archive_person_in_care(db, tomas, by=admin),
        ):
            with pytest.raises(ValueError, match="No se encontró"):
                change()
        assert seen(db, admin, tomas) is None
        hs.update_person_in_care(db, tomas, by=rosa, name="Tomás R.", shared=True)
        person = seen(db, admin, tomas)
        assert person.name == "Tomás R." and not person.in_my_care and not person.managed


def test_someone_with_an_account_keeps_their_entries_to_themselves(users, rosa):
    """The rules of test_caregivers.py don't change: their caregiver can't edit, nor name others."""
    marta, admin = users[ROLE_MANAGER], users[ROLE_ADMIN]
    with get_db() as db:
        hs.add_caregiver(db, marta, rosa)
        t = hs.add_treatment(db, marta, name="Hierro").id
        for change in (
            lambda: hs.add_treatment(db, marta, by=rosa, name="X"),
            lambda: hs.update_treatment(db, marta, t, by=rosa, name="X"),
            lambda: hs.delete_treatment(db, marta, t, by=rosa),
            lambda: hs.add_caregiver(db, marta, admin, by=rosa),
            lambda: hs.update_person_in_care(db, marta, by=rosa, name="X", shared=True),
            lambda: hs.update_person_in_care(db, marta, by=marta, name="X", shared=True),
            lambda: hs.archive_person_in_care(db, marta, by=rosa),
        ):
            with pytest.raises(ValueError, match="No se encontró"):
                change()
        assert not seen(db, rosa, marta).managed


def test_two_caregivers_and_never_none(users, rosa, tomas):
    marta = users[ROLE_MANAGER]
    with get_db() as db:
        with pytest.raises(ValueError, match="única"):
            hs.remove_caregiver(db, tomas, rosa, by=rosa)
        hs.add_caregiver(db, tomas, marta, by=rosa)
        hs.add_treatment(db, tomas, by=marta, name="Amoxicilina")
        hs.remove_caregiver(db, tomas, rosa, by=marta)
        assert seen(db, rosa, tomas) is None


def test_putting_a_profile_away_keeps_it(users, rosa, tomas):
    with get_db() as db:
        hs.add_treatment(db, tomas, by=rosa, name="Amoxicilina")
        hs.archive_person_in_care(db, tomas, by=rosa)
        assert seen(db, rosa, tomas) is None
        user_service.set_active(db, tomas, True)
        db.flush()
        assert seen(db, rosa, tomas).managed and db.query(Treatment).count() == 1


def test_a_password_turns_it_into_an_account(users, rosa, tomas):
    with get_db() as db:
        hs.add_treatment(db, tomas, by=rosa, name="Amoxicilina")
        user_service.set_password(db, tomas, "secret123")
    assert auth.authenticate("Tomás", "secret123")["id"] == tomas
    with get_db() as db:
        person = seen(db, rosa, tomas)
        assert person.in_my_care and not person.managed
        with pytest.raises(ValueError):
            hs.add_treatment(db, tomas, by=rosa, name="Otro")


@pytest.mark.parametrize("shared", [False, True])
def test_the_caregivers_get_the_reminder_and_the_alert(rosa, tomas, monkeypatch, shared):
    sent = []
    monkeypatch.setattr(push_service, "send", lambda ids, title, body, url="/", **kw: sent.append((ids, title, body)))
    with get_db() as db:
        t = hs.add_treatment(db, tomas, by=rosa, name="Amoxicilina", dose_times="08:00")
        t.created_at = datetime.utcnow() - timedelta(days=2)
        hs.update_person_in_care(db, tomas, by=rosa, name="Tomás", shared=shared)
    day = local_today()
    now = datetime(day.year, day.month, day.day, 8, 0, tzinfo=LOCAL_TZ)
    push_service.dose_reminders(now)
    push_service.missed_dose_alerts(now + timedelta(minutes=30))
    assert [(ids, title.split(":")[0]) for ids, title, _ in sent] == [([rosa], "Tomás")] * 2
    assert "hora de su medicina" in sent[0][1]
    for _, title, body in sent:
        assert ("Amoxicilina" in title + body) is shared  # hidden: not on the lock screen
