"""
Each person's agent key (app/services/agent_key_service.py) and what the
MCP server lets each caller do with it (app/mcp_server.py).
"""
import hashlib
from datetime import datetime
from types import SimpleNamespace

import pytest

from app import mcp_server as ms
from app.database import get_db
from app.models import (
    ROLE_ADMIN, ROLE_FAMILY, ROLE_HOUSEKEEPER, ROLE_MANAGER, AgentKey, Task, Treatment, User,
)
from app.services import agent_key_service as aks
from app.services import health_service as hs
from factories import make_task


@pytest.fixture
def family(users) -> dict[str, int]:
    """The `users` fixture plus a family member, Leo."""
    with get_db() as db:
        leo = User(name="Leo", role=ROLE_FAMILY, avatar_color="green", is_active=True)
        leo.set_password("secret123")
        db.add(leo)
        db.flush()
        return {**users, ROLE_FAMILY: leo.id}


@pytest.fixture(autouse=True)
def shared_key(monkeypatch):
    """The household's shared key, as set in .env."""
    monkeypatch.setenv("MCP_API_KEY", "shared-secret")


def key_for(user_id: int, label: str = "Mi agente") -> str:
    with get_db() as db:
        return aks.create_key(db, user_id, label)[1]


def ctx(key: str | None):
    """What a tool gets in SSE mode: the request's headers."""
    return SimpleNamespace(headers={"authorization": f"Bearer {key}"} if key else {})


# ---------- The keys ----------

def test_a_key_identifies_its_person_and_only_its_hash_is_stored(users):
    rosa = users[ROLE_HOUSEKEEPER]
    key = key_for(rosa)
    assert key.startswith("hogar_") and len(key) > 40
    with get_db() as db:
        stored = db.query(AgentKey).one()
        assert stored.key_hash == hashlib.sha256(key.encode()).hexdigest()
        assert key not in (stored.key_hash, stored.hint) and key.startswith(stored.hint)
        assert aks.user_for_key(db, key).id == rosa
        assert stored.last_used_at is not None


@pytest.mark.parametrize("bad", ["", None, "hogar_", "hogar_nope", "Bearer x", "otra-cosa"])
def test_unknown_keys_are_nobody(users, bad):
    key_for(users[ROLE_HOUSEKEEPER])
    with get_db() as db:
        assert aks.user_for_key(db, bad) is None


def test_a_revoked_key_or_a_deactivated_person_stops_working(users):
    rosa, marta = users[ROLE_HOUSEKEEPER], users[ROLE_MANAGER]
    key, other = key_for(rosa), key_for(marta)
    with get_db() as db:
        rosas = aks.list_keys(db, rosa)[0]
        with pytest.raises(ValueError):
            aks.revoke_key(db, rosas.id, user_id=marta)  # not Marta's to revoke
        aks.revoke_key(db, rosas.id, user_id=rosa)
    with get_db() as db:
        assert aks.user_for_key(db, key) is None
        assert aks.list_keys(db, rosa) == []
        db.get(User, marta).is_active = False
    with get_db() as db:
        assert aks.user_for_key(db, other) is None


def test_a_key_needs_a_name(users):
    with pytest.raises(ValueError, match="nombre"), get_db() as db:
        aks.create_key(db, users[ROLE_HOUSEKEEPER], "   ")


# ---------- Who may connect ----------

def test_who_may_connect(users):
    key = key_for(users[ROLE_HOUSEKEEPER])
    # With a shared key set: that key, or a person's key
    assert ms.authorized("Bearer shared-secret", "shared-secret")
    assert ms.authorized(f"Bearer {key}", "shared-secret")
    assert not ms.authorized("", "shared-secret")
    assert not ms.authorized("Bearer wrong", "shared-secret")
    assert not ms.authorized("Bearer hogar_made-up", "shared-secret")
    # Without one (localhost only): no key, or a person's valid key
    assert ms.authorized("", "")
    assert ms.authorized(f"Bearer {key}", "")
    assert not ms.authorized("Bearer hogar_made-up", "")


