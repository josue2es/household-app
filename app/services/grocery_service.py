"""
Grocery service — Module 2 logic.

Key responsibilities:
  - Fetching the current pending shopping list.
  - Producing the dropdown suggestions sorted by purchase frequency.
  - Adding items to the active list (creating new GroceryItem rows when needed).
  - Marking items as purchased (which increments the popularity counter).
"""
import re
from datetime import datetime
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.models import GroceryItem, ActiveShoppingItem


CATEGORIES = [
    "Despensa",
    "Frescos",
    "Carnes y Lácteos",
    "Panadería",
    "Cuidado Personal",
    "Limpieza del Hogar",
    "Mascotas",
    "Otros",
]


def get_active_list(db: Session) -> list[ActiveShoppingItem]:
    """Items currently on the shopping list (not yet bought)."""
    return (
        db.query(ActiveShoppingItem)
        .options(joinedload(ActiveShoppingItem.item), joinedload(ActiveShoppingItem.added_by))
        .filter(ActiveShoppingItem.is_purchased.is_(False))
        .order_by(ActiveShoppingItem.added_at.desc())
        .all()
    )


def search_suggestions(db: Session, query: str = "", limit: int | None = None) -> list[GroceryItem]:
    """
    Suggestions for the smart-add combo box.

    Sort logic:
      1. Most-purchased first  (purchase_count DESC)
      2. Recently bought as tiebreaker  (last_purchased_at DESC)

    If the user typed something, filter by name LIKE '%query%'.
    """
    q = db.query(GroceryItem)

    if query.strip():
        # Case-insensitive match — SQLite's LIKE is case-insensitive for ASCII.
        like = f"%{query.strip()}%"
        q = q.filter(GroceryItem.name.ilike(like))

    q = q.order_by(
        GroceryItem.purchase_count.desc(),
        GroceryItem.last_purchased_at.desc().nullslast(),
        GroceryItem.name.asc(),
    )
    if limit is not None:
        q = q.limit(limit)
    return q.all()


def add_to_active_list(
    db: Session,
    item_name: str,
    user_id: int,
    category: str = "Food",
) -> ActiveShoppingItem:
    """
    Add an item to the shopping list.

    Behavior:
      - If the item exists in the library AND is not already pending, add it.
      - If it exists AND is already pending, do nothing (no duplicates).
      - If it doesn't exist, create a new GroceryItem first, then add it.
    """
    name_clean = item_name.strip()
    if not name_clean:
        raise ValueError("Item name cannot be empty")

    # Look up or create the library item (case-insensitive match)
    item = (
        db.query(GroceryItem)
        .filter(func.lower(GroceryItem.name) == name_clean.lower())
        .first()
    )
    if item is None:
        item = GroceryItem(name=name_clean, category=category, purchase_count=0)
        db.add(item)
        db.flush()

    # Check for an existing pending entry (avoid duplicates)
    existing = (
        db.query(ActiveShoppingItem)
        .filter(
            ActiveShoppingItem.item_id == item.id,
            ActiveShoppingItem.is_purchased.is_(False),
        )
        .first()
    )
    if existing:
        return existing

    entry = ActiveShoppingItem(
        item_id=item.id,
        added_by_user_id=user_id,
        is_purchased=False,
    )
    db.add(entry)
    db.flush()
    return entry


def mark_as_purchased(db: Session, active_item_id: int) -> None:
    """
    Mark an item as bought.

    Side effects:
      - Sets is_purchased=True and stamps purchased_at.
      - Increments purchase_count on the parent GroceryItem
        (this is what powers the "most bought first" sorting).
    """
    entry = (
        db.query(ActiveShoppingItem)
        .filter(ActiveShoppingItem.id == active_item_id)
        .first()
    )
    # Already bought (e.g. a double tap): don't count the purchase twice.
    if not entry or entry.is_purchased:
        return

    now = datetime.utcnow()
    entry.is_purchased = True
    entry.purchased_at = now
    entry.item.purchase_count += 1
    entry.item.last_purchased_at = now


def undo_purchase(db: Session, active_item_id: int) -> None:
    """
    Undo mark_as_purchased (the "Deshacer" button right after it): the item
    goes back on the list and its purchase_count goes back down.

    last_purchased_at keeps the new time; it only breaks ties when sorting
    suggestions. If the item was added to the list again in the meantime,
    the old entry stays bought, so the item isn't listed twice.
    """
    entry = db.get(ActiveShoppingItem, active_item_id)
    if entry is None or not entry.is_purchased:
        return

    entry.item.purchase_count = max(0, entry.item.purchase_count - 1)
    already_listed = (
        db.query(ActiveShoppingItem)
        .filter(
            ActiveShoppingItem.item_id == entry.item_id,
            ActiveShoppingItem.is_purchased.is_(False),
        )
        .first()
    )
    if already_listed is None:
        entry.is_purchased = False
        entry.purchased_at = None


