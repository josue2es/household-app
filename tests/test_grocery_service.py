"""The shopping list: adding, buying, undoing and suggestions."""
import pytest

from app.database import get_db
from app.models import ActiveShoppingItem, GroceryItem
from app.services import grocery_service as gs


def add(name, user_id, category="Otros"):
    with get_db() as db:
        return gs.add_to_active_list(db, item_name=name, user_id=user_id, category=category).id


def item(name):
    with get_db() as db:
        found = db.query(GroceryItem).filter(GroceryItem.name == name).one()
        return found.purchase_count, found.category


def pending_names():
    with get_db() as db:
        return sorted(e.item.name for e in gs.get_active_list(db))


def test_new_item_goes_to_the_catalog_with_its_category(users):
    add("Mantequilla", users["housekeeper"], "Carnes y Lácteos")
    assert item("Mantequilla") == (0, "Carnes y Lácteos")
    assert pending_names() == ["Mantequilla"]


def test_existing_item_is_not_listed_twice(users):
    first = add("Leche", users["housekeeper"])
    second = add("  leche ", users["admin"])  # different case and spaces
    assert first == second
    assert pending_names() == ["Leche"]


def test_existing_item_keeps_its_category(users):
    add("Café", users["housekeeper"], "Despensa")
    with get_db() as db:
        db.query(ActiveShoppingItem).delete()
    add("Café", users["housekeeper"], "Otros")
    assert item("Café") == (0, "Despensa")


def test_buy_counts_once_even_on_a_double_tap(users):
    entry = add("Huevos", users["housekeeper"])
    for _ in range(2):
        with get_db() as db:
            gs.mark_as_purchased(db, entry)
    assert item("Huevos")[0] == 1
    assert pending_names() == []


def test_undo_purchase_puts_it_back(users):
    entry = add("Huevos", users["housekeeper"])
    with get_db() as db:
        gs.mark_as_purchased(db, entry)
    with get_db() as db:
        gs.undo_purchase(db, entry)
    assert item("Huevos")[0] == 0
    assert pending_names() == ["Huevos"]


def test_undo_purchase_when_it_was_added_again(users):
    entry = add("Huevos", users["housekeeper"])
    with get_db() as db:
        gs.mark_as_purchased(db, entry)
    add("Huevos", users["admin"])  # someone adds it again in the meantime
    with get_db() as db:
        gs.undo_purchase(db, entry)
    assert pending_names() == ["Huevos"]  # still listed once
    assert item("Huevos")[0] == 0


def test_remove_without_buying(users):
    entry = add("Pan", users["housekeeper"])
    with get_db() as db:
        gs.remove_from_active_list(db, entry)
    assert pending_names() == []
    assert item("Pan")[0] == 0


def test_suggestions_most_bought_first(users):
    with get_db() as db:
        db.add_all([GroceryItem(name="Tortillas", category="Despensa", purchase_count=30),
                    GroceryItem(name="Tomates", category="Frescos", purchase_count=12),
                    GroceryItem(name="Tostadas", category="Despensa", purchase_count=20)])
    with get_db() as db:
        assert [i.name for i in gs.search_suggestions(db)] == ["Tortillas", "Tostadas", "Tomates"]
        assert [i.name for i in gs.search_suggestions(db, "tom")] == ["Tomates"]


def test_notes(users):
    entry = add("Leche", users["housekeeper"])
    with get_db() as db:
        gs.set_note(db, entry, "  2 L, sin lactosa ")
    with get_db() as db:
        assert db.get(ActiveShoppingItem, entry).note == "2 L, sin lactosa"
        gs.set_note(db, entry, "")
    with get_db() as db:
        assert db.get(ActiveShoppingItem, entry).note is None
    with pytest.raises(ValueError, match="hasta"):
        with get_db() as db:
            gs.set_note(db, entry, "x" * 101)


def test_usual_items_not_on_the_list(users):
    with get_db() as db:
        db.add_all([GroceryItem(name="Tortillas", category="Despensa", purchase_count=30),
                    GroceryItem(name="Leche", category="Carnes y Lácteos", purchase_count=20),
                    GroceryItem(name="Velas", category="Otros", purchase_count=0)])  # never bought
    add("Leche", users["housekeeper"])
    with get_db() as db:
        assert [i.name for i in gs.usual_items_not_on_list(db)] == ["Tortillas"]


def test_share_text(users):
    add("Tomates", users["housekeeper"], "Frescos")
    leche = add("Leche", users["housekeeper"], "Carnes y Lácteos")
    add("Huevos", users["housekeeper"], "Carnes y Lácteos")
    with get_db() as db:
        gs.set_note(db, leche, "2 L")
    with get_db() as db:
        text = gs.share_text(db, gs.CATEGORIES)
    assert text == ("🛒 Lista de compras\n"
                    "• Frescos: Tomates\n"
                    "• Carnes y Lácteos: Huevos, Leche (2 L)")


@pytest.mark.parametrize("said, items", [
    ("leche, huevos y pan dulce", ["Leche", "Huevos", "Pan dulce"]),
    ("Agrega tortillas y aguacates.", ["Tortillas", "Aguacates"]),
    ("necesitamos café e hilo dental", ["Café", "Hilo dental"]),
    ("jabón; jabón", ["Jabón"]),
    ("", []),
])
def test_split_spoken_list(said, items):
    assert gs.split_spoken_list(said) == items


def test_change_an_items_category(users):
    add("Velas", users["housekeeper"], "Otros")
    with get_db() as db:
        gs.set_item_category(db, "velas", "Limpieza del Hogar")
    assert item("Velas")[1] == "Limpieza del Hogar"
    with pytest.raises(ValueError):
        with get_db() as db:
            gs.set_item_category(db, "Velas", "Juguetes")
