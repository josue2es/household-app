"""
Several families on one server: nobody reaches another one's data, in the
pages, the MCP server, the background jobs or the login
(app/household_scope.py, app/services/household_service.py).
"""
import threading
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import func, text
from sqlalchemy.orm import joinedload

from app import admin, auth, mcp_server as ms
from app.database import Base, SessionLocal, get_db
from app.household_scope import (
    ALL_HOUSEHOLDS, InHousehold, NoHousehold, household_scope, in_this_household, use_household,
)
from app.models import (
    ROLE_ADMIN, AgentKey, AppState, Household, PushSubscription, Task, TaskCheck, Treatment, User,
)
from app.services import (
    agent_key_service as aks, check_service, grocery_service as gs, health_service as hs,
    household_service as hh, invite_service as inv, photo_service, push_service, task_service as ts,
    user_service as us, vitals_service as vs,
)
from app.services.day_off_service import set_days_off
from factories import jpeg_bytes, local_today

SUBSCRIPTION = {"endpoint": "https://fcm.googleapis.com/x", "keys": {"p256dh": "k", "auth": "a"}}


@pytest.fixture
def other(users) -> SimpleNamespace:
    """
    Another family, whose admin is also called Ana, with one of everything.
    Everything of theirs has "Ajeno" in its name.
    """
    home = hh.create_household("Familia Ajena", "Ana", "other-password")
    with get_db(home.id) as db:
        ana = db.query(User).one().id
        rosa = us.create_user(db, "Ajeno Rosa", "housekeeper", "teal", "secret123").id
        task = ts.create_task(db, "Ajeno barrer", "", "daily", {}).id
        entry = gs.add_to_active_list(db, "Ajeno pan", ana, category="Otros").id
        treatment = hs.add_treatment(db, ana, name="Ajeno losartán", dose_times="08:00", stock=1).id
        ailment = hs.add_ailment(db, ana, name="Ajeno dolor", treatment_ids=[treatment]).id
        reading = vs.add_reading(db, ana, "weight", 70).id
        dose = hs.take_dose(db, ana, treatment, None).id
        check = TaskCheck(day=local_today(), kind="photo", slot=1, task_id=task)
        db.add(check)
        set_days_off(db, {date(2026, 12, 25)}, ana)
        push_service.save_subscription(db, ana, SUBSCRIPTION)
        key = aks.create_key(db, ana, "Agente")[1]
        db.flush()
        return SimpleNamespace(id=home.id, code=home.code, ana=ana, rosa=rosa, task=task, entry=entry,
                               treatment=treatment, ailment=ailment, reading=reading, dose=dose,
                               check=check.id, key=key)


def agent(key: str):
    return SimpleNamespace(headers={"authorization": f"Bearer {key}"})


def rows_of(household: int) -> dict[str, list]:
    """Every row of a household, table by table."""
    with get_db(ALL_HOUSEHOLDS) as db:
        return {name: [tuple(row) for row in db.execute(table.select().where(table.c.household_id == household))]
                for name, table in Base.metadata.tables.items() if "household_id" in table.c}


# ---------- The filter ----------

def test_every_model_is_filtered():
    """A new table without InHousehold would be seen by every family."""
    models = {mapper.class_ for mapper in Base.registry.mappers}
    assert {m for m in models if not issubclass(m, InHousehold)} == {Household}


def test_every_query_sees_one_household_only(other):
    models = [m.class_ for m in Base.registry.mappers if m.class_ is not Household]
    with get_db() as db:
        for model in models:
            assert {row.household_id for row in db.query(model)} <= {1}, model
            assert db.query(func.count()).select_from(model).scalar() == len(db.query(model).all())
        assert db.get(User, other.ana) is None and db.get(Task, other.task) is None
        # Columns, joins, eager loading, subqueries
        assert "Ajeno losartán" not in [n for (n,) in db.query(Treatment.name)]
        assert db.query(Task, TaskCheck).join(TaskCheck).all() == []
        assert db.query(TaskCheck).options(joinedload(TaskCheck.task)).all() == []
        assert db.query(User).filter(User.id.in_(db.query(Treatment.user_id))).all() == []
    with get_db(other.id) as db:
        assert {u.name for u in db.query(User)} == {"Ana", "Ajeno Rosa"}


