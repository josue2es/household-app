"""Pinning tests for app/admin.py CLI operations, CSV import, and CSV export."""
import csv

import pytest

from app import admin
from app.database import get_db
from app.models import ActiveShoppingItem, GroceryItem, ROLE_HOUSEKEEPER, ROLE_MANAGER, Task, User
from app.services import grocery_service as gs


def feed_inputs(monkeypatch, inputs, passwords=()):
    it = iter(inputs)
    pw_it = iter(passwords)
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(it))
    monkeypatch.setattr(admin, "getpass", lambda _prompt="": next(pw_it))


@pytest.mark.parametrize("ftype, fvalue, expected", [
    ("daily", "", {}),
    ("weekly_any", "", {}),
    ("monthly_any", "", {}),
    ("bimonthly_any", "", {}),
    ("every_x_days", "14", {"days": 14}),
    ("weekly", "1", {"weekday": 1}),
    ("monthly", "10", {"day": 10}),
    ("specific_days", "4,1", {"weekdays": [1, 4]}),
    ("once", "2026-08-15", {"date": "2026-08-15"}),
])
def test_frequency_csv_round_trip(ftype, fvalue, expected):
    parsed = admin._parse_frequency_value(ftype, fvalue, line_num=2)
    assert parsed == expected
    serialized = admin._frequency_config_to_value(ftype, parsed)
    reparsed = admin._parse_frequency_value(ftype, serialized, line_num=2)
    assert reparsed == expected


def test_format_frequency():
    assert admin._format_frequency("daily", {}) == "Diario"
    assert admin._format_frequency("weekly", {"weekday": 0}) == "Semanal (Lun)"
    assert admin._format_frequency("specific_days", {"weekdays": [1, 4]}) == "Días específicos (Mar, Vie)"
    assert admin._format_frequency("monthly", {"day": 5}) == "Mensual (día 5)"
    assert admin._format_frequency("once", {"date": "2026-05-01"}) == "Una vez (2026-05-01)"
    assert admin._format_frequency("every_x_days", {"days": 10}) == "Cada 10 días"


def test_user_crud_cli(monkeypatch, capsys):
    # Create user: name, role=3 (housekeeper), color=1 (red), password x2
    feed_inputs(monkeypatch, ["Luisa", "3", "1"], passwords=["secret123", "secret123"])
    admin.create_user()
    assert "created successfully" in capsys.readouterr().out

    with get_db() as db:
        u = db.query(User).filter(User.name == "Luisa").one()
        assert u.role == ROLE_HOUSEKEEPER
        assert u.avatar_color == "red"
        assert u.check_password("secret123")

    # List users
    admin.list_users()
    assert "Luisa" in capsys.readouterr().out

    # Edit user: pick 1, new name, keep color (Enter), role=2 (manager)
    feed_inputs(monkeypatch, ["1", "Luisa M", "", "2"])
    admin.edit_user()
    assert "User updated" in capsys.readouterr().out
    with get_db() as db:
        u = db.query(User).filter(User.name == "Luisa M").one()
        assert u.role == ROLE_MANAGER
        assert u.avatar_color == "red"

    # Change password
    feed_inputs(monkeypatch, ["1"], passwords=["newpass99", "newpass99"])
    admin.change_user_password()
    with get_db() as db:
        assert db.query(User).filter(User.name == "Luisa M").one().check_password("newpass99")

    # Delete user
    feed_inputs(monkeypatch, ["1", "Luisa M"])
    admin.delete_user()
    with get_db() as db:
        assert db.query(User).count() == 0


def test_user_uniqueness_case_insensitive_cli(monkeypatch, capsys, users):
    # Creating a case-variant of an existing user is rejected
    feed_inputs(monkeypatch, ["rosa"])
    admin.create_user()
    assert "already exists" in capsys.readouterr().out
    with get_db() as db:
        assert db.query(User).count() == 3

    # Users sorted by name: 1=Ana, 2=Marta, 3=Rosa
    # Renaming Ana to "rosa" collides with Rosa
    feed_inputs(monkeypatch, ["1", "rosa", "", ""])
    admin.edit_user()
    assert "already taken" in capsys.readouterr().out
    with get_db() as db:
        assert db.get(User, users["admin"]).name == "Ana"

    # Re-capitalizing the same user (Rosa -> ROSA) is allowed
    feed_inputs(monkeypatch, ["3", "ROSA", "", ""])
    admin.edit_user()
    assert "User updated" in capsys.readouterr().out
    with get_db() as db:
        assert db.get(User, users["housekeeper"]).name == "ROSA"


