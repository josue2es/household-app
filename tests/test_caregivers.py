"""
Caregivers (app/services/health_service.py): who may see and mark whose
doses, and the alert when a dose isn't marked in time (push_service).
"""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app import mcp_server as ms
from app.database import get_db
from app.models import (
    ROLE_ADMIN, ROLE_FAMILY, ROLE_HOUSEKEEPER, ROLE_MANAGER, DoseLog, Household, Treatment, User,
)
from app.services import health_service as hs
from app.services import push_service
from app.services.agent_key_service import create_key
from app.services.task_service import LOCAL_TZ
from factories import local_today


@pytest.fixture
def leo(users) -> int:
    with get_db() as db:
        user = User(name="Leo", role=ROLE_FAMILY, avatar_color="green", is_active=True)
        user.set_password("secret123")
        db.add(user)
        db.flush()
        return user.id


@pytest.fixture
def ana(users, leo) -> int:
    """Ana, whom Leo named as his caregiver."""
    with get_db() as db:
        hs.add_caregiver(db, leo, users[ROLE_ADMIN])
    return users[ROLE_ADMIN]


def treatment(owner, times="08:00", **fields) -> int:
    """A treatment noted two days ago."""
    with get_db() as db:
        t = hs.add_treatment(db, owner, **{"name": "Losartán 50 mg", "dose_times": times, **fields})
        t.created_at = datetime.utcnow() - timedelta(days=2)
        return t.id


def at(hour, minute=0, days=0):
    day = local_today() + timedelta(days=days)
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=LOCAL_TZ)


def missed(now) -> list[tuple]:
    with get_db() as db:
        return [(m.person, m.name, m.time, m.caregiver_ids) for m in hs.missed_doses(db, now)]


@pytest.fixture
def pushes(monkeypatch):
    sent = []
    monkeypatch.setattr(push_service, "send", lambda ids, title, body, url="/", **kw: sent.append((ids, title, body)))
    return sent


# ---------- Who cares for whom ----------

def test_not_even_an_admin_cares_for_someone_who_did_not_name_them(users, leo):
    treatment(leo)
    with get_db() as db:
        db.get(User, leo).health_private = True
        for other in users.values():
            assert hs.care_doses_for_day(db, other, leo) == []
            assert leo not in [p.user_id for p in hs.household_health(db, other)]


def test_a_caregiver_sees_hidden_entries_but_not_the_private_ones(users, leo, ana):
    treatment(leo)
    treatment(leo, name="Privada", private=True)
    with get_db() as db:
        hs.add_ailment(db, leo, name="Gripe")
        hs.add_ailment(db, leo, name="Secreta", private=True)
        db.get(User, leo).health_private = True
        [person] = [p for p in hs.household_health(db, ana) if p.user_id == leo]
        assert person.in_my_care
        assert [t.name for t in person.treatments] == ["Losartán 50 mg"]
        assert [a.name for a in person.ailments] == ["Gripe"]
        assert [d.name for d in hs.care_doses_for_day(db, ana, leo)] == ["Losartán 50 mg"]
        # It goes one way: Leo doesn't care for Ana
        assert not hs.is_caregiver(db, leo, ana)


def test_who_can_be_named(users, leo, ana):
    with get_db() as db:
        home = Household(name="Otra casa", timezone="America/Bogota")
        db.add(home)
        db.flush()
        stranger = User(name="Eva", role=ROLE_ADMIN, household_id=home.id, password_hash="x", is_active=True)
        db.add(stranger)
        db.get(User, users[ROLE_MANAGER]).is_active = False
        db.flush()
        assert [u.name for u in hs.possible_caregivers(db, leo)] == ["Rosa"]
        for wrong in (leo, stranger.id, users[ROLE_MANAGER], 999):
            with pytest.raises(ValueError):
                hs.add_caregiver(db, leo, wrong)
        hs.add_caregiver(db, leo, ana)  # again: nothing happens
        assert [u.name for u in hs.caregivers_of(db, leo)] == ["Ana"]


@pytest.mark.parametrize("who", ["person", "caregiver"])
def test_either_side_can_end_it_and_nobody_else(users, leo, ana, who):
    amlo = treatment(leo)
    with get_db() as db:
        with pytest.raises(ValueError):
            hs.remove_caregiver(db, leo, ana, by=users[ROLE_MANAGER])
        hs.remove_caregiver(db, leo, ana, by={"person": leo, "caregiver": ana}[who])
        assert hs.care_doses_for_day(db, ana, leo) == []
        with pytest.raises(ValueError):
            hs.take_dose(db, leo, amlo, "08:00", by=ana)


# ---------- Marking doses ----------

def test_a_caregiver_marks_and_undoes_a_dose_in_their_own_name(users, leo, ana):
    t = treatment(leo, "08:00, 20:00")
    with get_db() as db:
        log = hs.take_dose(db, leo, t, "08:00", by=ana)
        assert (log.user_id, log.marked_by_user_id) == (leo, ana)
        hs.take_dose(db, leo, t, "20:00", by=leo)
        assert [(d.time, d.marked_by) for d in hs.doses_for_day(db, leo)] == [("08:00", "Ana"), ("20:00", None)]
        hs.untake_dose(db, leo, log.id, by=ana)
        assert [d.taken for d in hs.doses_for_day(db, leo)] == [False, True]


