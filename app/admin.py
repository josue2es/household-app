"""
Household admin CLI tool.

Usage:
    python -m app.admin              # Interactive menu
    python -m app.admin --update     # Same, but CSV imports overwrite duplicates

Run inside the container:
    docker compose exec household-app python -m app.admin
"""
import csv
import sys
from datetime import date, datetime
from getpass import getpass
from pathlib import Path
from typing import Callable, TypeVar

from sqlalchemy import func

from app.database import get_db
from app.household_scope import household_id, use_household
from app.models import (
    ActiveShoppingItem, AgentKey, Ailment, AilmentTreatment, BCRYPT_MAX_PASSWORD_BYTES, Caregiver, DEFAULT_HOUSEHOLD_ID,
    DoseLog, DoseReminder,
    GroceryItem, Invite, MissedDoseAlert,
    PushSubscription, ROLE_LABELS, ROLES, Task, Treatment, User, VitalSign, WorkShift,
)
from app.services import household_service as hh
from app.services.agent_key_service import create_key, list_keys, revoke_key
from app.services.check_service import delete_unrated_checks_of_task
from app.services.grocery_service import CATEGORIES
from app.services.photo_service import delete_photo
from app.services.task_service import (
    FREQUENCY_LABELS, NO_VALUE_TYPES, WEEKDAY_SHORT,
    frequency_config_to_value, parse_frequency_value, remove_task,
)
from app.services.user_service import AVATAR_COLORS, MIN_PASSWORD_LENGTH, next_user_id, remember_deleted_id

T = TypeVar("T")

# Parse command-line flags once at startup.
# argparse would be overkill for one flag — sys.argv is fine.
UPDATE_MODE = "--update" in sys.argv

VALID_CATEGORIES = set(CATEGORIES)
VALID_FREQUENCIES = set(FREQUENCY_LABELS)
WEEKDAY_NAMES = WEEKDAY_SHORT

FREQUENCY_OPTIONS_LIST = [
    ("daily",         "Diario"),
    ("weekly",        "Semanal (día específico)"),
    ("specific_days", "Días específicos de la semana"),
    ("monthly",       "Mensual (día específico)"),
    ("once",          "Una sola vez (fecha específica)"),
    ("weekly_any",    "Semanal (cualquier día)"),
    ("monthly_any",   "Mensual (cualquier día)"),
    ("bimonthly_any", "Bimestral (cualquier día)"),
    ("every_x_days",  "Cada X días"),
]


# ============================================================
# Shared CLI helpers
# ============================================================

def print_header(title: str) -> None:
    """Render a header bar so menus visually separate from output."""
    print()
    print("=" * 50)
    print(f"  {title}")
    print("=" * 50)


def prompt(message: str) -> str:
    """Read input with a consistent prompt style, stripping surrounding whitespace."""
    return input(f"{message}: ").strip()


def pause() -> None:
    """Wait for the user to acknowledge a result before redrawing the menu."""
    input("\nPress Enter to continue...")


def _run_menu(
    title: str,
    options: list[tuple[str, str, Callable[[], None], bool]],
    *,
    exit_label: str = "Back to main menu",
    exit_message: str | None = None,
    banner: Callable[[], str] | None = None,
) -> None:
    """Generic numbered menu loop shared by the main menu and every submenu."""
    actions = {key: (fn, should_pause) for key, _, fn, should_pause in options}
    while True:
        print_header(title)
        if banner and banner():
            print(f"  {banner()}")
        print()
        for key, label, _, _ in options:
            print(f"  {key}. {label}")
        print(f"  0. {exit_label}")
        print()

        choice = prompt("Choose an option")
        if choice == "0":
            if exit_message:
                print(exit_message)
            return
        if choice in actions:
            fn, should_pause = actions[choice]
            fn()
            if should_pause:
                pause()
        else:
            print(f"\nInvalid choice: '{choice}'")
            pause()


def _pick_from_list(
    items: list[T],
    format_item: Callable[[int, T], str],
    prompt_label: str,
    *,
    header: str | None = None,
    default: T | None = None,
    cancel_option: bool = False,
    invalid_label: str = "selection",
) -> T | None:
    """Show a numbered list and return the chosen item, default (on Enter), or None."""
    if header:
        print(f"\n  {header}")
    else:
        print()
    for idx, item in enumerate(items, start=1):
        marker = "  ← current" if default is not None and item == default else ""
        print(f"{format_item(idx, item)}{marker}")
    if cancel_option:
        print("    0. Cancel")
    print()

    label = f"{prompt_label} [Enter to keep '{default}']" if default is not None else prompt_label
    choice = prompt(label)
    if choice == "":
        return default if default is not None else None
    if cancel_option and choice == "0":
        return None
    try:
        idx = int(choice)
        if not 1 <= idx <= len(items):
            raise ValueError
        return items[idx - 1]
    except ValueError:
        print(f"Invalid {invalid_label}: '{choice}'")
        return None