def test_grocery_crud_cli(monkeypatch, capsys, users):
    # Add grocery: name, category #1 (sorted VALID_CATEGORIES[0] = Carnes y Lácteos), count=5
    feed_inputs(monkeypatch, ["Leche", "1", "5"])
    admin.add_grocery()
    assert "added to the catalog" in capsys.readouterr().out

    with get_db() as db:
        item = db.query(GroceryItem).filter(GroceryItem.name == "Leche").one()
        assert item.category == "Carnes y Lácteos"
        assert item.purchase_count == 5
        gs.add_to_active_list(db, "Leche", users["housekeeper"])

    admin.list_groceries()
    assert "Leche" in capsys.readouterr().out

    # Edit grocery: pick 1, new name, keep category (Enter), new count=8
    feed_inputs(monkeypatch, ["1", "Leche entera", "", "8"])
    admin.edit_grocery()
    with get_db() as db:
        item = db.query(GroceryItem).one()
        assert (item.name, item.purchase_count) == ("Leche entera", 8)

    # Delete grocery (also removes active shopping entry)
    feed_inputs(monkeypatch, ["1", "delete"])
    admin.delete_grocery()
    with get_db() as db:
        assert db.query(GroceryItem).count() == 0
        assert db.query(ActiveShoppingItem).count() == 0


def test_task_crud_cli(monkeypatch, capsys):
    # Add task: name, desc, freq=3 (specific_days), weekdays="2 5" (Tue, Fri -> 1, 4)
    feed_inputs(monkeypatch, ["Basura", "Sacar bolsas", "3", "2 5"])
    admin.add_task()
    assert "created" in capsys.readouterr().out

    with get_db() as db:
        t = db.query(Task).one()
        assert (t.name, t.frequency_type, t.frequency_config) == ("Basura", "specific_days", {"weekdays": [1, 4]})

    admin.list_tasks()
    assert "Basura" in capsys.readouterr().out

    # Edit task: pick 1, new name, keep desc, change_freq=y, freq=9 (every_x_days), days=10
    feed_inputs(monkeypatch, ["1", "Sacar basura", "", "y", "9", "10"])
    admin.edit_task()
    with get_db() as db:
        t = db.query(Task).one()
        assert (t.name, t.frequency_type, t.frequency_config) == ("Sacar basura", "every_x_days", {"days": 10})

    # Delete task (soft delete)
    feed_inputs(monkeypatch, ["1", "Sacar basura"])
    admin.delete_task()
    with get_db() as db:
        assert db.query(Task).one().is_active is False


def test_delete_task_cli_cleans_up_unrated_checks(monkeypatch, users):
    from datetime import timedelta
    from app.models import TaskCheck
    from app.services import check_service as cs, photo_service
    from factories import jpeg_bytes, local_today, make_task

    task_id = make_task("Pulir pisos")
    unrated_photo = photo_service.save_photo(jpeg_bytes(), local_today(), 10)
    rated_photo = photo_service.save_photo(jpeg_bytes(), local_today() - timedelta(days=1), 11)
    with get_db() as db:
        db.add(TaskCheck(day=local_today(), kind=cs.KIND_PHOTO, slot=1, task_id=task_id, photo_path=unrated_photo))
        db.add(TaskCheck(
            day=local_today() - timedelta(days=1), kind=cs.KIND_PHOTO, slot=1, task_id=task_id,
            photo_path=rated_photo, rating=4,
        ))

    feed_inputs(monkeypatch, ["1", "Pulir pisos"])
    admin.delete_task()

    with get_db() as db:
        assert db.get(Task, task_id).is_active is False
        remaining = db.query(TaskCheck).filter(TaskCheck.task_id == task_id).all()
        assert len(remaining) == 1
        assert remaining[0].rating == 4
    assert photo_service.photo_file(unrated_photo) is None
    assert photo_service.photo_file(rated_photo) is not None