def test_nobody_else_marks_and_private_treatments_stay_out(users, leo, ana):
    shared, private = treatment(leo), treatment(leo, private=True)
    with get_db() as db:
        log = hs.take_dose(db, leo, private, "08:00")
        for treatment_id, by in [(shared, users[ROLE_MANAGER]), (shared, users[ROLE_HOUSEKEEPER]), (private, ana)]:
            with pytest.raises(ValueError, match="No se encontró"):
                hs.take_dose(db, leo, treatment_id, by=by)
        with pytest.raises(ValueError, match="No se encontró"):
            hs.untake_dose(db, leo, log.id, by=ana)
        assert db.query(DoseLog).count() == 1


def test_a_caregiver_cannot_change_the_entries(users, leo, ana):
    t = treatment(leo)
    with get_db() as db:
        for change in (lambda: hs.update_treatment(db, ana, t, name="Otra"), lambda: hs.end_treatment(db, ana, t),
                       lambda: hs.delete_treatment(db, ana, t)):
            with pytest.raises(ValueError, match="No se encontró"):
                change()


def test_the_caregivers_agent_does_not_reach_the_person(users, leo, ana):
    t = treatment(leo)
    with get_db() as db:
        key = create_key(db, ana, "Claude")[1]
    ctx = SimpleNamespace(headers={"authorization": f"Bearer {key}"})
    assert ms.get_my_health(ctx=ctx)["treatments"] == []
    assert ms.log_dose(t, "08:00", ctx=ctx).startswith("Not saved")
    assert "error" in ms.get_dose_history(t, ctx=ctx)


# ---------- The alert for a missed dose ----------

def test_the_alert_goes_once_half_an_hour_late(leo, ana):
    treatment(leo, reminders=False)  # Leo's own reminders don't matter
    assert missed(at(8, 29)) == []
    assert missed(at(8, 30)) == [("Leo", "Losartán 50 mg", "08:00", [ana])]
    assert missed(at(8, 31)) == []


def test_an_alert_that_would_come_too_late_is_skipped(leo, ana):
    treatment(leo)
    assert missed(at(10, 30)) == []


def test_a_late_night_dose_is_told_after_midnight(leo, ana):
    treatment(leo, "23:45")
    assert missed(at(0, 14)) == []
    assert missed(at(0, 15)) == [("Leo", "Losartán 50 mg", "23:45", [ana])]


def test_no_alert_when_it_is_not_due_to_anyone(users, leo, ana):
    taken = treatment(leo)
    treatment(leo, private=True)
    treatment(leo, end_date=local_today() - timedelta(days=1))
    treatment(users[ROLE_MANAGER])  # Marta has no caregiver
    with get_db() as db:
        hs.take_dose(db, leo, taken, "08:00")
    assert missed(at(8, 45)) == []


def test_no_alert_for_a_time_before_the_treatment_was_noted(leo, ana):
    t = treatment(leo)
    with get_db() as db:
        db.get(Treatment, t).created_at = at(8, 10).astimezone(timezone.utc).replace(tzinfo=None)
    assert missed(at(8, 45)) == []


def test_no_alert_to_a_deactivated_caregiver(leo, ana):
    treatment(leo)
    with get_db() as db:
        db.get(User, ana).is_active = False
    assert missed(at(8, 45)) == []


@pytest.mark.parametrize("hides", [False, True])
def test_what_the_alert_says(leo, ana, pushes, hides):
    treatment(leo)
    with get_db() as db:
        db.get(User, leo).health_private = hides
    assert push_service.missed_dose_alerts(at(8, 40)) == 1
    [(ids, title, body)] = pushes
    assert ids == [ana] and title == "Leo: toma sin marcar" and "08:00" in body
    assert ("Losartán" in body) is not hides  # not on the lock screen if he hides it


# ---------- Skipping doses and counting the stock for someone else ----------

def test_a_caregiver_skips_a_dose_and_isnt_alerted(users, leo, ana):
    t = treatment(leo)
    secret = treatment(leo, name="Privado", private=True)
    with get_db() as db:
        log = hs.skip_dose(db, leo, t, "08:00", by=ana).id
        [dose] = hs.care_doses_for_day(db, ana, leo)
        assert (dose.skipped, dose.marked_by) == (True, db.get(User, ana).name)
        for other, which in [(users[ROLE_MANAGER], t), (ana, secret)]:
            with pytest.raises(ValueError, match="No se encontró"):
                hs.skip_dose(db, leo, which, "08:00", by=other)
            with pytest.raises(ValueError, match="No se encontró"):
                hs.set_stock(db, leo, which, 9, by=other)
    assert missed(at(8, 30)) == []
    with get_db() as db:
        hs.untake_dose(db, leo, log, by=ana)
    assert [m[1] for m in missed(at(8, 31))] == ["Losartán 50 mg"]


def test_a_caregiver_counts_whats_left_and_hears_when_it_runs_out(leo, ana, pushes):
    t = treatment(leo)
    treatment(leo, name="Privado", private=True, stock=1)
    with get_db() as db:
        hs.set_stock(db, leo, t, "14", "2", by=ana)
    assert push_service.low_stock_reminders(at(10)) == 1  # only the private one, to Leo
    assert [p[0] for p in pushes] == [[leo]]
    pushes.clear()
    with get_db() as db:
        hs.take_dose(db, leo, t, "08:00", by=ana)
        assert db.get(Treatment, t).stock == 12
    assert push_service.low_stock_reminders(at(11)) == 1
    assert [(p[0], p[1]) for p in pushes] == [([leo], "Se acaba tu medicina: Losartán 50 mg"),
                                              ([ana], "Leo: se acaba su medicina Losartán 50 mg")]