def _prompt_int(
    message: str,
    *,
    min_val: int | None = None,
    max_val: int | None = None,
    default: int | None = None,
    invalid_msg: str | None = None,
) -> int | None:
    """Prompt for an integer in [min_val, max_val]. Returns default on invalid/empty if given."""
    raw = prompt(message)
    if raw == "" and default is not None:
        return default
    try:
        val = int(raw)
        if (min_val is not None and val < min_val) or (max_val is not None and val > max_val):
            raise ValueError
        return val
    except ValueError:
        print(invalid_msg or f"Invalid number: '{raw}'")
        return default


def _format_frequency(ftype: str, config: dict) -> str:
    """Return a compact human-readable frequency string for table display."""
    if ftype == "daily":
        return "Diario"
    if ftype == "once":
        return f"Una vez ({config.get('date', '?')})"
    if ftype == "weekly":
        day = config.get("weekday", "?")
        name = WEEKDAY_NAMES[day] if isinstance(day, int) and 0 <= day <= 6 else str(day)
        return f"Semanal ({name})"
    if ftype == "specific_days":
        days = config.get("weekdays", [])
        names = ", ".join(WEEKDAY_NAMES[d] for d in days if 0 <= d <= 6)
        return f"Días específicos ({names})"
    if ftype == "monthly":
        return f"Mensual (día {config.get('day', '?')})"
    if ftype in ("weekly_any", "monthly_any", "bimonthly_any"):
        return FREQUENCY_LABELS[ftype]
    if ftype == "every_x_days":
        return f"Cada {config.get('days', '?')} días"
    return ftype


def _print_table(
    columns: list[tuple[str, int, str]],
    rows: list[tuple],
    empty_msg: str,
    unit: str,
) -> None:
    """Print an aligned CLI table with a header, dashed separator, and row count."""
    if not rows:
        print(f"\n({empty_msg})")
        return
    print()
    print("  " + " ".join(f"{title:{align}{width}}" if width else title for title, width, align in columns))
    print("  " + " ".join("-" * (width or 24) for _, width, _ in columns))
    for row in rows:
        print("  " + " ".join(
            f"{val:{align}{width}}" if width else str(val)
            for val, (_, width, align) in zip(row, columns)
        ))
    print(f"\n  {len(rows)} {unit}")


# ============================================================
# Menus
# ============================================================

def main_menu() -> None:
    """Top-level menu loop. Returns when the user picks 0."""
    update_note = "[Update mode: CSV imports will overwrite existing items]" if UPDATE_MODE else ""

    def banner() -> str:
        return "\n  ".join(line for line in (_household_line(), update_note) if line)

    _run_menu(
        "Household Admin",
        [
            ("1", "Manage users", users_menu, False),
            ("2", "Manage groceries", groceries_menu, False),
            ("3", "Manage tasks", tasks_menu, False),
            ("4", "Import grocery items from CSV", import_groceries, True),
            ("5", "Import tasks from CSV", import_tasks, True),
            ("6", "Export current data to CSV", export_data, True),
            ("7", "Manage agent keys (MCP)", agent_keys_menu, False),
            ("8", "Households (families)", households_menu, False),
        ],
        exit_label="Exit",
        exit_message="\nGoodbye!",
        banner=banner,
    )


def groceries_menu() -> None:
    _run_menu("Manage Groceries", [
        ("1", "List all groceries", list_groceries, True),
        ("2", "Add grocery item", add_grocery, True),
        ("3", "Edit grocery item", edit_grocery, True),
        ("4", "Delete grocery item", delete_grocery, True),
    ])


def tasks_menu() -> None:
    _run_menu("Manage Tasks", [
        ("1", "List all tasks", list_tasks, True),
        ("2", "Add task", add_task, True),
        ("3", "Edit task", edit_task, True),
        ("4", "Delete task", delete_task, True),
    ])


def users_menu() -> None:
    """Submenu for user management. Returns to main menu when user picks 0."""
    _run_menu("User Management", [
        ("1", "List all users", list_users, True),
        ("2", "Create new user", create_user, True),
        ("3", "Change user password", change_user_password, True),
        ("4", "Edit user (name / color / role)", edit_user, True),
        ("5", "Delete user", delete_user, True),
    ])


def agent_keys_menu() -> None:
    """Each person's keys for their AI agent (see app/services/agent_key_service.py)."""
    _run_menu("Agent Keys (MCP)", [
        ("1", "List agent keys", list_agent_keys, True),
        ("2", "Create a key for a user", create_agent_key, True),
        ("3", "Revoke a key", revoke_agent_key, True),
    ])


def households_menu() -> None:
    """The families on this server. Everything else in this tool works on one of them at a time."""
    _run_menu("Households", [
        ("1", "List households and their login links", list_all_households, True),
        ("2", "Work with another household", switch_household, True),
        ("3", "Add a household", add_household, True),
        ("4", "Rename a household", edit_household, True),
        ("5", "Delete a household", remove_household, True),
    ], banner=_household_line)


# ============================================================
# Households
# ============================================================
def _household_line() -> str:
    """Which household this tool is working with; nothing if there's only one."""
    households = hh.list_households()
    if len(households) == 1:
        return ""
    current = next(h for h in households if h.id == household_id())
    return f"[Household {current.id}: {current.name}]"


