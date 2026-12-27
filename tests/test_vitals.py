"""Vital signs (app/services/vitals_service.py): what is accepted, who sees and changes each reading."""
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from app import admin
from app import mcp_server as ms
from app.database import get_db
from app.models import ROLE_ADMIN, ROLE_HOUSEKEEPER, ROLE_MANAGER, VitalSign
from app.services import health_service as hs
from app.services import vitals_service as vs
from app.services.agent_key_service import create_key
from app.services.task_service import LOCAL_TZ


@pytest.fixture
def rosa(users) -> int:
    return users[ROLE_HOUSEKEEPER]


@pytest.fixture
def marta(users, rosa) -> int:
    """Marta, whom Rosa looks after. She has her own account."""
    with get_db() as db:
        hs.add_caregiver(db, users[ROLE_MANAGER], rosa)
    return users[ROLE_MANAGER]


@pytest.fixture
def tomas(rosa) -> int:
    """Tomás, who has no account: Rosa keeps his profile."""
    with get_db() as db:
        return hs.add_person_in_care(db, rosa, "Tomás", shared=True).id


def ago(**delta) -> datetime:
    return datetime.now(LOCAL_TZ) - timedelta(**delta)


# ---------- What is accepted ----------

def test_each_kind_is_noted_and_read_back(rosa):
    with get_db() as db:
        vs.add_reading(db, rosa, "pressure", "128", "82", at=ago(days=1))
        vs.add_reading(db, rosa, "glucose", 95, moment="fasting")
        vs.add_reading(db, rosa, "weight", "150,5", unit="lb")
        vs.add_reading(db, rosa, "temperature", "36.5", notes=" con fiebre ayer ")
        recent = vs.recent(db, rosa)
    assert list(recent) == list(vs.KINDS)
    assert [f"{items[-1].text} {items[-1].unit}" for items in recent.values()] == [
        "128/82 mmHg", "95 mg/dL", "150,5 lb", "36,5 °C"]
    assert recent["temperature"][0].notes == "con fiebre ayer"


@pytest.mark.parametrize("args, fields", [
    (("pressure", 120), {}),                          # the low one is missing
    (("pressure", 80, 120), {}),                      # the wrong way round
    (("pressure", 1280, 82), {}),
    (("glucose", 5.4), {}),                           # mmol/L
    (("glucose", 95, 80), {}),
    (("glucose", "nan"), {}),
    (("glucose", ""), {}),
    (("glucose", 95), {"moment": "midnight"}),
    (("weight", 70), {"moment": "fasting"}),
    (("weight", 70), {"unit": "st"}),
    (("temperature", 98.6), {}),                      # °F
    (("pulse", 70), {}),
    (("weight", 70), {"notes": "x" * 301}),
    (("weight", 70), {"at": "ayer"}),
    (("weight", 70), {"at": "2026-12-01"}),           # no time
    (("weight", 70), {"at": "0001-01-01T00:00"}),
    (("weight", 70), {"at": datetime.now(LOCAL_TZ) + timedelta(hours=1)}),
])
def test_what_makes_no_sense_is_refused(rosa, args, fields):
    with get_db() as db:
        with pytest.raises(ValueError):
            vs.add_reading(db, rosa, *args, **fields)
        assert db.query(VitalSign).count() == 0


def test_times_are_local_and_the_period_counts_local_days(rosa):
    today = hs.local_today()
    with get_db() as db:
        for days, clock in ((7, "23:59"), (6, "00:00"), (1, "08:30")):
            vs.add_reading(db, rosa, "glucose", 100 + days, at=f"{today - timedelta(days=days)}T{clock}")
        week = vs.readings(db, rosa, "glucose", 7)
        assert [(r.value, f"{r.at:%H:%M}") for r in week] == [(106, "00:00"), (101, "08:30")]
        assert len(vs.readings(db, rosa, "glucose")) == 3


def test_changing_a_reading_keeps_its_time_unless_given(rosa):
    with get_db() as db:
        r = vs.add_reading(db, rosa, "pressure", 128, 82, at=ago(days=3))
        before = r.measured_at
        vs.update_reading(db, rosa, r.id, "weight", 60, private=True)
        assert (r.measured_at, r.kind, r.value2, r.private) == (before, "weight", None, True)


def test_both_weight_units_meet_on_one_chart():
    assert vs.in_unit(150, "lb", "kg") == 68
    assert vs.in_unit(68, "kg", "lb") == 149.9
    assert vs.in_unit(68, "kg", "kg") == 68


# ---------- Who sees and changes them ----------