def test_in_stdio_mode_the_key_comes_from_the_environment(users, monkeypatch):
    key = key_for(users[ROLE_HOUSEKEEPER])
    assert ms._caller(None) == ms.HOUSEHOLD
    monkeypatch.setenv("MCP_USER_KEY", key)
    assert ms._caller(None).name == "Rosa"


# ---------- Health tools ----------

def test_health_tools_need_a_persons_key(users):
    assert ms.get_my_health(ctx(None)) == {"error": ms.NEEDS_PERSONAL_KEY}
    assert ms.add_treatment("Ibuprofeno", ctx=ctx("shared-secret")) == ms.NEEDS_PERSONAL_KEY
    with get_db() as db:
        assert db.query(Treatment).count() == 0


def test_an_agent_keeps_its_persons_health_up_to_date(users):
    rosa = ctx(key_for(users[ROLE_HOUSEKEEPER]))

    msg = ms.add_treatment("Amoxicilina 500 mg", dose="1 cápsula", schedule="Cada 8 horas",
                           reason="Infección", start_date="2026-12-15", end_date="2026-12-22", ctx=rosa)
    assert "added" in msg
    ms.log_ailment("Dolor de garganta", severity=2, ctx=rosa)

    health = ms.get_my_health(rosa)
    assert health["person"] == "Rosa" and health["hidden_from_household"] is False
    [treatment] = health["treatments"]
    assert treatment["dose"] == "1 cápsula" and treatment["written_by"] == "agent"
    [ailment] = health["ailments"]
    assert ailment["severity_label"] == "Moderada"

    assert "updated" in ms.update_treatment(treatment["id"], dose="2 cápsulas", ctx=rosa)
    assert "ended" in ms.end_ailment(ailment["id"], ctx=rosa)
    health = ms.get_my_health(rosa)
    assert health["treatments"][0]["dose"] == "2 cápsulas"
    assert health["treatments"][0]["schedule"] == "Cada 8 horas"  # untouched
    assert health["ailments"][0]["ended_on"] is not None

    assert "Not saved" in ms.update_treatment(treatment["id"], end_date="nunca", ctx=rosa)
    assert "deleted" in ms.delete_treatment(treatment["id"], ctx=rosa)
    assert ms.get_my_health(rosa)["treatments"] == []

    assert "hidden" in ms.set_health_hidden(True, ctx=rosa)
    assert ms.get_my_health(rosa)["hidden_from_household"] is True


def test_an_agent_never_reaches_someone_elses_health(users):
    with get_db() as db:
        theirs = hs.add_treatment(db, users[ROLE_MANAGER], name="Sertralina", private=True).id
        shared = hs.add_treatment(db, users[ROLE_MANAGER], name="Vitamina D").id
    rosa = ctx(key_for(users[ROLE_HOUSEKEEPER]))

    # Not even what the household can see: an agent reads only its own person's
    assert ms.get_my_health(rosa)["treatments"] == []
    for entry in (theirs, shared):
        assert "No se encontró" in ms.update_treatment(entry, name="X", ctx=rosa)
        assert "No se encontró" in ms.end_treatment(entry, ctx=rosa)
        assert "No se encontró" in ms.delete_treatment(entry, ctx=rosa)
    with get_db() as db:
        assert {t.name for t in db.query(Treatment)} == {"Sertralina", "Vitamina D"}


# ---------- Tasks and groceries with a person's key ----------