def list_all_households() -> None:
    _print_table([("ID", 4, "<"), ("Name", 28, "<"), ("Login link", 0, "<")],
                 [(h.id, h.name, h.login_path) for h in hh.list_households()], "No households", "household(s)")
    print("\n  Put the app's address before the link: https://hogar.example.com/casa/...")
    print("  With a single household nobody needs it: /login goes straight to it.")


def _pick_household(message: str) -> hh.HouseholdInfo | None:
    return _pick_from_list(hh.list_households(), lambda idx, h: f"  {idx}. {h.name}", message, cancel_option=True)


def switch_household() -> None:
    household = _pick_household("Work with which household?")
    if household is not None:
        use_household(household.id)
        print(f"\n✓ Everything in this tool is now about '{household.name}'.")


def add_household() -> None:
    """A new family with its first admin."""
    print()
    name = prompt("Name of the household (e.g. 'Familia Pérez')")
    if not name:
        print("Cancelled (empty name).")
        return
    admin_name = prompt("Name of its first admin")
    if not admin_name:
        print("Cancelled (empty name).")
        return
    password = pick_password()
    if password is None:
        return
    first = len(hh.list_households()) == 1
    try:
        household = hh.create_household(name, admin_name, password)
    except ValueError as e:
        print(f"\n✗ {e}")
        return
    print(f"\n✓ '{household.name}' created, with {admin_name} as its admin. Its login link, after the app's address:\n")
    print(f"    {household.login_path}\n")
    print("  Each phone opens it once. To add its people, catalog or tasks here: 'Work with another household'.")
    if first:
        print("\n  The login page no longer shows everybody's names. Phones that are logged in aren't affected;")
        print("  the others need their own household's link (option 1, or the Usuarios page).")


def edit_household() -> None:
    household = _pick_household("Rename which household?")
    if household is None:
        return
    name = prompt(f"New name [{household.name}]")
    if name:
        try:
            hh.rename_household(household.id, name)
        except ValueError as e:
            print(f"\n✗ {e}")
            return
        print("\n✓ Household renamed.")


def remove_household() -> None:
    household = _pick_household("Delete which household?")
    if household is None:
        return
    if household.id == DEFAULT_HOUSEHOLD_ID:
        print("\nThe first household can't be deleted.")
        return
    print(f"\n⚠ This will permanently delete '{household.name}' with everything it has: people, tasks,")
    print("  photos, shopping list and health information. Backups made before still have it.")
    if prompt(f"Type the name '{household.name}' to confirm") != household.name:
        print("Cancelled.")
        return
    hh.delete_household(household.id)
    if household_id() == household.id:
        use_household(DEFAULT_HOUSEHOLD_ID)
    print(f"\n✓ '{household.name}' deleted.")


# ============================================================
# Agent keys
# ============================================================
def _when(moment) -> str:
    return moment.strftime("%Y-%m-%d %H:%M") if moment else "never"


def list_agent_keys() -> None:
    """Print every key that still works (revoked ones are left out)."""
    with get_db() as db:
        rows = [
            (k.id, k.user.name if k.user else "?", k.label, f"{k.hint}…", _when(k.created_at),
             _when(k.last_used_at))
            for k in list_keys(db)
        ]
    _print_table(
        [("ID", 4, "<"), ("User", 16, "<"), ("Name", 26, "<"), ("Key", 14, "<"), ("Created", 17, "<"),
         ("Last used", 0, "<")],
        rows, "No agent keys", "key(s) in use",
    )


def create_agent_key() -> None:
    """Make a key for a user's agent. It's shown once: it can't be read back later."""
    user = pick_user("Create a key for which user?")
    if user is None:
        return
    label = prompt("Name for the key (e.g. 'Claude en mi laptop')")
    try:
        with get_db() as db:
            _, key = create_key(db, user["id"], label)
    except ValueError as e:
        print(f"\n✗ {e}")
        return
    print(f"\n✓ Key for {user['name']}. Copy it now: it won't be shown again.\n")
    print(f"    {key}\n")
    print("  The agent sends it as the header  Authorization: Bearer <key>  (SSE),")
    print("  or in the MCP_USER_KEY environment variable (stdio).")


def revoke_agent_key() -> None:
    """Stop a key from working, right away."""
    with get_db() as db:
        keys = [{"id": k.id, "user": k.user.name if k.user else "?", "label": k.label, "hint": k.hint}
                for k in list_keys(db)]
    if not keys:
        print("\n(No agent keys)")
        return
    key = _pick_from_list(keys, lambda idx, k: f"  {idx}. {k['user']}: {k['label']} ({k['hint']}…)",
                          "Revoke which key?", cancel_option=True)
    if key is None:
        return
    with get_db() as db:
        revoke_key(db, key["id"])
    print(f"\n✓ Key '{key['label']}' of {key['user']} revoked: it no longer works.")


# ============================================================
# Groceries operations
# ============================================================

def list_groceries() -> None:
    """Print a table of all grocery items sorted by category then name."""
    with get_db() as db:
        rows = [
            (i.id, i.name, i.category, i.purchase_count)
            for i in db.query(GroceryItem).order_by(GroceryItem.category, GroceryItem.name)
        ]
    _print_table(
        [("ID", 4, "<"), ("Nombre", 28, "<"), ("Categoría", 22, "<"), ("Compras", 7, ">")],
        rows, "No grocery items found", "artículo(s) en total",
    )