def test_csv_import_and_export_round_trip(monkeypatch, tmp_path, users):
    groceries_csv = tmp_path / "groceries.csv"
    groceries_csv.write_text(
        "name,category,purchase_count\n"
        "Café,Despensa,15\n"
        "BadCat,NoExiste,2\n"
        "Leche,Carnes y Lácteos,12\n",
        encoding="utf-8",
    )
    tasks_csv = tmp_path / "tasks.csv"
    tasks_csv.write_text(
        "name,description,frequency_type,frequency_value\n"
        "Tender cama,Cada mañana,daily,\n"
        "Sacar basura,Mar y Vie,specific_days,\"1,4\"\n"
        "BadTask,,unknown,\n"
        "Filtro agua,Cada 60 días,every_x_days,60\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(admin, "UPDATE_MODE", False)
    feed_inputs(monkeypatch, [str(groceries_csv)])
    admin.import_groceries()
    feed_inputs(monkeypatch, [str(tasks_csv)])
    admin.import_tasks()

    with get_db() as db:
        assert db.query(GroceryItem).count() == 2
        assert db.query(Task).count() == 3

    # Skip mode leaves existing unchanged; update mode overwrites
    groceries_csv.write_text("name,category,purchase_count\nCafé,Otros,99\n", encoding="utf-8")
    feed_inputs(monkeypatch, [str(groceries_csv)])
    admin.import_groceries()
    with get_db() as db:
        assert db.query(GroceryItem).filter(GroceryItem.name == "Café").one().purchase_count == 15

    monkeypatch.setattr(admin, "UPDATE_MODE", True)
    feed_inputs(monkeypatch, [str(groceries_csv)])
    admin.import_groceries()
    with get_db() as db:
        cafe = db.query(GroceryItem).filter(GroceryItem.name == "Café").one()
        assert (cafe.category, cafe.purchase_count) == ("Otros", 99)

    # Export to tmp_path/exports
    export_base = tmp_path / "exports"
    feed_inputs(monkeypatch, [str(export_base)])
    admin.export_data()
    folders = list(export_base.glob("household_export_*"))
    assert len(folders) == 1
    out = folders[0]
    with (out / "users.csv").open(encoding="utf-8") as f:
        assert len(list(csv.DictReader(f))) == 3
    with (out / "groceries.csv").open(encoding="utf-8") as f:
        assert len(list(csv.DictReader(f))) == 2
    with (out / "tasks.csv").open(encoding="utf-8") as f:
        exported_tasks = list(csv.DictReader(f))
        assert len(exported_tasks) == 3
        assert {r["frequency_value"] for r in exported_tasks} == {"", "1,4", "60"}


def test_agent_keys_cli(monkeypatch, capsys, users):
    from app.models import AgentKey
    from app.services.agent_key_service import user_for_key

    # Rosa is the 3rd user by name (Ana, Marta, Rosa)
    feed_inputs(monkeypatch, ["3", "Claude de Rosa"])
    admin.create_agent_key()
    out = capsys.readouterr().out
    key = next(word for word in out.split() if word.startswith("hogar_"))
    with get_db() as db:
        assert user_for_key(db, key).name == "Rosa"
        assert key not in db.query(AgentKey).one().key_hash  # only its hash is kept

    admin.list_agent_keys()
    out = capsys.readouterr().out
    assert "Claude de Rosa" in out and key not in out

    feed_inputs(monkeypatch, ["1"])
    admin.revoke_agent_key()
    assert "revoked" in capsys.readouterr().out
    with get_db() as db:
        assert user_for_key(db, key) is None


def test_deleting_a_user_deletes_their_health_and_keys(monkeypatch, capsys, users):
    from app.models import AgentKey, Ailment, Treatment
    from app.services import health_service as hs
    from app.services.agent_key_service import create_key

    from app.models import Caregiver, DoseLog, DoseReminder, MissedDoseAlert
    from factories import local_today

    with get_db() as db:
        metformina = hs.add_treatment(db, users[ROLE_HOUSEKEEPER], name="Metformina", dose_times="08:00").id
        hs.take_dose(db, users[ROLE_HOUSEKEEPER], metformina, "08:00")
        db.add(DoseReminder(treatment_id=metformina, day=local_today(), slot="08:00"))
        hs.add_ailment(db, users[ROLE_HOUSEKEEPER], name="Gripe")
        hs.add_treatment(db, users[ROLE_MANAGER], name="Vitamina D")
        create_key(db, users[ROLE_HOUSEKEEPER], "Agente")
        # Rosa and Marta look after each other, and Rosa marked a dose of Marta's
        hs.add_caregiver(db, users[ROLE_HOUSEKEEPER], users[ROLE_MANAGER])
        hs.add_caregiver(db, users[ROLE_MANAGER], users[ROLE_HOUSEKEEPER])
        db.add(MissedDoseAlert(treatment_id=metformina, day=local_today(), slot="08:00"))
        hierro = hs.add_treatment(db, users[ROLE_MANAGER], name="Hierro").id
        hs.take_dose(db, users[ROLE_MANAGER], hierro, by=users[ROLE_HOUSEKEEPER])

    feed_inputs(monkeypatch, ["3", "Rosa"])
    admin.delete_user()
    with get_db() as db:
        assert db.get(User, users[ROLE_HOUSEKEEPER]) is None
        assert [t.name for t in db.query(Treatment)] == ["Vitamina D", "Hierro"]  # Marta's stay
        assert db.query(Ailment).count() == 0 and db.query(AgentKey).count() == 0
        assert [log.marked_by_user_id for log in db.query(DoseLog)] == [None]  # Marta's dose, without Rosa's name
        assert db.query(DoseReminder).count() == 0 and db.query(MissedDoseAlert).count() == 0
        assert db.query(Caregiver).count() == 0


def test_the_cli_offers_the_family_role(monkeypatch):
    from app.models import ROLE_FAMILY, ROLES
    feed_inputs(monkeypatch, [str(ROLES.index(ROLE_FAMILY) + 1)])
    assert admin.pick_role() == ROLE_FAMILY


def test_a_new_user_never_gets_a_deleted_users_id(monkeypatch, users):
    """The old phone's login and notifications point to the id: they'd be the new person's."""
    from app.models import PushSubscription
    from app.services import push_service, user_service

    rosa = users[ROLE_HOUSEKEEPER]  # the last user: SQLite would give this id again
    with get_db() as db:
        push_service.save_subscription(db, rosa, {"endpoint": "https://fcm.googleapis.com/rosa",
                                                  "keys": {"p256dh": "k", "auth": "a"}})
    feed_inputs(monkeypatch, ["3", "Rosa"])
    admin.delete_user()
    with get_db() as db:
        assert db.query(PushSubscription).count() == 0
        assert user_service.create_user(db, "Luisa", ROLE_HOUSEKEEPER, "blue", "secret123").id > rosa

    # From the CLI too
    feed_inputs(monkeypatch, ["2", "Luisa"])  # by name: Ana, Luisa, Marta
    admin.delete_user()
    monkeypatch.setattr(admin, "pick_role", lambda: ROLE_HOUSEKEEPER)
    monkeypatch.setattr(admin, "pick_color", lambda: "blue")
    monkeypatch.setattr(admin, "pick_password", lambda: "secret123")
    feed_inputs(monkeypatch, ["Carla"])
    admin.create_user()
    with get_db() as db:
        assert db.query(User).filter(User.name == "Carla").one().id == rosa + 2


def test_ids_of_users_deleted_by_older_versions_are_not_reused(users):
    """They weren't remembered then, but their phone may still be subscribed."""
    from app.services import push_service, user_service

    with get_db() as db:
        push_service.save_subscription(db, 40, {"endpoint": "https://fcm.googleapis.com/old",
                                                "keys": {"p256dh": "k", "auth": "a"}})
        db.flush()
        assert user_service.next_user_id(db) == 41