def test_updates_and_deletes_stay_home(other):
    before = rows_of(other.id)
    with get_db() as db:
        db.query(Task).update({"name": "Mía"})
        db.query(TaskCheck).delete()
        db.query(User).filter(User.id == other.ana).delete()
    assert rows_of(other.id) == before


def test_it_refuses_to_save_in_another_household(other):
    with pytest.raises(NoHousehold), get_db() as db:
        db.add(Task(name="Ajena", household_id=other.id))
    with pytest.raises(NoHousehold), get_db() as db:
        task = Task(name="Mía")
        db.add(task)
        db.flush()
        task.household_id = other.id
    with get_db(ALL_HOUSEHOLDS) as db:
        assert db.query(Task).count() == 1


def test_forgetting_whose_data_it_is_fails():
    def without_scope():
        for attempt in (lambda: get_db().__enter__(), lambda: SessionLocal().query(User).all(),
                        lambda: in_this_household(print)):
            with pytest.raises(NoHousehold):
                attempt()
        done.append(True)

    done: list = []
    thread = threading.Thread(target=without_scope)  # a new thread has no household
    thread.start()
    thread.join()
    assert done
    with pytest.raises(NoHousehold), get_db() as db:
        db.execute(text("SELECT * FROM users"))  # can't be filtered


def test_work_in_another_thread_keeps_its_household(other):
    seen = []

    def names():
        with get_db() as db:
            seen.append({u.name for u in db.query(User)})

    with household_scope(other.id):
        thread = threading.Thread(target=in_this_household(names))
    thread.start()
    thread.join()
    assert seen == [{"Ana", "Ajeno Rosa"}]


# ---------- The services the pages use ----------

def test_services_do_not_reach_another_familys_entries(other, users):
    me = users[ROLE_ADMIN]
    before = rows_of(other.id)
    with get_db() as db:
        assert [p.user_id for p in hs.household_health(db, me) if p.user_id == other.ana] == []
        assert gs.get_active_list(db) == [] and gs.search_suggestions(db, query="", limit=None) == []
        assert check_service.get_checks(db, local_today()) == []
    attempts = [
        lambda db: hs.add_caregiver(db, me, other.ana),
        lambda db: hs.add_ailment(db, me, name="Gripe", treatment_ids=[other.treatment]),
        lambda db: hs.update_treatment(db, other.ana, other.treatment, name="x"),
        lambda db: hs.take_dose(db, other.ana, other.treatment, "08:00"),
        lambda db: hs.untake_dose(db, other.ana, other.dose),
        lambda db: vs.delete_reading(db, other.ana, other.reading),
        lambda db: check_service.review_check(db, other.check, me, 5, ""),
        lambda db: check_service.delete_check(db, other.check),
        lambda db: us.set_password(db, other.rosa, "secret123"),
        lambda db: us.set_active(db, other.rosa, False),
    ]
    for attempt in attempts:
        with pytest.raises(ValueError), get_db() as db:
            attempt(db)
    with pytest.raises(ValueError):
        check_service.submit_photo(other.check, me, jpeg_bytes())
    assert rows_of(other.id) == before


def test_the_same_names_in_two_families(other):
    """Each has its own Ana, and can have its own Rosa and its own bread."""
    with get_db(other.id) as db:
        us.create_user(db, "Marta", "manager", "teal", "secret123")
        gs.add_to_active_list(db, "Leche", other.ana, category="Otros")
    with get_db() as db:
        us.create_user(db, "Ajeno Rosa", "family", "teal", "secret123")
        with pytest.raises(ValueError, match="Ya existe"):
            us.create_user(db, "marta", "family", "teal", "secret123")


def test_ids_of_deleted_people_are_not_reused_across_families(other):
    with get_db() as db:
        assert us.next_user_id(db) > max(other.ana, other.rosa)


def test_a_phone_that_changes_families_gets_only_the_new_ones_notifications(other, users):
    with get_db() as db:
        push_service.save_subscription(db, users[ROLE_ADMIN], SUBSCRIPTION)
    with get_db(ALL_HOUSEHOLDS) as db:
        assert [s.user_id for s in db.query(PushSubscription)] == [users[ROLE_ADMIN]]


# ---------- MCP ----------