def add_grocery() -> None:
    print()
    name = prompt("Item name")
    if not name:
        print("Cancelled (empty name).")
        return

    with get_db() as db:
        existing = db.query(GroceryItem).filter(func.lower(GroceryItem.name) == name.lower()).first()
        if existing:
            print(f"Item '{existing.name}' already exists (category: {existing.category}).")
            return

    category = pick_category()
    if category is None:
        return

    count = _prompt_int("Purchase count [0]", min_val=0, default=0, invalid_msg="Invalid purchase count, using 0.")
    with get_db() as db:
        db.add(GroceryItem(name=name.strip(), category=category, purchase_count=count))
    print(f"\n✓ '{name}' added to the catalog (category: {category}).")


def edit_grocery() -> None:
    item = pick_grocery("Edit which item?")
    if item is None:
        return

    print(f"\nCurrent: name='{item['name']}', category='{item['category']}', purchase_count={item['count']}")
    print("(Press Enter to keep the current value)\n")

    new_name = prompt(f"New name [{item['name']}]") or item["name"]
    new_category = pick_category(default=item["category"])
    if new_category is None:
        return
    new_count = _prompt_int(
        f"Purchase count [{item['count']}]",
        min_val=0, default=item["count"],
        invalid_msg=f"Invalid purchase count, keeping {item['count']}.",
    )

    with get_db() as db:
        if new_name.lower() != item["name"].lower():
            if db.query(GroceryItem).filter(func.lower(GroceryItem.name) == new_name.lower()).first():
                print(f"\nName '{new_name}' already taken.")
                return
        gi = db.get(GroceryItem, item["id"])
        gi.name, gi.category, gi.purchase_count = new_name.strip(), new_category, new_count

    print("\n✓ Item updated.")


def delete_grocery() -> None:
    item = pick_grocery("Delete which item?")
    if item is None:
        return

    with get_db() as db:
        active_count = db.query(ActiveShoppingItem).filter(
            ActiveShoppingItem.item_id == item["id"],
            ActiveShoppingItem.is_purchased.is_(False),
        ).count()

    print(f"\n⚠ This will permanently delete '{item['name']}' from the catalog.")
    if active_count > 0:
        print(f"  It is currently on the active shopping list ({active_count} entry). That entry will also be removed.")

    if prompt("Type 'delete' to confirm").lower() != "delete":
        print("Cancelled.")
        return

    with get_db() as db:
        gi = db.get(GroceryItem, item["id"])
        if gi:
            for entry in gi.shopping_entries:
                db.delete(entry)
            db.delete(gi)

    print(f"\n✓ '{item['name']}' deleted from the catalog.")


def pick_grocery(message: str) -> dict | None:
    """Show a numbered list of grocery items, prompt for selection."""
    with get_db() as db:
        rows = [
            {"id": i.id, "name": i.name, "category": i.category, "count": i.purchase_count}
            for i in db.query(GroceryItem).order_by(GroceryItem.category, GroceryItem.name)
        ]
    if not rows:
        print("\n(No grocery items in catalog)")
        return None
    return _pick_from_list(
        rows, lambda idx, r: f"  {idx:>3}. {r['name']:<28} {r['category']:<22} ({r['count']} compras)",
        message, cancel_option=True,
    )


def pick_category(default: str | None = None) -> str | None:
    """Show a numbered list of categories. Returns the chosen category or None on cancel."""
    return _pick_from_list(
        sorted(VALID_CATEGORIES), lambda idx, c: f"  {idx:>2}. {c}", "Pick a category",
        header="Available categories:", default=default, invalid_label="category choice",
    )


# ============================================================
# Tasks operations
# ============================================================

def list_tasks() -> None:
    """Print a table of all active tasks."""
    with get_db() as db:
        rows = [
            (t.id, t.name, _format_frequency(t.frequency_type, t.frequency_config or {}),
             (t.description[:40] + "…" if len(t.description or "") > 40 else (t.description or "")))
            for t in db.query(Task).filter(Task.is_active.is_(True)).order_by(Task.name)
        ]
    _print_table(
        [("ID", 4, "<"), ("Nombre", 28, "<"), ("Frecuencia", 28, "<"), ("Descripción", 0, "<")],
        rows, "No tasks found", "tarea(s) en total",
    )


def add_task() -> None:
    print()
    name = prompt("Task name")
    if not name:
        print("Cancelled (empty name).")
        return

    with get_db() as db:
        existing = db.query(Task).filter(
            Task.is_active.is_(True), func.lower(Task.name) == name.lower()
        ).first()
        if existing:
            print(f"Task '{existing.name}' already exists.")
            return

    description = prompt("Description (optional, press Enter to skip)") or ""
    result = pick_frequency()
    if result is None:
        return
    ftype, fconfig = result

    with get_db() as db:
        db.add(Task(
            name=name.strip(),
            description=description,
            frequency_type=ftype,
            frequency_config=fconfig,
            is_active=True,
        ))
    print(f"\n✓ Task '{name}' created ({_format_frequency(ftype, fconfig)}).")