def remove_from_active_list(db: Session, active_item_id: int) -> None:
    """
    Remove an item from the active list WITHOUT marking it purchased.

    Use case: user added something by mistake.
    Important: this does NOT increment purchase_count.
    """
    entry = (
        db.query(ActiveShoppingItem)
        .filter(ActiveShoppingItem.id == active_item_id)
        .first()
    )
    if entry:
        db.delete(entry)

def list_fingerprint(db: Session) -> tuple:
    """Changes whenever the shopping list does (live updates, see app/live.py)."""
    return tuple(
        tuple(row) for row in db.query(ActiveShoppingItem.id, ActiveShoppingItem.note)
        .filter(ActiveShoppingItem.is_purchased.is_(False))
        .order_by(ActiveShoppingItem.id)
    )


NOTE_MAX_LENGTH = 100


def set_note(db: Session, active_item_id: int, note: str) -> None:
    """Quantity or details for an item on the list ("2 L, sin lactosa"); empty removes it."""
    entry = db.get(ActiveShoppingItem, active_item_id)
    if entry is None or entry.is_purchased:
        raise ValueError("Ese artículo ya no está en la lista")
    note = (note or "").strip()
    if len(note) > NOTE_MAX_LENGTH:
        raise ValueError(f"La nota puede tener hasta {NOTE_MAX_LENGTH} caracteres")
    entry.note = note or None


def usual_items_not_on_list(db: Session, limit: int = 8) -> list[GroceryItem]:
    """The most often bought items that aren't on the list now (one-tap suggestions)."""
    on_list = db.query(ActiveShoppingItem.item_id).filter(ActiveShoppingItem.is_purchased.is_(False))
    return (
        db.query(GroceryItem)
        .filter(GroceryItem.purchase_count > 0, GroceryItem.id.not_in(on_list))
        .order_by(GroceryItem.purchase_count.desc(), GroceryItem.name)
        .limit(limit)
        .all()
    )


def category_sort_key(category: str, category_order: list[str] = CATEGORIES) -> tuple[int, str]:
    """Sort categories in store order, putting unknown categories last."""
    pos = category_order.index(category) if category in category_order else len(category_order)
    return pos, category


def share_text(db: Session, category_order: list[str]) -> str:
    """The list as a message to send (WhatsApp, ...), one line per category."""
    by_category: dict[str, list[str]] = {}
    for entry in get_active_list(db):
        name = f"{entry.item.name} ({entry.note})" if entry.note else entry.item.name
        by_category.setdefault(entry.item.category, []).append(name)

    lines = ["🛒 Lista de compras"]
    lines += [f"• {category}: {', '.join(sorted(names, key=str.lower))}"
              for category, names in sorted(by_category.items(), key=lambda pair: category_sort_key(pair[0], category_order))]
    return "\n".join(lines)


def set_item_category(db: Session, item_name: str, category: str) -> None:
    """Move a catalog item to another category (the ⋮ menu's "Cambiar categoría")."""
    if category not in CATEGORIES:
        raise ValueError("Categoría no válida")
    item = db.query(GroceryItem).filter(func.lower(GroceryItem.name) == item_name.strip().lower()).first()
    if item is None:
        raise ValueError("Ese artículo no está en el catálogo")
    item.category = category


# Words people start with when they dictate ("agrega leche y huevos")
_SPOKEN_PREFIX = re.compile(
    r"^\s*(agrega(r|me)?|añade|añadir|pon(er|me)?|anota(r)?|compra(r)?|necesito|necesitamos|"
    r"hay que comprar|falta(n)?)\b[\s:,]*",
    re.IGNORECASE,
)
_SPOKEN_SEPARATORS = re.compile(r"\s*(?:,|;|\.|\by\b|\be\b|\btambién\b|\bademás\b)\s*", re.IGNORECASE)


def split_spoken_list(text: str) -> list[str]:
    """
    Turn what someone said into item names:
    "Agrega leche, huevos y pan dulce" -> ["Leche", "Huevos", "Pan dulce"].
    """
    text = _SPOKEN_PREFIX.sub("", text or "")
    items, seen = [], set()
    for part in _SPOKEN_SEPARATORS.split(text):
        part = part.strip(" .")
        if part and part.lower() not in seen:
            seen.add(part.lower())
            items.append(part[0].upper() + part[1:])
    return items