def test_an_agent_only_reaches_its_persons_family(other, users, monkeypatch):
    monkeypatch.setenv("MCP_API_KEY", "shared")
    with get_db() as db:
        mine = agent(aks.create_key(db, users[ROLE_ADMIN], "Agente")[1])
    before = rows_of(other.id)
    for ctx in (mine, agent("shared")):
        assert ms.list_pending_tasks(ctx) == [] and ms.list_completed_tasks(ctx) == []
        assert ms.get_shopping_list(ctx) == []
        assert {p["name"] for p in ms.get_work_hours(ctx=ctx)["people"]} <= {"Rosa"}
        assert "not found" in ms.complete_task(other.task, "Ana", ctx)
        assert "not found" in ms.delete_task(other.task, ctx)
        for tool in (ms.mark_item_purchased, ms.remove_from_shopping_list):
            tool(other.entry, ctx)
    assert "not found" in ms.add_to_shopping_list("Pan", "Ajeno Rosa", agent("shared"))
    assert ms.get_my_health(mine)["treatments"] == [] and ms.get_my_health(mine)["ailments"] == []
    assert ms.get_vital_signs("weight", ctx=mine)["readings"] == []
    assert "error" in ms.get_dose_history(other.treatment, ctx=mine)
    for result in (
        ms.update_treatment(other.treatment, name="x", ctx=mine), ms.end_treatment(other.treatment, ctx=mine),
        ms.delete_treatment(other.treatment, mine), ms.log_dose(other.treatment, "08:00", ctx=mine),
        ms.skip_dose(other.treatment, "08:00", ctx=mine), ms.undo_dose(other.dose, mine),
        ms.update_ailment(other.ailment, name="x", ctx=mine), ms.end_ailment(other.ailment, ctx=mine),
        ms.delete_ailment(other.ailment, mine), ms.delete_vital_sign(other.reading, mine),
        ms.log_ailment("Gripe", treatment_ids=[other.treatment], ctx=mine),
    ):
        assert result.startswith("Not saved")
    assert rows_of(other.id) == before


def test_the_other_familys_agent_works_on_theirs(other):
    ctx = agent(other.key)
    assert ms.authorized(f"Bearer {other.key}", "shared")
    assert [t["name"] for t in ms.list_pending_tasks(ctx)] == ["Ajeno barrer"]
    assert ms.get_my_health(ctx)["treatments"][0]["name"] == "Ajeno losartán"
    ms.add_to_shopping_list("Queso", ctx=ctx)
    ms.add_task("Lavar", "daily", ctx=ctx)
    with get_db() as db:
        assert gs.get_active_list(db) == [] and db.query(Task).count() == 0
    with get_db(ALL_HOUSEHOLDS) as db:
        assert db.query(AgentKey).one().last_used_at is not None


# ---------- Logging in ----------

@pytest.fixture
def browser(users, monkeypatch):
    """A browser's session, outside any household scope, as in the web app."""
    storage: dict = {}
    monkeypatch.setattr(auth, "app", SimpleNamespace(storage=SimpleNamespace(user=storage)))
    with household_scope(None):  # only the session counts
        yield storage


def test_logging_in_says_whose_data_it_is(browser, users, other):
    assert auth.current_user() is None
    with pytest.raises(NoHousehold), get_db():
        pass
    assert auth.authenticate("Ana", "other-password", 1) is None
    auth.login(auth.authenticate("Ana", "other-password", other.id))
    assert auth.current_user()["id"] == other.ana
    with get_db() as db:
        assert [t.name for t in db.query(Task)] == ["Ajeno barrer"]

    auth.logout()
    assert auth.current_user() is None
    assert hh.login_household(auth.remembered_household()).id == other.id  # its login page next time
    assert "user_id" not in browser


def test_the_login_page_never_mixes_families(other):
    assert [name for _, name, _ in auth.list_users(1)] == ["Ana", "Marta", "Rosa"]
    assert [name for _, name, _ in auth.list_users(other.id)] == ["Ajeno Rosa", "Ana"]
    assert hh.login_household(None) is None and hh.login_household("nope") is None
    for typed in (other.code, f" https://hogar.example.com/casa/{other.code}/ "):
        assert hh.find_by_code(typed).id == other.id


def test_a_single_household_needs_no_code(users):
    assert hh.login_household(None).id == 1


def test_locking_one_ana_does_not_lock_the_other(other):
    for _ in range(auth.MAX_FAILED_LOGINS):
        auth.record_failed_login("Ana", "203.0.113.77", household=other.id)
    assert auth.login_wait("Ana", "203.0.113.77", household=other.id)
    assert auth.login_wait("Ana", "203.0.113.77", household=1) is None