def edit_task() -> None:
    task = pick_task("Edit which task?")
    if task is None:
        return

    print(f"\nCurrent: name='{task['name']}'")
    print(f"         description='{task['desc'] or '(none)'}'")
    print(f"         frequency='{_format_frequency(task['ftype'], task['fconfig'])}'")
    print("(Press Enter to keep the current value)\n")

    new_name = prompt(f"New name [{task['name']}]") or task["name"]
    new_desc = prompt(f"Description [{task['desc'] or 'none'}]") or task["desc"]

    if prompt("Change frequency? (y/N)").lower() == "y":
        result = pick_frequency()
        if result is None:
            return
        new_ftype, new_fconfig = result
    else:
        new_ftype, new_fconfig = task["ftype"], task["fconfig"]

    with get_db() as db:
        if new_name.lower() != task["name"].lower():
            conflict = db.query(Task).filter(
                Task.is_active.is_(True), func.lower(Task.name) == new_name.lower()
            ).first()
            if conflict:
                print(f"\nTask name '{new_name}' already taken.")
                return
        t = db.get(Task, task["id"])
        t.name = new_name.strip()
        t.description = new_desc
        t.frequency_type = new_ftype
        t.frequency_config = new_fconfig

    print("\n✓ Task updated.")


def delete_task() -> None:
    task = pick_task("Delete which task?")
    if task is None:
        return

    print(f"\n⚠ This will deactivate '{task['name']}' (completion history is preserved).")
    if prompt(f"Type the task name '{task['name']}' to confirm") != task["name"]:
        print("Cancelled.")
        return

    with get_db() as db:
        remove_task(db, task["id"])
        photos = delete_unrated_checks_of_task(db, task["id"])
    for path in photos:
        delete_photo(path)
    print(f"\n✓ Task '{task['name']}' deactivated.")


def pick_task(message: str) -> dict | None:
    """Show a numbered list of active tasks, prompt for selection."""
    with get_db() as db:
        rows = [
            {"id": t.id, "name": t.name, "desc": t.description or "",
             "ftype": t.frequency_type, "fconfig": t.frequency_config or {}}
            for t in db.query(Task).filter(Task.is_active.is_(True)).order_by(Task.name).all()
        ]
    if not rows:
        print("\n(No active tasks)")
        return None
    return _pick_from_list(
        rows,
        lambda idx, r: f"  {idx:>3}. {r['name']:<30} {_format_frequency(r['ftype'], r['fconfig'])}",
        message,
        cancel_option=True,
    )


def pick_frequency() -> tuple[str, dict] | None:
    """Interactive frequency picker. Returns (ftype, fconfig) or None on cancel."""
    chosen = _pick_from_list(
        FREQUENCY_OPTIONS_LIST,
        lambda idx, opt: f"  {idx:>2}. {opt[1]}",
        "Pick a frequency type",
        header="Frequency types:",
        cancel_option=True,
        invalid_label="choice",
    )
    if chosen is None:
        return None
    ftype, _ = chosen
    fconfig = _prompt_frequency_config(ftype)
    return (ftype, fconfig) if fconfig is not None else None


def _prompt_frequency_config(ftype: str) -> dict | None:
    """Prompt for config details of a given frequency type. Returns dict or None on cancel."""
    if ftype in NO_VALUE_TYPES:
        return {}

    if ftype == "every_x_days":
        days = _prompt_int("Number of days (e.g. 14)", min_val=1, invalid_msg="Invalid number of days.")
        return {"days": days} if days is not None else None

    if ftype == "weekly":
        print()
        for idx, name in enumerate(WEEKDAY_NAMES, start=1):
            print(f"  {idx}. {name}")
        print()
        idx = _prompt_int("Pick weekday (1=Lun … 7=Dom)", min_val=1, max_val=7, invalid_msg="Invalid weekday.")
        return {"weekday": idx - 1} if idx is not None else None

    if ftype == "specific_days":
        print()
        for idx, name in enumerate(WEEKDAY_NAMES, start=1):
            print(f"  {idx}. {name}")
        print()
        val = prompt("Enter weekday numbers separated by spaces or commas (e.g. 2 5)")
        try:
            parts = [int(p.strip()) for p in val.replace(",", " ").split() if p.strip()]
            if not parts or any(p < 1 or p > 7 for p in parts):
                raise ValueError
            return {"weekdays": sorted({p - 1 for p in parts})}
        except ValueError:
            print(f"Invalid weekdays: '{val}'")
            return None

    if ftype == "monthly":
        day = _prompt_int("Day of month (1–31)", min_val=1, max_val=31, invalid_msg="Invalid day.")
        return {"day": day} if day is not None else None

    if ftype == "once":
        val = prompt("Date (YYYY-MM-DD)")
        try:
            return {"date": date.fromisoformat(val).isoformat()}
        except ValueError:
            print(f"Invalid date: '{val}'. Use YYYY-MM-DD format.")
            return None

    return {}


# ============================================================
# User operations
# ============================================================