def test_a_caregiver_notes_them_and_changes_only_theirs(rosa, marta):
    with get_db() as db:
        hers = vs.add_reading(db, marta, "pressure", 128, 82).id
        secret = vs.add_reading(db, marta, "pressure", 130, 84, private=True).id
        noted = vs.add_reading(db, marta, "pressure", 125, 80, by=rosa, private=True).id  # private: ignored
        seen = {r.id: r for r in vs.readings(db, marta, "pressure", by=rosa)}
        assert set(seen) == {hers, noted}
        assert (seen[noted].noted_by, seen[noted].editable, seen[hers].editable) == ("Rosa", True, False)
        vs.update_reading(db, marta, noted, "pressure", 126, 80, by=rosa)
        for reading in (hers, secret):
            with pytest.raises(ValueError, match="No se encontró"):
                vs.update_reading(db, marta, reading, "pressure", 1, 1, by=rosa)
            with pytest.raises(ValueError, match="No se encontró"):
                vs.delete_reading(db, marta, reading, by=rosa)
        # Marta decides over all of hers; what she makes private, Rosa loses
        vs.update_reading(db, marta, noted, "pressure", 126, 80, private=True, by=marta)
        with pytest.raises(ValueError):
            vs.delete_reading(db, marta, noted, by=rosa)
        hs.remove_caregiver(db, marta, rosa, by=marta)
        with pytest.raises(ValueError):
            vs.readings(db, marta, "pressure", by=rosa)


def test_the_caregivers_of_a_profile_keep_them_all(users, rosa, tomas):
    marta = users[ROLE_MANAGER]
    with get_db() as db:
        hs.add_caregiver(db, tomas, marta, by=rosa)
        r = vs.add_reading(db, tomas, "temperature", 38.2, by=rosa).id
        vs.update_reading(db, tomas, r, "temperature", 38.4, by=marta)
        vs.delete_reading(db, tomas, r, by=marta)


def test_nobody_else_reaches_them_even_when_health_is_shared(users, rosa, tomas):
    outsider = users[ROLE_ADMIN]
    with get_db() as db:
        for person in (rosa, tomas):
            r = vs.add_reading(db, person, "weight", 60, by=rosa).id
            assert not vs.may_see(db, person, outsider)
            for attempt in (
                lambda: vs.readings(db, person, "weight", by=outsider),
                lambda: vs.recent(db, person, by=outsider),
                lambda: vs.add_reading(db, person, "weight", 61, by=outsider),
                lambda: vs.update_reading(db, person, r, "weight", 61, by=outsider),
                lambda: vs.delete_reading(db, person, r, by=outsider),
            ):
                with pytest.raises(ValueError, match="No se encontró"):
                    attempt()
            with pytest.raises(ValueError):  # nor through their own readings
                vs.delete_reading(db, outsider, r, by=outsider)


def test_open_pages_notice_a_new_reading(rosa):
    with get_db() as db:
        before = hs.health_fingerprint(db)
        vs.add_reading(db, rosa, "weight", 60)
        assert hs.health_fingerprint(db) != before


def test_deleting_a_user_takes_theirs_and_keeps_what_they_noted(rosa, marta, tomas, monkeypatch):
    with get_db() as db:
        vs.add_reading(db, rosa, "weight", 60)
        vs.add_reading(db, marta, "weight", 55, by=rosa)
    monkeypatch.setattr(admin, "pick_user", lambda message: {"id": rosa, "name": "Rosa"})
    monkeypatch.setattr(admin, "prompt", lambda *a, **k: "Rosa")
    admin.delete_user()
    with get_db() as db:
        [left] = db.query(VitalSign).all()
        assert (left.user_id, left.noted_by_user_id) == (marta, None)


# ---------- The person's agent ----------

def test_the_agent_notes_reads_and_deletes(rosa, marta):
    with get_db() as db:
        key = create_key(db, rosa, "Agente")[1]
        vs.add_reading(db, marta, "pressure", 140, 90)
    ctx = SimpleNamespace(headers={"authorization": f"Bearer {key}"})
    assert "noted" in ms.log_vital_sign("pressure", 128, 82, ctx=ctx)
    assert "Not saved" in ms.log_vital_sign("pressure", 128, ctx=ctx)
    [reading] = ms.get_vital_signs("pressure", ctx=ctx)["readings"]  # not Marta's, whom she cares for
    assert (reading["systolic"], reading["diastolic"], reading["written_by"]) == (128, 82, "agent")
    assert "error" in ms.get_vital_signs("pulse", ctx=ctx)
    assert "deleted" in ms.delete_vital_sign(reading["id"], ctx=ctx)
    assert ms.get_vital_signs("pressure", ctx=ctx)["readings"] == []


def test_the_household_key_gets_no_vital_signs(monkeypatch):
    monkeypatch.setenv("MCP_API_KEY", "shared")
    ctx = SimpleNamespace(headers={"authorization": "Bearer shared"})
    assert "error" in ms.get_vital_signs("weight", ctx=ctx)
    assert "own agent key" in ms.log_vital_sign("weight", 60, ctx=ctx)