def test_a_person_acts_only_as_themselves(users):
    rosa = ctx(key_for(users[ROLE_HOUSEKEEPER]))
    task = make_task("Barrer")

    assert "can only act as Rosa" in ms.complete_task(task, "Ana", ctx=rosa)
    assert "can only act as Rosa" in ms.add_to_shopping_list("Leche", "Ana", ctx=rosa)
    assert "by Rosa" in ms.complete_task(task, ctx=rosa)              # name left out: it's her
    assert "by Rosa" in ms.add_to_shopping_list("Leche", "rosa", ctx=rosa)  # her own name is fine
    # The household's agent still names who does it, as before
    assert "Say which user" in ms.add_to_shopping_list("Pan", ctx=ctx("shared-secret"))


@pytest.mark.parametrize("role, allowed", [
    (ROLE_ADMIN, True), (ROLE_MANAGER, True), (ROLE_HOUSEKEEPER, False), (ROLE_FAMILY, False),
])
def test_only_admins_and_managers_create_or_delete_tasks(family, role, allowed):
    caller = ctx(key_for(family[role]))
    task = make_task("Regar plantas")

    created = ms.add_task("Lavar el auto", "weekly_any", ctx=caller)
    deleted = ms.delete_task(task, ctx=caller)
    assert ("created" in created) is allowed and ("deactivated" in deleted) is allowed
    with get_db() as db:
        assert db.get(Task, task).is_active is not allowed


def test_each_person_sees_the_tasks_they_see_in_the_app(family):
    leo, rosa = family[ROLE_FAMILY], family[ROLE_HOUSEKEEPER]
    make_task("Barrer")                                   # anyone's: the housekeeper's chores
    make_task("Tender la cama", assigned_to_user_id=leo)
    make_task("Planchar", assigned_to_user_id=rosa)

    def names(role):
        return {t["name"] for t in ms.list_pending_tasks(ctx(key_for(family[role])))}

    assert names(ROLE_FAMILY) == {"Tender la cama"}
    assert names(ROLE_HOUSEKEEPER) == {"Barrer", "Planchar"}
    assert names(ROLE_ADMIN) == {"Barrer", "Tender la cama", "Planchar"}
    assert {t["name"] for t in ms.list_pending_tasks(None)} == names(ROLE_ADMIN)

    # Leo can't complete a task he doesn't see
    with get_db() as db:
        barrer = db.query(Task).filter(Task.name == "Barrer").one().id
    assert "not found" in ms.complete_task(barrer, ctx=ctx(key_for(leo)))


def test_last_used_is_remembered_but_not_on_every_call(users):
    key = key_for(users[ROLE_HOUSEKEEPER])
    with get_db() as db:
        aks.user_for_key(db, key)
        first = db.query(AgentKey).one().last_used_at
    with get_db() as db:
        aks.user_for_key(db, key)
        assert db.query(AgentKey).one().last_used_at == first
        db.query(AgentKey).one().last_used_at = datetime(2026, 1, 1)
    with get_db() as db:
        aks.user_for_key(db, key)
        assert db.query(AgentKey).one().last_used_at > datetime(2026, 1, 1)


def test_a_key_that_does_not_work_is_refused_not_taken_for_the_household(family, monkeypatch):
    """In stdio mode nothing checks the key before the tools do."""
    from mcp.server.mcpserver.exceptions import ToolError

    leo = family[ROLE_FAMILY]
    monkeypatch.setenv("MCP_USER_KEY", key_for(leo))
    assert "Only admins" in ms.add_task("Barrer", "daily")
    with get_db() as db:
        aks.revoke_key(db, aks.list_keys(db, leo)[0].id)
    for call in (lambda: ms.add_task("Barrer", "daily"), ms.list_pending_tasks, ms.get_my_health,
                 ms.get_shopping_list, lambda: ms.mark_item_purchased(1),
                 lambda: ms.remove_from_shopping_list(1)):
        with pytest.raises(ToolError, match="doesn't work"):
            call()
    with get_db() as db:
        assert db.query(Task).count() == 0


def test_the_shared_key_is_the_household(users):
    assert ms._caller(ctx("shared-secret")) == ms.HOUSEHOLD