def list_users() -> None:
    """Print a table of all users."""
    with get_db() as db:
        rows = [
            (u.id, u.name, u.role, "yes" if u.is_active else "no", u.avatar_color,
             u.created_at.strftime("%Y-%m-%d %H:%M") if u.created_at else "?")
            for u in db.query(User).order_by(User.name)
        ]
    _print_table(
        [("ID", 4, "<"), ("Name", 20, "<"), ("Role", 12, "<"), ("Active", 7, "<"), ("Color", 14, "<"), ("Created", 0, "<")],
        rows, "No users found", "user(s) total",
    )


def create_user() -> None:
    """Interactively create a new user."""
    print()
    name = prompt("New user name")
    if not name:
        print("Cancelled (empty name).")
        return

    with get_db() as db:
        if db.query(User).filter(func.lower(User.name) == name.lower()).first():
            print(f"User '{name}' already exists.")
            return

    role = pick_role()
    if role is None:
        return
    color = pick_color()
    if color is None:
        return
    password = pick_password()
    if password is None:
        return

    with get_db() as db:
        user = User(id=next_user_id(db), name=name, role=role, avatar_color=color, is_active=True)
        user.set_password(password)
        db.add(user)
    print(f"\n✓ User '{name}' created successfully.")


def change_user_password() -> None:
    """Change a user's password without affecting any other field."""
    user = pick_user("Change password for which user?")
    if user is None:
        return
    password = pick_password()
    if password is None:
        return

    with get_db() as db:
        db.get(User, user["id"]).set_password(password)
    print(f"\n✓ Password updated for '{user['name']}'.")


def edit_user() -> None:
    """Edit a user's name, avatar color or role."""
    user = pick_user("Edit which user?")
    if user is None:
        return

    print(f"\nCurrent: name='{user['name']}', color='{user['color']}', role='{user['role']}'")
    print("(Press Enter to keep the current value)\n")

    new_name = prompt(f"New name [{user['name']}]") or user["name"]
    new_color = pick_color(default=user["color"])
    if new_color is None:
        return
    new_role = pick_role(default=user["role"])
    if new_role is None:
        return

    with get_db() as db:
        if (
            new_name.lower() != user["name"].lower()
            and db.query(User).filter(func.lower(User.name) == new_name.lower(), User.id != user["id"]).first()
        ):
            print(f"\nName '{new_name}' already taken.")
            return
        u = db.get(User, user["id"])
        u.name, u.avatar_color, u.role = new_name, new_color, new_role

    print("\n✓ User updated.")


def delete_user() -> None:
    """Delete a user. Asks for explicit confirmation."""
    user = pick_user("Delete which user?")
    if user is None:
        return

    print(f"\n⚠ This will delete '{user['name']}' permanently, with their health information,")
    print("  working hours and agent keys. Their task completion history and grocery additions will become")
    print("  orphan records. (To keep everything, deactivate them from the app instead.)")
    if prompt(f"Type the username '{user['name']}' to confirm") != user["name"]:
        print("Cancelled.")
        return

    with get_db() as db:
        u = db.get(User, user["id"])
        if u:
            # Health information is nobody else's: it goes with the person.
            treatment_ids = [tid for (tid,) in db.query(Treatment.id).filter(Treatment.user_id == u.id)]
            if treatment_ids:
                for model in (DoseReminder, MissedDoseAlert, AilmentTreatment):
                    db.query(model).filter(model.treatment_id.in_(treatment_ids)).delete()
            db.query(Caregiver).filter((Caregiver.person_id == u.id) | (Caregiver.caregiver_id == u.id)).delete()
            db.query(Invite).filter(Invite.created_by_user_id == u.id).delete()
            # Doses and vital signs they noted for someone in their care stay, without their name
            db.query(DoseLog).filter(DoseLog.marked_by_user_id == u.id).update({"marked_by_user_id": None})
            db.query(VitalSign).filter(VitalSign.noted_by_user_id == u.id).update({"noted_by_user_id": None})
            # Shifts they corrected stay marked as corrected, without their name
            db.query(WorkShift).filter(WorkShift.corrected_by_user_id == u.id).update({"corrected_by_user_id": None})
            for model in (DoseLog, Treatment, Ailment, VitalSign, WorkShift, AgentKey, PushSubscription):
                db.query(model).filter(model.user_id == u.id).delete()
            remember_deleted_id(db, u.id)
            db.delete(u)
    print(f"\n✓ User '{user['name']}' deleted.")


def pick_user(message: str) -> dict | None:
    """Show a numbered list of users, prompt for selection."""
    with get_db() as db:
        rows = [
            {"id": u.id, "name": u.name, "color": u.avatar_color, "role": u.role}
            for u in db.query(User).order_by(User.name)
        ]
    if not rows:
        print("\n(No users to choose from)")
        return None
    return _pick_from_list(rows, lambda idx, u: f"  {idx}. {u['name']} ({u['role']}, {u['color']})",
                           message, cancel_option=True)


def pick_role(default: str | None = None) -> str | None:
    """Show a numbered list of roles. Returns the chosen role or None on cancel."""
    return _pick_from_list(ROLES, lambda idx, r: f"  {idx}. {r} ({ROLE_LABELS[r]})", "Pick a role",
                           header="Roles:", default=default, invalid_label="role choice")


