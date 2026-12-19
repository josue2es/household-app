"""
Health (app/services/health_service.py): who sees what, only the owner
changes their entries, and what comes in is checked.
"""
from datetime import timedelta

import pytest

from app.database import get_db
from app.models import ROLE_ADMIN, ROLE_HOUSEKEEPER, ROLE_MANAGER, SOURCE_AGENT, Ailment, Treatment, User
from app.services import health_service as hs
from factories import local_today


def add_treatment(owner, **fields):
    with get_db() as db:
        return hs.add_treatment(db, owner, **{"name": "Ibuprofeno 400 mg", **fields}).id


def add_ailment(owner, **fields):
    with get_db() as db:
        return hs.add_ailment(db, owner, **{"name": "Dolor de cabeza", **fields}).id


def seen_by(viewer):
    """{person's name: ([treatment names], [ailment names])} as the viewer's Salud page shows it."""
    with get_db() as db:
        return {p.name: ([t.name for t in p.treatments], [a.name for a in p.ailments])
                for p in hs.household_health(db, viewer)}


# ---------- Who sees what ----------

def test_the_household_sees_what_is_shared(users):
    ana, rosa = users[ROLE_ADMIN], users[ROLE_HOUSEKEEPER]
    add_treatment(ana, name="Losartán 50 mg")
    add_ailment(ana, name="Gripe")

    for viewer in users.values():
        assert seen_by(viewer)["Ana"] == (["Losartán 50 mg"], ["Gripe"])
    # Rosa sees herself (first), with nothing yet
    assert list(seen_by(rosa))[0] == "Rosa"


def test_a_private_entry_is_only_for_its_owner(users):
    ana, marta, rosa = users[ROLE_ADMIN], users[ROLE_MANAGER], users[ROLE_HOUSEKEEPER]
    add_treatment(marta, name="Sertralina 50 mg", private=True)
    add_treatment(marta, name="Vitamina D")
    add_ailment(marta, name="Ansiedad", private=True)

    assert seen_by(marta)["Marta"] == (["Vitamina D", "Sertralina 50 mg"], ["Ansiedad"])
    # Not even the admin sees it
    for other in (ana, rosa):
        assert seen_by(other)["Marta"] == (["Vitamina D"], [])


def test_hiding_everything_hides_the_person_from_the_others(users):
    ana, rosa = users[ROLE_ADMIN], users[ROLE_HOUSEKEEPER]
    add_treatment(rosa, name="Metformina")
    with get_db() as db:
        hs.set_health_private(db, rosa, True)

    assert "Rosa" not in seen_by(ana)
    assert seen_by(rosa)["Rosa"] == (["Metformina"], [])

    with get_db() as db:
        hs.set_health_private(db, rosa, False)
    assert seen_by(ana)["Rosa"] == (["Metformina"], [])


def test_people_with_nothing_to_show_are_left_out_but_you_always_see_yourself(users):
    ana = users[ROLE_ADMIN]
    assert list(seen_by(ana)) == ["Ana"]


def test_deactivated_people_are_left_out(users):
    marta = users[ROLE_MANAGER]
    add_treatment(marta)
    with get_db() as db:
        db.get(User, marta).is_active = False
    assert "Marta" not in seen_by(users[ROLE_ADMIN])


# ---------- Only the owner changes their entries ----------

def test_nobody_else_can_change_or_delete_your_entries(users):
    ana, rosa = users[ROLE_ADMIN], users[ROLE_HOUSEKEEPER]
    treatment = add_treatment(rosa)
    ailment = add_ailment(rosa)

    for change in (
        lambda db: hs.update_treatment(db, ana, treatment, name="Otra cosa"),
        lambda db: hs.end_treatment(db, ana, treatment),
        lambda db: hs.delete_treatment(db, ana, treatment),
        lambda db: hs.update_ailment(db, ana, ailment, name="Otra cosa"),
        lambda db: hs.end_ailment(db, ana, ailment),
        lambda db: hs.delete_ailment(db, ana, ailment),
    ):
        with pytest.raises(ValueError, match="No se encontró"), get_db() as db:
            change(db)

    with get_db() as db:
        assert db.get(Treatment, treatment).name == "Ibuprofeno 400 mg"
        assert db.get(Treatment, treatment).end_date is None
        assert db.get(Ailment, ailment) is not None


# ---------- Treatments ----------

def test_a_treatment_is_current_upcoming_or_finished(users):
    rosa = users[ROLE_HOUSEKEEPER]
    today = local_today()
    with get_db() as db:
        going = hs.add_treatment(db, rosa, name="A")
        later = hs.add_treatment(db, rosa, name="B", start_date=today + timedelta(days=3))
        done = hs.add_treatment(db, rosa, name="C", start_date=today - timedelta(days=10),
                                end_date=today - timedelta(days=1))
        ends_today = hs.add_treatment(db, rosa, name="D", end_date=today.isoformat())
        assert hs.treatment_state(going) == hs.CURRENT
        assert hs.treatment_state(later) == hs.UPCOMING
        assert hs.treatment_state(done) == hs.FINISHED
        assert hs.treatment_state(ends_today) == hs.CURRENT