def test_an_invite_leads_to_its_own_family(other, browser):
    with get_db(other.id) as db:
        token = inv.create_invite(db, other.ana, "Carmen")[1]
    assert inv.household_of_invite(token) == other.id and inv.household_of_invite("nope") is None
    with get_db(other.id) as db:
        assert inv.accept_invite(db, token, "Rosa", "secret123").household_id == other.id


# ---------- Background jobs ----------

def test_reminders_go_to_each_family_even_if_one_fails(other, users, monkeypatch):
    with get_db() as db:
        ts.create_task(db, "Barrer", "", "daily", {})
    sent = []
    monkeypatch.setattr(push_service, "send", lambda ids, title, body, *a, **kw: sent.append((ids, body)))
    noon = datetime.combine(local_today(), datetime.min.time(), tzinfo=ts.LOCAL_TZ) + timedelta(hours=12)
    for _ in range(2):  # the second time there's nothing to send
        hh.for_each_household(push_service.morning_reminder, noon)
    assert [ids for ids, _ in sent] == [[users["housekeeper"]], [other.rosa]]
    with get_db(ALL_HOUSEHOLDS) as db:
        assert db.query(AppState).filter(AppState.key == push_service.REMINDER_STATE_KEY).count() == 2

    done = []

    def job():
        with get_db() as db:
            if db.query(Treatment).count() == 0:
                raise RuntimeError("household 1 has a problem")
            done.append([t.name for t in db.query(Treatment)])

    hh.for_each_household(job)
    assert done == [["Ajeno losartán"]]


def test_unrated_checks_are_cleaned_up_in_every_family(other):
    assert check_service.purge_stale_checks(local_today() + timedelta(days=5)) == 1


# ---------- Adding and deleting families ----------

@pytest.mark.parametrize("name, admin_name, password", [
    ("", "Eva", "secret123"), ("Casa", " ", "secret123"), ("Casa", "Eva", "corta"),
])
def test_a_household_comes_with_its_admin_or_not_at_all(users, name, admin_name, password):
    with pytest.raises(ValueError):
        hh.create_household(name, admin_name, password)
    assert len(hh.list_households()) == 1


def test_deleting_a_household_takes_everything_of_it_and_nothing_else(other, users):
    with household_scope(other.id):
        check_service.submit_photo(other.check, other.rosa, jpeg_bytes())
        with get_db() as db:
            photo = db.get(TaskCheck, other.check).photo_path
    before = {t: rows for t, rows in rows_of(1).items() if t != "app_state"}
    assert photo_service.photo_file(photo)
    hh.delete_household(other.id)
    assert not any(rows_of(other.id).values()) and photo_service.photo_file(photo) is None
    assert {t: rows for t, rows in rows_of(1).items() if t != "app_state"} == before
    assert [h.id for h in hh.list_households()] == [1]
    with get_db() as db:
        assert us.next_user_id(db) > other.rosa  # a phone still logged in as them must not be someone new
    with pytest.raises(ValueError, match="primera"):
        hh.delete_household(1)


def test_the_admin_cli_works_on_one_household_at_a_time(users, monkeypatch, capsys):
    def answer(*inputs, password="secret123"):
        it = iter(inputs)
        monkeypatch.setattr("builtins.input", lambda _="": next(it))
        monkeypatch.setattr(admin, "getpass", lambda _="": password)

    assert admin._household_line() == ""
    answer("Familia Pérez", "Eva")
    admin.add_household()
    new = hh.list_households()[1]
    assert new.login_path in capsys.readouterr().out

    answer("2")
    admin.switch_household()
    assert "Familia Pérez" in admin._household_line()
    capsys.readouterr()
    admin.list_users()
    out = capsys.readouterr().out
    assert "Eva" in out and "Rosa" not in out

    answer("2", "Los Pérez")
    admin.edit_household()
    answer("2", "otra cosa")
    admin.remove_household()
    assert len(hh.list_households()) == 2
    answer("2", "Los Pérez")
    admin.remove_household()
    assert len(hh.list_households()) == 1 and admin._household_line() == ""
    admin.list_users()  # back to household 1
    assert "Rosa" in capsys.readouterr().out
    use_household(1)