def pick_color(default: str | None = None) -> str | None:
    """Show a numbered list of colors. Returns the chosen color name or None on cancel."""
    return _pick_from_list(AVATAR_COLORS, lambda idx, c: f"  {idx:>2}. {c}", "Pick a color",
                           header="Available colors:", default=default, invalid_label="color choice")


def pick_password() -> str | None:
    """Prompt twice for a password. Returns the password or None on cancel/mismatch."""
    pw1 = getpass(f"New password (hidden, min {MIN_PASSWORD_LENGTH} chars): ")
    if not pw1:
        print("Cancelled (empty password).")
        return None
    if len(pw1) < MIN_PASSWORD_LENGTH:
        print(f"Password too short (min {MIN_PASSWORD_LENGTH} chars).")
        return None
    if len(pw1.encode("utf-8")) > BCRYPT_MAX_PASSWORD_BYTES:
        print(f"Password too long (max {BCRYPT_MAX_PASSWORD_BYTES} bytes; letters like ñ or á count as 2).")
        return None
    if pw1 != getpass("Repeat password: "):
        print("Passwords don't match.")
        return None
    return pw1


# ============================================================
# CSV Imports
# ============================================================

def _apply_csv_rows(
    rows: list[dict],
    load_existing: Callable,
    update_existing: Callable,
    create_new: Callable,
) -> dict:
    """Upsert validated CSV rows in skip or update mode and return summary counts."""
    stats = {"created": 0, "updated": 0, "skipped": 0, "errors": 0}
    with get_db() as db:
        existing = load_existing(db)
        for row in rows:
            try:
                key = row["name"].lower()
                if key in existing:
                    if UPDATE_MODE:
                        update_existing(existing[key], row)
                        stats["updated"] += 1
                    else:
                        stats["skipped"] += 1
                else:
                    db.add(create_new(row))
                    stats["created"] += 1
            except Exception as e:
                print(f"  Error on row '{row.get('name', '?')}': {e}")
                stats["errors"] += 1
    return stats


def _run_csv_import(
    title: str,
    intro: str,
    required_cols: set[str],
    clean_row: Callable[[dict, int], dict | None],
    apply_rows: Callable[[list[dict]], dict],
    update_msg: str,
    skip_msg: str,
) -> None:
    """Shared interactive flow for importing groceries or tasks from CSV."""
    print_header(title)
    print(intro)

    path_str = prompt("Path to CSV file")
    if not path_str:
        print("Cancelled.")
        return
    path = Path(path_str).expanduser()
    if not path.is_file():
        print(f"File not found: {path}")
        return

    # Validate the whole file first so bad headers fail before touching the DB.
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            missing = required_cols - set(reader.fieldnames or [])
            if missing:
                print(f"Missing required columns: {', '.join(sorted(missing))}")
                return
            rows = [
                cleaned
                for line_num, raw in enumerate(reader, start=2)
                if (cleaned := clean_row(raw, line_num)) is not None
            ]
    except OSError as e:
        print(f"Could not read file: {e}")
        return

    if not rows:
        print("CSV is empty (no valid data rows).")
        return

    print(f"\nFound {len(rows)} row(s). Importing...")
    print(f"[{update_msg if UPDATE_MODE else skip_msg}]\n")

    stats = apply_rows(rows)
    print(f"\n  Created:    {stats['created']}\n  Updated:    {stats['updated']}"
          f"\n  Skipped:    {stats['skipped']}\n  Row errors: {stats['errors']}")


def _clean_grocery_row(raw: dict, line_num: int) -> dict | None:
    name = (raw.get("name") or "").strip()
    category = (raw.get("category") or "").strip()
    count_str = (raw.get("purchase_count") or "0").strip()

    if not name:
        print(f"  Line {line_num}: skipped — name is empty")
        return None
    if category not in VALID_CATEGORIES:
        print(f"  Line {line_num}: skipped — invalid category '{category}'")
        return None
    try:
        count = int(count_str) if count_str else 0
        if count < 0:
            raise ValueError
    except ValueError:
        print(f"  Line {line_num}: skipped — invalid purchase_count '{count_str}'")
        return None
    return {"name": name, "category": category, "purchase_count": count}


def _apply_grocery_rows(rows: list[dict]) -> dict:
    def _update(item: GroceryItem, row: dict) -> None:
        item.category, item.purchase_count = row["category"], row["purchase_count"]

    return _apply_csv_rows(
        rows,
        lambda db: {i.name.lower(): i for i in db.query(GroceryItem)},
        _update,
        lambda row: GroceryItem(**row),
    )


def import_groceries() -> None:
    """Bulk-import grocery items from a CSV file."""
    intro = (
        "\nExpected CSV columns: name, category, purchase_count\n"
        f"Categories: {', '.join(sorted(VALID_CATEGORIES))}\n\n"
        "Example row:  Café,Despensa,15\n"
    )
    _run_csv_import(
        "Import Grocery Items", intro, {"name", "category", "purchase_count"},
        _clean_grocery_row, _apply_grocery_rows,
        "Update mode: existing items will be overwritten",
        "Skip mode: existing items will be left alone",
    )


