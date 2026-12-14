"""Pinning tests for MCP server tools and frequency helpers."""
import pytest

from app import mcp_server as ms
from app.database import get_db
from app.models import TaskCheck
from app.services import check_service as cs
from factories import local_today, make_task


@pytest.mark.parametrize("ftype, fvalue, expected", [
    ("daily", "", {}),
    ("weekly_any", "", {}),
    ("monthly_any", "", {}),
    ("bimonthly_any", "", {}),
    ("every_x_days", "14", {"days": 14}),
    ("weekly", "2", {"weekday": 2}),
    ("specific_days", "4, 1, 1", {"weekdays": [1, 4]}),
    ("monthly", "15", {"day": 15}),
    ("once", "2026-05-01", {"date": "2026-05-01"}),
])
def test_parse_freq_config_valid(ftype, fvalue, expected):
    config, err = ms._parse_freq_config(ftype, fvalue)
    assert err is None
    assert config == expected


@pytest.mark.parametrize("ftype, fvalue", [
    ("every_x_days", "0"),
    ("every_x_days", "abc"),
    ("weekly", "7"),
    ("weekly", "-1"),
    ("specific_days", ""),
    ("specific_days", "1,9"),
    ("monthly", "0"),
    ("monthly", "32"),
    ("once", "not-a-date"),
    ("unknown", ""),
])
def test_parse_freq_config_invalid(ftype, fvalue):
    config, err = ms._parse_freq_config(ftype, fvalue)
    assert config == {}
    assert err is not None


@pytest.mark.parametrize("ftype, config, expected", [
    ("daily", {}, "Diario"),
    ("weekly_any", {}, "Semanal (cualquier día)"),
    ("monthly_any", {}, "Mensual (cualquier día)"),
    ("bimonthly_any", {}, "Bimestral (cualquier día)"),
    ("every_x_days", {"days": 10}, "Cada 10 días"),
    ("weekly", {"weekday": 0}, "Semanal (Lun)"),
    ("specific_days", {"weekdays": [1, 4]}, "Días específicos (Mar, Vie)"),
    ("monthly", {"day": 5}, "Mensual (día 5)"),
    ("once", {"date": "2026-05-01"}, "Una vez (2026-05-01)"),
])
def test_format_freq(ftype, config, expected):
    assert ms._format_freq(ftype, config) == expected


def test_task_tools_flow(users):
    msg = ms.add_task("Lavar platos", "daily", "", "Después de comer")
    assert "Lavar platos" in msg
    assert "Diario" in msg

    pending = ms.list_pending_tasks()
    assert len(pending) == 1
    assert pending[0]["name"] == "Lavar platos"
    assert pending[0]["description"] == "Después de comer"
    assert pending[0]["frequency"] == "Diario"
    assert pending[0]["requires_photo"] is False
    task_id = pending[0]["id"]

    # Completing with unknown user returns error
    assert "not found" in ms.complete_task(task_id, "Nadie")

    # Completing with valid user moves task to completed list
    assert "marked as completed" in ms.complete_task(task_id, "Rosa")
    assert ms.list_pending_tasks() == []
    completed = ms.list_completed_tasks()
    assert len(completed) == 1
    assert completed[0]["id"] == task_id
    assert completed[0]["completed_by"] == "Rosa"

    # Deleting task deactivates it
    assert "deactivated" in ms.delete_task(task_id)
    assert "not found or already inactive" in ms.delete_task(task_id)


def test_complete_task_refuses_photo_check(users):
    task_id = make_task("Sacar basura")
    with get_db() as db:
        db.add(TaskCheck(day=local_today(), kind=cs.KIND_PHOTO, slot=1, task_id=task_id))

    pending = ms.list_pending_tasks()
    assert pending[0]["requires_photo"] is True
    msg = ms.complete_task(task_id, "Rosa")
    assert "photo checks" in msg
    assert ms.list_completed_tasks() == []


def test_shopping_tools_flow(users):
    with get_db() as db:
        from app.models import GroceryItem
        db.add(GroceryItem(name="Leche", category="Carnes y Lácteos", purchase_count=3))

    assert "not found" in ms.add_to_shopping_list("Leche", "Nadie")
    assert "added" in ms.add_to_shopping_list("Leche", "Rosa")
    assert "added" in ms.add_to_shopping_list("Huevos", "Ana")

    items = ms.get_shopping_list()
    assert {i["name"] for i in items} == {"Leche", "Huevos"}
    by_name = {i["name"]: i for i in items}
    assert by_name["Leche"]["added_by"] == "Rosa"
    assert by_name["Leche"]["category"] == "Carnes y Lácteos"
    assert by_name["Huevos"]["category"] == "Otros"

    assert "marked as purchased" in ms.mark_item_purchased(by_name["Leche"]["entry_id"])
    assert "removed" in ms.remove_from_shopping_list(by_name["Huevos"]["entry_id"])
    assert ms.get_shopping_list() == []


def test_delete_task_cleans_up_unrated_checks(users):
    from datetime import timedelta
    from app.services import photo_service
    from factories import jpeg_bytes

    task_id = make_task("Limpiar vidrios")
    unrated_photo = photo_service.save_photo(jpeg_bytes(), local_today(), 1)
    rated_photo = photo_service.save_photo(jpeg_bytes(), local_today() - timedelta(days=1), 2)
    with get_db() as db:
        db.add(TaskCheck(day=local_today(), kind=cs.KIND_PHOTO, slot=1, task_id=task_id, photo_path=unrated_photo))
        db.add(TaskCheck(
            day=local_today() - timedelta(days=1), kind=cs.KIND_PHOTO, slot=1, task_id=task_id,
            photo_path=rated_photo, rating=5,
        ))

    assert "deactivated" in ms.delete_task(task_id)

    with get_db() as db:
        remaining = db.query(TaskCheck).filter(TaskCheck.task_id == task_id).all()
        assert len(remaining) == 1
        assert remaining[0].rating == 5
    assert photo_service.photo_file(unrated_photo) is None
    assert photo_service.photo_file(rated_photo) is not None