def test_ending_and_changing_a_treatment(users):
    rosa = users[ROLE_HOUSEKEEPER]
    treatment = add_treatment(rosa, dose="1 tableta", schedule="Cada 8 horas")
    with get_db() as db:
        hs.update_treatment(db, rosa, treatment, dose="2 tabletas", source=SOURCE_AGENT)
        t = db.get(Treatment, treatment)
        assert (t.dose, t.schedule, t.source) == ("2 tabletas", "Cada 8 horas", SOURCE_AGENT)

        hs.end_treatment(db, rosa, treatment)
        assert db.get(Treatment, treatment).end_date == local_today()

        hs.update_treatment(db, rosa, treatment, end_date="")  # "" clears it: going again
        assert db.get(Treatment, treatment).end_date is None


def test_a_treatment_that_has_not_started_is_deleted_not_ended(users):
    rosa = users[ROLE_HOUSEKEEPER]
    treatment = add_treatment(rosa, start_date=local_today() + timedelta(days=5))
    with pytest.raises(ValueError, match="todavía no empieza"), get_db() as db:
        hs.end_treatment(db, rosa, treatment)


@pytest.mark.parametrize("fields, problem", [
    ({"name": "  "}, "nombre"),
    ({"name": "x" * 101}, "hasta 100"),
    ({"start_date": "mañana"}, "fecha no válida"),
    ({"start_date": "2026-12-10", "end_date": "2026-12-01"}, "antes"),
    ({"color": "rojo"}, "desconocidos"),
])
def test_what_a_treatment_cannot_be(users, fields, problem):
    with pytest.raises(ValueError, match=problem), get_db() as db:
        hs.add_treatment(db, users[ROLE_HOUSEKEEPER], **{"name": "Algo", **fields})
    with get_db() as db:
        assert db.query(Treatment).count() == 0


def test_an_unknown_source_is_refused(users):
    with pytest.raises(ValueError, match="Origen"), get_db() as db:
        hs.add_treatment(db, users[ROLE_HOUSEKEEPER], name="Algo", source="otro")


# ---------- Ailments ----------

def test_an_ailment_starts_today_by_default_and_ends_when_it_is_over(users):
    rosa = users[ROLE_HOUSEKEEPER]
    ailment = add_ailment(rosa, severity=2)
    with get_db() as db:
        a = db.get(Ailment, ailment)
        assert a.started_on == local_today() and a.ended_on is None and a.severity == 2
        assert hs.ailment_is_current(a)

        hs.end_ailment(db, rosa, ailment, local_today() - timedelta(days=0))
        assert hs.ailment_is_current(db.get(Ailment, ailment))  # ends today: still today's
        hs.update_ailment(db, rosa, ailment, started_on=local_today() - timedelta(days=5),
                          ended_on=local_today() - timedelta(days=1), severity=0)
        a = db.get(Ailment, ailment)
        assert not hs.ailment_is_current(a) and a.severity is None


@pytest.mark.parametrize("fields, problem", [
    ({"name": ""}, "qué sientes"),
    ({"severity": 4}, "Intensidad"),
    ({"severity": "fuerte"}, "Intensidad"),
    ({"started_on": "2026-12-10", "ended_on": "2026-12-01"}, "antes"),
])
def test_what_an_ailment_cannot_be(users, fields, problem):
    with pytest.raises(ValueError, match=problem), get_db() as db:
        hs.add_ailment(db, users[ROLE_HOUSEKEEPER], **{"name": "Algo", **fields})


def test_an_ailment_needs_a_start(users):
    rosa = users[ROLE_HOUSEKEEPER]
    ailment = add_ailment(rosa)
    with pytest.raises(ValueError, match="falta la fecha"), get_db() as db:
        hs.update_ailment(db, rosa, ailment, started_on="")


# ---------- The page follows changes ----------

def test_the_fingerprint_changes_with_every_change(users):
    rosa = users[ROLE_HOUSEKEEPER]

    def fingerprint():
        with get_db() as db:
            return hs.health_fingerprint(db)

    seen = [fingerprint()]
    treatment = add_treatment(rosa)
    seen.append(fingerprint())
    with get_db() as db:
        hs.update_treatment(db, rosa, treatment, dose="Otra")
    seen.append(fingerprint())
    with get_db() as db:
        hs.set_health_private(db, rosa, True)
    seen.append(fingerprint())
    with get_db() as db:
        hs.delete_treatment(db, rosa, treatment)
    seen.append(fingerprint())
    add_ailment(rosa)
    seen.append(fingerprint())
    assert len(set(seen)) == len(seen)


def test_agents_get_plain_data(users):
    rosa = users[ROLE_HOUSEKEEPER]
    add_treatment(rosa, start_date="2026-01-02", private=True)
    add_ailment(rosa, severity=3)
    with get_db() as db:
        treatments, ailments = hs.own_health(db, rosa)
        t, a = hs.treatment_dict(treatments[0]), hs.ailment_dict(ailments[0])
    assert t["start_date"] == "2026-01-02" and t["private"] is True and t["written_by"] == "app"
    assert a["severity_label"] == "Fuerte" and a["current"] is True