def _parse_frequency_value(ftype: str, fvalue: str, line_num: int) -> dict | None:
    """Parse a CSV frequency_value into Task.frequency_config, or print and return None."""
    try:
        return parse_frequency_value(ftype, fvalue)
    except ValueError as e:
        print(f"  Line {line_num}: skipped — {e}")
        return None


def _clean_task_row(raw: dict, line_num: int) -> dict | None:
    name = (raw.get("name") or "").strip()
    description = (raw.get("description") or "").strip()
    ftype = (raw.get("frequency_type") or "").strip().lower()
    fvalue = (raw.get("frequency_value") or "").strip()

    if not name:
        print(f"  Line {line_num}: skipped — name is empty")
        return None
    if ftype not in VALID_FREQUENCIES:
        print(f"  Line {line_num}: skipped — invalid frequency_type '{ftype}'")
        return None
    config = _parse_frequency_value(ftype, fvalue, line_num)
    if config is None:
        return None
    return {"name": name, "description": description, "frequency_type": ftype, "frequency_config": config}


def _apply_task_rows(rows: list[dict]) -> dict:
    def _update(task: Task, row: dict) -> None:
        task.description = row["description"]
        task.frequency_type = row["frequency_type"]
        task.frequency_config = row["frequency_config"]

    return _apply_csv_rows(
        rows,
        lambda db: {t.name.lower(): t for t in db.query(Task).filter(Task.is_active.is_(True))},
        _update,
        lambda row: Task(is_active=True, **row),
    )


def import_tasks() -> None:
    """Bulk-import tasks from a CSV file."""
    intro = (
        "\nExpected CSV columns: name, description, frequency_type, frequency_value\n\n"
        "frequency_value depends on frequency_type:\n"
        "  daily          (leave empty)\n"
        "  weekly         weekday number 0-6 (0=Mon, 6=Sun)\n"
        "  monthly        day of month 1-31\n"
        "  specific_days  comma-separated weekdays, e.g. 1,4\n"
        "  once           date in YYYY-MM-DD format\n"
        "  weekly_any     (leave empty) — once per week, any day\n"
        "  monthly_any    (leave empty) — once per month, any day\n"
        "  bimonthly_any  (leave empty) — once per two-month block, any day\n"
        "  every_x_days   number of days — reappears X days after last completion\n\n"
        'Example row:  Sacar la basura,Martes y viernes,specific_days,"1,4"\n'
    )
    _run_csv_import(
        "Import Tasks", intro, {"name", "description", "frequency_type", "frequency_value"},
        _clean_task_row, _apply_task_rows,
        "Update mode: tasks with matching name will be overwritten",
        "Skip mode: tasks with matching name will be left alone",
    )


# ============================================================
# CSV Export
# ============================================================

_frequency_config_to_value = frequency_config_to_value


def _write_csv(path: Path, headers: list[str], rows: list[tuple]) -> int:
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        writer.writerows(rows)
    return len(rows)


def export_data() -> None:
    """Export users, groceries, and tasks to a timestamped folder of CSVs."""
    print_header("Export Data")

    default_dir = Path("./exports")
    print(f"\nExports go to a timestamped subfolder under: {default_dir.resolve()}")
    print("(Press Enter to use the default, or type a different base path)\n")

    base = Path(prompt("Base folder [./exports]") or str(default_dir)).expanduser()
    target = base / f"household_export_{datetime.now():%Y-%m-%d_%H-%M-%S}"
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        print(f"Could not create folder: {e}")
        return

    print(f"\nExporting to: {target.resolve()}\n")

    # Read everything in a single DB session; password hashes are never exported.
    with get_db() as db:
        user_rows = [
            (u.name, u.role, u.is_active, u.avatar_color, u.created_at.isoformat() if u.created_at else "")
            for u in db.query(User).order_by(User.name).all()
        ]
        grocery_rows = [
            (item.name, item.category, item.purchase_count)
            for item in db.query(GroceryItem).order_by(GroceryItem.name).all()
        ]
        task_rows = [
            (t.name, t.description, t.frequency_type,
             _frequency_config_to_value(t.frequency_type, t.frequency_config or {}))
            for t in db.query(Task).filter(Task.is_active.is_(True)).order_by(Task.name).all()
        ]

    user_count = _write_csv(target / "users.csv", ["name", "role", "is_active", "avatar_color", "created_at"], user_rows)
    grocery_count = _write_csv(target / "groceries.csv", ["name", "category", "purchase_count"], grocery_rows)
    task_count = _write_csv(target / "tasks.csv", ["name", "description", "frequency_type", "frequency_value"], task_rows)

    print(f"  users.csv:     {user_count} row(s)")
    print(f"  groceries.csv: {grocery_count} row(s)")
    print(f"  tasks.csv:     {task_count} row(s)")
    print(f"\n✓ Done. Files saved to {target.resolve()}")


# ============================================================
# Entry point
# ============================================================

if __name__ == "__main__":
    use_household(DEFAULT_HOUSEHOLD_ID)  # until they pick another one
    try:
        main_menu()
    except KeyboardInterrupt:
        print("\n\nInterrupted. Bye!")
        sys.exit(0)