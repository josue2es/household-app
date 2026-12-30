"""What was prescribed or taken for each ailment: linking them, who sees it, and the agent's side."""
from types import SimpleNamespace

import pytest

from app import admin, mcp_server as ms
from app.database import get_db
from app.models import KIND_SUPPLEMENT, ROLE_ADMIN, ROLE_HOUSEKEEPER, ROLE_MANAGER, Ailment, AilmentTreatment, Treatment
from app.pages import health_page
from app.services import health_service as hs, push_service
from app.services.agent_key_service import create_key


def add(owner, *, treatment_private=False, ailment_private=False):
    """Flu, with its medicine: their ids."""
    with get_db() as db:
        t = hs.add_treatment(db, owner, name="Oseltamivir 75 mg", private=treatment_private).id
        a = hs.add_ailment(db, owner, name="Gripe", treatment_ids=[t], private=ailment_private).id
    return a, t


def links():
    with get_db() as db:
        return {(row.ailment_id, row.treatment_id) for row in db.query(AilmentTreatment)}


def test_they_are_linked_from_either_side(users):
    rosa = users[ROLE_HOUSEKEEPER]
    flu, medicine = add(rosa)
    with get_db() as db:
        zinc = hs.add_treatment(db, rosa, name="Zinc", kind=KIND_SUPPLEMENT, ailment_ids=[flu, flu]).id
        fever = hs.add_ailment(db, rosa, name="Fiebre", treatment_ids=[medicine]).id  # the same one again
    assert links() == {(flu, medicine), (flu, zinc), (fever, medicine)}

    with get_db() as db:
        hs.update_ailment(db, rosa, flu, notes="Ya mejor")   # not given: they stay
        hs.update_treatment(db, rosa, medicine, ailment_ids=[fever])  # given: they replace the others
        hs.end_ailment(db, rosa, flu)
    assert links() == {(flu, zinc), (fever, medicine)}
    with get_db() as db:
        hs.update_ailment(db, rosa, flu, treatment_ids=[])
    assert links() == {(fever, medicine)}


def test_only_with_the_persons_own_entries(users):
    ana, rosa = users[ROLE_ADMIN], users[ROLE_HOUSEKEEPER]
    flu, medicine = add(rosa)
    for change in (
        lambda db: hs.add_ailment(db, ana, name="Tos", treatment_ids=[medicine]),
        lambda db: hs.add_treatment(db, ana, name="Jarabe", ailment_ids=[flu]),
        lambda db: hs.add_ailment(db, ana, name="Tos", treatment_ids=[999]),
    ):
        with pytest.raises(ValueError, match="No se encontró"), get_db() as db:
            change(db)
    with get_db() as db:
        assert db.query(Ailment).count() == db.query(Treatment).count() == 1


@pytest.mark.parametrize("model", [Ailment, Treatment])
def test_deleting_one_keeps_the_other(users, model):
    rosa = users[ROLE_HOUSEKEEPER]
    flu, medicine = add(rosa)
    with get_db() as db:
        if model is Ailment:
            hs.delete_ailment(db, rosa, flu)
        else:
            hs.delete_treatment(db, rosa, medicine)
    assert links() == set()
    with get_db() as db:
        assert db.query(Ailment).count() + db.query(Treatment).count() == 1


@pytest.mark.parametrize("private", ["treatment", "ailment"])
def test_a_private_one_is_not_named_by_the_other(users, private):
    rosa, marta = users[ROLE_HOUSEKEEPER], users[ROLE_MANAGER]
    add(rosa, **{f"{private}_private": True})
    with get_db() as db:
        hs.add_caregiver(db, rosa, marta)
    for viewer in users.values():
        people = health_page._load(viewer)[0]
        shown = next(p for p in people if p["name"] == "Rosa")
        names = [linked["name"] for entry in shown["treatments"] + shown["ailments"]
                 for linked in entry.get("treatments", entry.get("ailments"))]
        assert names == (["Gripe", "Oseltamivir 75 mg"] if viewer == rosa else [])


def test_the_agent_links_and_reads_them(users):
    with get_db() as db:
        key = create_key(db, users[ROLE_HOUSEKEEPER], "Prueba")[1]
    ctx = SimpleNamespace(headers={"authorization": "Bearer " + key})
    ms.log_ailment("Gripe", ctx=ctx)
    flu = ms.get_my_health(ctx)["ailments"][0]["id"]
    ms.add_treatment("Oseltamivir 75 mg", ailment_ids=[flu], ctx=ctx)
    health = ms.get_my_health(ctx)
    medicine = health["treatments"][0]
    assert medicine["ailments"] == [{"id": flu, "name": "Gripe"}]
    assert health["ailments"][0]["treatments"] == [{"id": medicine["id"], "name": "Oseltamivir 75 mg"}]

    ms.update_treatment(medicine["id"], dose="1 cápsula", ctx=ctx)
    assert links() == {(flu, medicine["id"])}
    ms.update_ailment(flu, treatment_ids=[], ctx=ctx)
    assert links() == set()
    ms.update_ailment(flu, treatment_ids=[medicine["id"]], ctx=ctx)
    assert links() == {(flu, medicine["id"])}
    assert "Not saved" in ms.log_ailment("Tos", treatment_ids=[999], ctx=ctx)


def test_deleting_the_person_takes_the_links_too(users, monkeypatch):
    rosa = users[ROLE_HOUSEKEEPER]
    add(rosa)
    monkeypatch.setattr(admin, "pick_user", lambda message: {"id": rosa, "name": "Rosa"})
    monkeypatch.setattr(admin, "prompt", lambda message: "Rosa")
    admin.delete_user()
    assert links() == set()
    with get_db() as db:
        assert db.query(Ailment).count() == db.query(Treatment).count() == 0


def test_a_notification_opens_the_half_its_dose_is_in():
    assert push_service._health_page("medical") == "/health"
    assert push_service._health_page(KIND_SUPPLEMENT) == "/health?view=supplement"
