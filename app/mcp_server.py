"""
Household App MCP Server.

Exposes task, grocery and health tools so AI agents can read and update
the app without going through the web UI.

Who is calling:
- With a person's own agent key (made on the Salud page or with the Admin
  CLI, see app/services/agent_key_service.py), the agent acts as that
  person, with that person's role: it can only do what they can do in the
  app, and only it can read and write their health information.
- With the household's shared key (MCP_API_KEY), or locally without a key,
  it's the first household's agent, as before: tasks and groceries, but no
  health information.
Either way it only reaches the data of one household (app/household_scope.py).
In SSE mode the key comes in each request's Authorization header; in stdio
mode, from the MCP_USER_KEY environment variable.

Run locally:
    uv run python -m app.mcp_server

The server uses stdio transport by default, which is what MCP clients
(Claude Desktop, Claude Code, etc.) expect when they launch it as a
subprocess.
"""
import sys
from pathlib import Path

# When launched by `mcp dev` or a client subprocess, the project root
# may not be on sys.path. This ensures `app.*` imports always resolve.
sys.path.insert(0, str(Path(__file__).parent.parent))

import os
import secrets
from dataclasses import dataclass
from datetime import date, timedelta, timezone
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from app.database import get_db
from app.household_scope import ALL_HOUSEHOLDS
from app.models import DEFAULT_HOUSEHOLD_ID, ROLE_ADMIN, ROLE_HOUSEKEEPER, ROLE_MANAGER, SOURCE_AGENT, User, Task, TaskCheck
from app.services import health_service as hs
from app.services import shift_service as shifts
from app.services import vitals_service as vs
from app.services.agent_key_service import user_for_key
from app.services.task_service import (
    LOCAL_TZ,
    WEEKDAY_SHORT,
    get_tasks_for_today,
    task_scope,
    _active_tasks,
    complete_task as svc_complete_task,
    remove_task as svc_remove_task,
    create_task as svc_create_task,
    parse_frequency_value,
)
from app.services.check_service import (
    KIND_PHOTO,
    delete_unrated_checks_of_task,
    local_today,
    task_needs_photo,
)
from app.services.photo_service import delete_photo
from app.services.grocery_service import (
    get_active_list,
    add_to_active_list,
    mark_as_purchased,
    remove_from_active_list,
)

mcp = MCPServer(
    "household-app",
    instructions=(
        "The household's app: chores (tasks), the shopping list, and each person's health "
        "(treatments, supplements, dose times, ailments and vital signs). Write what you add in Spanish, the app's "
        "language.\n\n"
        "Keys. Each call comes with one of two kinds of key. The household's shared key acts "
        "for the whole house: it sees every task, and complete_task and add_to_shopping_list "
        "need user_name to say who did it. A person's own agent key (it starts with \"hogar_\"; "
        "they make it in the app, under Salud → Conectar tu agente) always acts as that person, "
        "with their role's permissions: leave user_name empty. With a person's key the task "
        "tools show the tasks that person sees in the app (a family member: only the ones "
        "assigned to them), and only admins and managers can add or delete tasks.\n\n"
        "Working hours. The housekeeper clocks in and out in the app; get_work_hours reads a week of it. "
        "A housekeeper's key sees their own hours, an admin's or manager's everyone's, and a family "
        "member's none. Clocking in and correcting a time are done only in the app.\n\n"
        "Health. The health tools work only with a person's own key, and only on that "
        "person's information. When the person mentions a medicine they started, changed or "
        "stopped, or something they feel or felt, keep their health information up to date: "
        "read it with get_my_health first, so you update an entry instead of adding it twice. "
        "When something stops, end it (end_treatment, end_ailment) so its history is kept; "
        "delete only what was entered by mistake. A treatment's kind is \"medical\" (prescribed for "
        "an ailment) or \"supplement\" (vitamins and other daily supplements, on a nutritionist's "
        "advice or the person's own choice): the app lists them apart. When a treatment was prescribed or "
        "taken for an ailment, link them (treatment_ids in log_ailment and update_ailment, or ailment_ids in "
        "add_treatment and update_treatment): the person looks up a past ailment to see what they took for it. Either kind can have dose times "
        "(\"08:00, 20:00\"): with reminders on, the app notifies the person once at each one, "
        "unless that dose is already marked taken. When the person says they took a dose, mark it with "
        "log_dose, using the time from today_doses in get_my_health; when they chose not to take "
        "one, use skip_dose; undo_dose fixes a mistake, and get_dose_history "
        "shows how they have been taking it. A treatment can also count what's left (stock, "
        "units_per_dose): marking doses lowers it and the app warns when it's running out, so "
        "when they buy more, set the new total with update_treatment. When they tell you a blood pressure, "
        "glucose, weight or temperature they measured, note it with log_vital_sign; get_vital_signs reads "
        "the earlier ones, to see how it changes. The app shows them as charts and doesn't judge them.\n\n"
        "Privacy. The household can see each person's health information unless an entry is "
        "private, or the person hides all of it (set_health_hidden). Those the person named as their "
        "caregivers in the app still see what isn't private, and may have marked a dose or noted a "
        "vital sign for them. Vital signs, like doses, are only for the person and their caregivers. "
        "You can't reach the health information of the people this person cares for: that's only in "
        "the app. Ask before sharing "
        "something sensitive, and mark it private if they want."
    ),
)


# ============================================================
# Internal helpers (not tools — never called by the AI directly)
# ============================================================

def _resolve_user(household: int, user_name: str) -> tuple[int, str | None]:
    """
    Look up a user of this household by name.
    Returns (user_id, None) on success or (0, error_message) on failure.
    """
    with get_db(household) as db:
        user = db.query(User).filter(User.name == user_name, User.is_active.is_(True),
                                     User.has_login.is_(True)).first()
        if not user:
            return 0, f"User '{user_name}' not found. Check the name and try again."
        return user.id, None


@dataclass(frozen=True)
class Caller:
    """
    Who is calling: a person (their own agent key), or the household's agent (user_id None).
    Each tool opens the database with get_db(caller.household_id): only that
    household's data.
    """
    user_id: int | None = None
    name: str | None = None
    role: str | None = None
    household_id: int = DEFAULT_HOUSEHOLD_ID

    @property
    def is_person(self) -> bool:
        return self.user_id is not None

    def as_user(self) -> dict:
        return {"id": self.user_id, "name": self.name, "role": self.role}


# The shared key (MCP_API_KEY), or no key at all, is the first household's. The
# others' agents use personal keys.
HOUSEHOLD = Caller()

NEEDS_PERSONAL_KEY = (
    "Health information needs this person's own agent key: make one in the app "
    "(Salud → Conectar tu agente) and use it instead of the household's key."
)


def _bearer(ctx: Context | None) -> str | None:
    """The key this call came with: the request's bearer token (SSE), or MCP_USER_KEY (stdio)."""
    headers = None
    if ctx is not None:
        try:
            headers = ctx.headers
        except ValueError:  # called outside a request
            headers = None
    if headers is not None:
        auth = headers.get("authorization") or headers.get("Authorization") or ""
        return auth[7:].strip() if auth[:7].lower() == "bearer " else None
    return os.getenv("MCP_USER_KEY") or None


def _is_shared_key(key: str) -> bool:
    shared = (os.getenv("MCP_API_KEY") or "").strip()
    return bool(shared) and secrets.compare_digest(key.encode(), shared.encode())


def _caller(ctx: Context | None) -> Caller:
    """
    Who is calling. Without a key, or with the shared one, the household.
    A key that isn't anyone's (revoked, mistyped, or of a deactivated person)
    is refused: taking it for the household would give it more permissions,
    not fewer. In SSE mode BearerAuthMiddleware already refused it; in stdio
    mode this is the only check, so every tool calls this first.
    """
    key = _bearer(ctx)
    if key is None or _is_shared_key(key):
        return HOUSEHOLD
    with get_db(ALL_HOUSEHOLDS) as db:
        user = user_for_key(db, key)
        if user is None:
            raise ToolError("This agent key doesn't work: it was revoked, it's mistyped, or its "
                            "person was deactivated. Make a new one in the app (Salud → Conectar tu agente).")
        return Caller(user.id, user.name, user.role, user.household_id)


def _acting_user(caller: Caller, user_name: str) -> tuple[int, str, str | None]:
    """
    Who does the action: the caller themselves with a personal key (user_name
    may be left empty, or must be theirs), or the named user for the
    household's agent. Returns (user_id, name, error).
    """
    if caller.is_person:
        if user_name and user_name.strip().lower() != caller.name.lower():
            return 0, "", (f"This key belongs to {caller.name}: it can only act as {caller.name}, "
                           f"not as {user_name}.")
        return caller.user_id, caller.name, None
    if not user_name:
        return 0, "", "Say which user does it (user_name)."
    user_id, err = _resolve_user(caller.household_id, user_name)
    return user_id, user_name, err


def _can_manage_tasks(caller: Caller) -> str | None:
    """None if the caller may create or delete tasks, otherwise why not."""
    if caller.is_person and caller.role not in (ROLE_ADMIN, ROLE_MANAGER):
        return f"Only admins and managers can create or delete tasks; {caller.name} can't."
    return None


def _task_scope(caller: Caller) -> tuple[int | None, bool]:
    """The tasks this caller sees: a person's as in the app, the household's agent all of them."""
    return task_scope(caller.as_user()) if caller.is_person else (None, False)


def _parse_freq_config(ftype: str, fvalue: str) -> tuple[dict, str | None]:
    """
    Convert a frequency_value string into the JSON config dict the Task model stores.
    Returns (config_dict, None) on success or ({}, error_message) on failure.
    """
    try:
        return parse_frequency_value(ftype, fvalue), None
    except ValueError as e:
        return {}, str(e)


_PLAIN_FREQ_LABELS = {
    "daily": "Diario",
    "weekly_any": "Semanal (cualquier día)",
    "monthly_any": "Mensual (cualquier día)",
    "bimonthly_any": "Bimestral (cualquier día)",
}


def _format_freq(ftype: str, config: dict) -> str:
    if ftype in _PLAIN_FREQ_LABELS:
        return _PLAIN_FREQ_LABELS[ftype]
    if ftype == "every_x_days":
        return f"Cada {config.get('days', '?')} días"
    if ftype == "weekly":
        return f"Semanal ({WEEKDAY_SHORT[config.get('weekday', 0)]})"
    if ftype == "specific_days":
        names = ", ".join(WEEKDAY_SHORT[d] for d in config.get("weekdays", []))
        return f"Días específicos ({names})"
    if ftype == "monthly":
        return f"Mensual (día {config.get('day', '?')})"
    if ftype == "once":
        return f"Una vez ({config.get('date', '?')})"
    return ftype


# ============================================================
# Task tools
# ============================================================

@mcp.tool()
def list_pending_tasks(ctx: Context | None = None) -> list[dict]:
    """
    Return the tasks that are pending for today (with a person's key: the
    ones they see in the app).
    Includes both scheduled tasks (specific day/date) and flexible tasks
    (weekly_any, monthly_any, bimonthly_any, every_x_days).
    Each item includes: id, name, description, frequency, frequency_type,
    requires_photo. Tasks with requires_photo=true are today's photo checks:
    they can only be completed from the app, by taking a photo.
    """
    today = local_today()
    caller = _caller(ctx)
    for_user, only_assigned = _task_scope(caller)
    with get_db(caller.household_id) as db:
        tasks, _ = get_tasks_for_today(db, for_user, today, load_user=False, only_assigned=only_assigned)
        photo_needed = {
            tid for (tid,) in db.query(TaskCheck.task_id).filter(
                TaskCheck.day == today,
                TaskCheck.kind == KIND_PHOTO,
                TaskCheck.photo_path.is_(None),
            )
        }
        return [
            {
                "id": t.id,
                "name": t.name,
                "description": t.description or "",
                "frequency": _format_freq(t.frequency_type, t.frequency_config or {}),
                "frequency_type": t.frequency_type,
                "requires_photo": t.id in photo_needed,
            }
            for t in tasks
        ]


@mcp.tool()
def list_completed_tasks(ctx: Context | None = None) -> list[dict]:
    """
    Return the tasks that have been completed today (within their active period;
    with a person's key: the ones they see in the app).
    Each item includes: id, name, frequency, completed_by, completed_at (local time HH:MM).
    """
    caller = _caller(ctx)
    for_user, only_assigned = _task_scope(caller)
    with get_db(caller.household_id) as db:
        _, pairs = get_tasks_for_today(db, for_user, load_user=True, only_assigned=only_assigned)
        result = []
        for task, log in pairs:
            local_time = log.completed_at.replace(tzinfo=timezone.utc).astimezone(LOCAL_TZ)
            result.append({
                "id": task.id,
                "name": task.name,
                "frequency": _format_freq(task.frequency_type, task.frequency_config or {}),
                "completed_by": log.user.name,
                "completed_at": local_time.strftime("%H:%M"),
            })
        return result


@mcp.tool()
def complete_task(task_id: int, user_name: str = "", ctx: Context | None = None) -> str:
    """
    Mark a task as completed and record who did it.

    Args:
        task_id:   The id of the task to complete (use list_pending_tasks to find it).
        user_name: The name of the user completing the task (must exist in the app).
                   With a person's own key, leave it empty: it's them.
    """
    caller = _caller(ctx)
    user_id, user_name, err = _acting_user(caller, user_name)
    if err:
        return err

    for_user, only_assigned = _task_scope(caller)
    with get_db(caller.household_id) as db:
        visible = _active_tasks(db, for_user, only_assigned=only_assigned)
        task = visible.filter(Task.id == task_id).first()
        if not task:
            return f"Task with id {task_id} not found or is inactive."
        if task_needs_photo(db, task_id, local_today()):
            return (f"'{task.name}' is one of today's photo checks: it can only be "
                    "completed from the app, by taking a photo of the finished work.")
        svc_complete_task(db, task_id, user_id)
        return f"✓ '{task.name}' marked as completed by {user_name}."


@mcp.tool()
def add_task(
    name: str,
    frequency_type: str,
    frequency_value: str = "",
    description: str = "",
    ctx: Context | None = None,
) -> str:
    """
    Create a new household task. With a person's own key, only admins and
    managers can do this.

    Args:
        name:            Task name.
        frequency_type:  One of: daily, weekly, specific_days, monthly, once,
                         weekly_any, monthly_any, bimonthly_any, every_x_days.
        frequency_value: Depends on frequency_type:
                           daily / weekly_any / monthly_any / bimonthly_any → leave empty
                           weekly        → weekday number 0–6 (0=Mon, 6=Sun)
                           specific_days → comma-separated weekdays, e.g. "1,4"
                           monthly       → day of month, e.g. "1"
                           once          → date as YYYY-MM-DD
                           every_x_days  → number of days, e.g. "14"
        description:     Optional description shown below the task name.
    """
    caller = _caller(ctx)
    refused = _can_manage_tasks(caller)
    if refused:
        return refused
    config, err = _parse_freq_config(frequency_type, frequency_value)
    if err:
        return err

    with get_db(caller.household_id) as db:
        task = svc_create_task(db, name, description, frequency_type, config)
        return f"✓ Task '{task.name}' created ({_format_freq(frequency_type, config)})."


@mcp.tool()
def delete_task(task_id: int, ctx: Context | None = None) -> str:
    """
    Deactivate a task so it no longer appears on the dashboard.
    The task's completion history is preserved in the database.
    With a person's own key, only admins and managers can do this.

    Args:
        task_id: The id of the task to delete (use list_pending_tasks to find it).
    """
    caller = _caller(ctx)
    refused = _can_manage_tasks(caller)
    if refused:
        return refused
    with get_db(caller.household_id) as db:
        task = db.query(Task).filter(Task.id == task_id, Task.is_active.is_(True)).first()
        if not task:
            return f"Task with id {task_id} not found or already inactive."
        name = task.name
        svc_remove_task(db, task_id)
        photos = delete_unrated_checks_of_task(db, task_id)
    for path in photos:
        delete_photo(path)
    return f"✓ Task '{name}' deactivated."


@mcp.tool()
def get_work_hours(week_of: str = "", ctx: Context | None = None) -> dict:
    """
    The housekeeper's working hours in one week (Monday to Sunday): when they
    arrived and left each day. With a housekeeper's own key, only theirs;
    family members can't see them. Read only: entries and exits are recorded
    and corrected in the app.

    Returns week_start, week_end and people: name, total_minutes, and shifts
    with day (YYYY-MM-DD, the day it started), entry and exit (local time
    HH:MM; the exit is null without one, and may be after midnight), minutes,
    state (finished, working, or missing_exit: they forgot to record it, so
    those hours aren't in the total) and corrected (an admin or manager
    changed or added it).

    Args:
        week_of: Any day of the week wanted, YYYY-MM-DD; empty for this week.
    """
    caller = _caller(ctx)
    if caller.is_person and caller.role not in (ROLE_ADMIN, ROLE_MANAGER, ROLE_HOUSEKEEPER):
        return {"error": f"Only admins, managers and the housekeeper can see the working hours; {caller.name} can't."}
    try:
        monday = shifts.week_start(date.fromisoformat(week_of.strip()) if week_of.strip() else local_today())
        sunday = monday + timedelta(days=6)
    except (ValueError, OverflowError):
        return {"error": f"Invalid date {week_of!r}: use YYYY-MM-DD."}
    only = caller.user_id if caller.role == ROLE_HOUSEKEEPER else None
    with get_db(caller.household_id) as db:
        return {
            "week_start": monday.isoformat(),
            "week_end": sunday.isoformat(),
            "people": [
                {
                    "name": person.name,
                    "total_minutes": person.minutes,
                    "shifts": [
                        {
                            "day": s.day.isoformat(),
                            "entry": f"{s.start:%H:%M}",
                            "exit": f"{s.end:%H:%M}" if s.end else None,
                            "minutes": s.minutes,
                            "state": "missing_exit" if s.missing_exit else "working" if s.ongoing else "finished",
                            "corrected": s.corrected_by is not None,
                        }
                        for s in person.shifts
                    ],
                }
                for person in shifts.week(db, monday, only)
            ],
        }


# ============================================================
# Grocery tools
# ============================================================

@mcp.tool()
def get_shopping_list(ctx: Context | None = None) -> list[dict]:
    """
    Return all items currently on the shopping list (not yet purchased).
    Each item includes: entry_id, name, category, added_by.
    Use entry_id with mark_item_purchased or remove_from_shopping_list.
    """
    caller = _caller(ctx)  # refuses a key that no longer works
    with get_db(caller.household_id) as db:
        entries = get_active_list(db)
        return [
            {
                "entry_id": e.id,
                "name": e.item.name,
                "category": e.item.category,
                "added_by": e.added_by.name,
            }
            for e in entries
        ]


@mcp.tool()
def add_to_shopping_list(item_name: str, user_name: str = "", ctx: Context | None = None) -> str:
    """
    Add an item to the shopping list.
    If the item already exists in the catalog, it is added directly.
    If it is a brand-new item, it is saved to the catalog under category 'Otros'.
    Use the web UI to assign the correct category to new items afterward.

    Args:
        item_name: Name of the grocery item to add.
        user_name: Name of the user adding the item (must exist in the app).
                   With a person's own key, leave it empty: it's them.
    """
    caller = _caller(ctx)
    user_id, user_name, err = _acting_user(caller, user_name)
    if err:
        return err

    with get_db(caller.household_id) as db:
        add_to_active_list(db, item_name=item_name, user_id=user_id, category="Otros")
        return f"✓ '{item_name}' added to the shopping list by {user_name}."


@mcp.tool()
def mark_item_purchased(entry_id: int, ctx: Context | None = None) -> str:
    """
    Mark a shopping list item as purchased.
    This increments the item's purchase count (used for autocomplete sorting).

    Args:
        entry_id: The entry_id from get_shopping_list.
    """
    caller = _caller(ctx)  # refuses a key that no longer works
    with get_db(caller.household_id) as db:
        mark_as_purchased(db, entry_id)
        return f"✓ Item (entry {entry_id}) marked as purchased."


@mcp.tool()
def remove_from_shopping_list(entry_id: int, ctx: Context | None = None) -> str:
    """
    Remove an item from the shopping list without marking it as purchased.
    Use this when an item was added by mistake.

    Args:
        entry_id: The entry_id from get_shopping_list.
    """
    caller = _caller(ctx)  # refuses a key that no longer works
    with get_db(caller.household_id) as db:
        remove_from_active_list(db, entry_id)
        return f"✓ Item (entry {entry_id}) removed from the shopping list."


# ============================================================
# Health tools (only with a person's own key, only on their information)
# ============================================================

def _person(ctx: Context | None) -> Caller | None:
    caller = _caller(ctx)
    return caller if caller.is_person else None


def _changes(**fields) -> dict:
    """The fields the agent gave (None = leave it as it is)."""
    return {name: value for name, value in fields.items() if value is not None}


@mcp.tool()
def get_my_health(ctx: Context | None = None) -> dict:
    """
    Read this person's health information in the app: their treatments
    (current, upcoming and finished) and their ailments, newest first.
    Read it before adding something, to update an entry instead of adding
    it twice.

    Treatment fields: id, kind (medical or supplement), name, dose, schedule, reason, start_date, end_date
    (YYYY-MM-DD or null), state (current, upcoming, finished), notes, private,
    written_by (app or agent).
    dose_times: the times of day of each dose ("08:00"), reminders: whether
    the person gets a notification at each one.
    stock: how many units (tablets, ml...) are left, null if not counted;
    units_per_dose: how many each dose uses; days_left: how long the stock
    lasts (null without stock or dose times); running_out: true when it's
    time to get more.
    ailments: the ailments it was prescribed or taken for (id, name).
    Ailment fields: id, name, started_on, ended_on (null: still going),
    current, severity (1 mild, 2 moderate, 3 strong, or null), notes,
    private, written_by, treatments: what was prescribed or taken for it (id,
    name; the rest is in the treatments list).
    today_doses: today's doses, by time: treatment_id, kind, name, dose, time
    (null for an extra dose), taken, skipped (they chose not to take it),
    dose_id, taken_at (HH:MM).
    hidden_from_household: true when the person hides all of it from the others.
    """
    person = _person(ctx)
    if person is None:
        return {"error": NEEDS_PERSONAL_KEY}
    today = local_today()
    with get_db(person.household_id) as db:
        treatments, ailments = hs.own_health(db, person.user_id)
        hidden = bool(db.get(User, person.user_id).health_private)
        return {
            "person": person.name,
            "today": today.isoformat(),
            "hidden_from_household": hidden,
            "treatments": [hs.treatment_dict(t, today) for t in treatments],
            "ailments": [hs.ailment_dict(a, today) for a in ailments],
            "today_doses": [hs.dose_dict(d) for d in hs.doses_for_day(db, person.user_id, today)],
        }


def _run(ctx: Context | None, change) -> str:
    """Do `change(db, person)` for the caller, turning a ValueError into its message."""
    person = _person(ctx)
    if person is None:
        return NEEDS_PERSONAL_KEY
    try:
        with get_db(person.household_id) as db:
            return change(db, person)
    except ValueError as e:
        return f"Not saved: {e}"


@mcp.tool()
def add_treatment(
    name: str,
    dose: str = "",
    schedule: str = "",
    reason: str = "",
    start_date: str = "",
    end_date: str = "",
    notes: str = "",
    private: bool = False,
    dose_times: str = "",
    reminders: bool = True,
    kind: str = "medical",
    stock: float | None = None,
    units_per_dose: float = 1,
    ailment_ids: list[int] | None = None,
    ctx: Context | None = None,
) -> str:
    """
    Add a treatment this person takes or will take (a medicine, therapy...),
    or a supplement (kind "supplement").

    Args:
        name:       What it is, with its strength, e.g. "Amoxicilina 500 mg".
        dose:       How much each time, e.g. "1 cápsula".
        schedule:   How often and when, e.g. "Cada 8 horas, con comida".
        reason:     What it's for, e.g. "Infección de garganta".
        start_date: YYYY-MM-DD; empty if it's already going.
        end_date:   YYYY-MM-DD when it ends; empty if there's no planned end.
        notes:      Anything else worth knowing (who prescribed it, side effects...).
        private:    True: only this person sees it in the app, not the household.
        dose_times: The times of day of each dose, local time, e.g. "08:00, 16:00, 24:00"
                    for every 8 hours. Empty when there are no fixed times (as needed).
                    Ask the person when they take it rather than guessing.
        reminders:  Notify the person at each dose time if it isn't marked taken yet.
        kind:       "medical" for what was prescribed for an ailment; "supplement" for
                    vitamins, minerals, protein and other supplements taken daily, on a
                    nutritionist's advice or the person's own choice.
        stock:      How many units (tablets, ml...) they have now, to be warned before
                    they run out. Leave it out if they don't say.
        units_per_dose: How many of those units each dose uses, e.g. 2 tablets.
        ailment_ids: The ailments it's for, by their ids from get_my_health. If the
                    person hasn't noted the ailment, note it first with log_ailment.
    Write in the person's language (the app is in Spanish).
    """
    def change(db, person):
        t = hs.add_treatment(db, person.user_id, source=SOURCE_AGENT, name=name, dose=dose,
                             schedule=schedule, reason=reason, start_date=start_date,
                             end_date=end_date, notes=notes, private=private,
                             dose_times=dose_times, reminders=reminders, kind=kind,
                             stock=stock, units_per_dose=units_per_dose, ailment_ids=ailment_ids)
        return f"✓ Treatment '{t.name}' added (id {t.id})."
    return _run(ctx, change)


@mcp.tool()
def update_treatment(
    treatment_id: int,
    name: str | None = None,
    dose: str | None = None,
    schedule: str | None = None,
    reason: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    notes: str | None = None,
    private: bool | None = None,
    dose_times: str | None = None,
    reminders: bool | None = None,
    kind: str | None = None,
    stock: float | None = None,
    units_per_dose: float | None = None,
    ailment_ids: list[int] | None = None,
    ctx: Context | None = None,
) -> str:
    """
    Change one of this person's treatments or supplements (e.g. a new dose). Only the
    fields you give change; give a date as "" to clear it, dose_times as ""
    to remove the fixed times, stock as -1 to stop counting what's left.
    When they buy more, stock is the new total: what was left plus what they bought.
    ailment_ids replaces the ailments it had: give them all, or [] for none.

    Args:
        treatment_id: The id from get_my_health.
        (the other fields as in add_treatment)
    """
    def change(db, person):
        t = hs.update_treatment(db, person.user_id, treatment_id, source=SOURCE_AGENT, **_changes(
            stock="" if stock == -1 else stock, units_per_dose=units_per_dose,
            name=name, dose=dose, schedule=schedule, reason=reason, start_date=start_date,
            end_date=end_date, notes=notes, private=private, dose_times=dose_times,
            reminders=reminders, kind=kind, ailment_ids=ailment_ids))
        return f"✓ Treatment '{t.name}' updated."
    return _run(ctx, change)


@mcp.tool()
def end_treatment(treatment_id: int, end_date: str = "", ctx: Context | None = None) -> str:
    """
    The person stopped or finished a treatment: mark it as ended. Its
    history is kept.

    Args:
        treatment_id: The id from get_my_health.
        end_date:     YYYY-MM-DD; empty for today.
    """
    def change(db, person):
        t = hs.end_treatment(db, person.user_id, treatment_id, end_date, source=SOURCE_AGENT)
        return f"✓ Treatment '{t.name}' ended on {t.end_date.isoformat()}."
    return _run(ctx, change)


@mcp.tool()
def delete_treatment(treatment_id: int, ctx: Context | None = None) -> str:
    """
    Delete a treatment entered by mistake. To record that the person stopped
    taking it, use end_treatment instead: that keeps the history.

    Args:
        treatment_id: The id from get_my_health.
    """
    def change(db, person):
        hs.delete_treatment(db, person.user_id, treatment_id)
        return f"✓ Treatment {treatment_id} deleted."
    return _run(ctx, change)


@mcp.tool()
def log_dose(treatment_id: int, time: str = "", day: str = "", ctx: Context | None = None) -> str:
    """
    The person took a dose: mark it as taken (now). That also stops its reminder.

    Args:
        treatment_id: The id from get_my_health.
        time:         Which dose time it was for, e.g. "08:00" (see today_doses in
                      get_my_health). Empty for an extra dose, outside the dose times.
        day:          YYYY-MM-DD, for a dose they forgot to mark earlier; empty for today.
    """
    def change(db, person):
        log = hs.take_dose(db, person.user_id, treatment_id, time or None, day=day, source=SOURCE_AGENT)
        which = f"the {log.slot} dose" if log.slot else "an extra dose"
        return f"✓ Marked {which} as taken on {log.day.isoformat()} (dose_id {log.id})."
    return _run(ctx, change)


@mcp.tool()
def skip_dose(treatment_id: int, time: str, day: str = "", ctx: Context | None = None) -> str:
    """
    The person chose not to take a dose (they felt sick, the doctor said so...):
    mark it as skipped. It won't be reminded, and the history tells it apart
    from a missed one. If they take it after all, log_dose replaces the mark.

    Args:
        treatment_id: The id from get_my_health.
        time:         Which dose time, e.g. "08:00" (see today_doses in get_my_health).
        day:          YYYY-MM-DD, for an earlier dose; empty for today.
    """
    def change(db, person):
        log = hs.skip_dose(db, person.user_id, treatment_id, time, day=day, source=SOURCE_AGENT)
        return f"✓ Marked the {log.slot} dose as skipped on {log.day.isoformat()} (dose_id {log.id})."
    return _run(ctx, change)


@mcp.tool()
def undo_dose(dose_id: int, ctx: Context | None = None) -> str:
    """
    Undo a dose marked as taken or skipped by mistake.

    Args:
        dose_id: The dose_id from get_my_health's today_doses, or from log_dose or skip_dose.
    """
    def change(db, person):
        hs.untake_dose(db, person.user_id, dose_id)
        return f"✓ Dose {dose_id} unmarked."
    return _run(ctx, change)


@mcp.tool()
def get_dose_history(treatment_id: int, days: int = 7, ctx: Context | None = None) -> dict:
    """
    How the person has been taking one treatment over the last `days` days
    (1-90, today included): for each day it was current, the dose times taken,
    skipped on purpose and missed, and the extra doses; plus the totals (taken
    and skipped, of due). Times that haven't come yet, or from before the
    dose times were last changed, don't count as missed.

    Args:
        treatment_id: The id from get_my_health.
        days:         How many days back, today included.
    """
    person = _person(ctx)
    if person is None:
        return {"error": NEEDS_PERSONAL_KEY}
    try:
        with get_db(person.household_id) as db:
            return hs.dose_history(db, person.user_id, treatment_id, days)
    except ValueError as e:
        return {"error": str(e)}


@mcp.tool()
def log_ailment(
    name: str,
    started_on: str = "",
    ended_on: str = "",
    severity: int = 0,
    notes: str = "",
    private: bool = False,
    treatment_ids: list[int] | None = None,
    ctx: Context | None = None,
) -> str:
    """
    Note something this person feels or had: a symptom, an illness, an injury.

    Args:
        name:       What it is, e.g. "Dolor de cabeza", "Gripe".
        started_on: YYYY-MM-DD when it started; empty for today.
        ended_on:   YYYY-MM-DD when it ended; empty if it's still going.
        severity:   1 mild, 2 moderate, 3 strong; 0 if not said.
        notes:      Details (what helped, what triggered it...).
        private:    True: only this person sees it in the app, not the household.
        treatment_ids: What was prescribed or taken for it, by their ids from get_my_health
                    (add_treatment first what isn't there, also for a past ailment).
    Write in the person's language (the app is in Spanish).
    """
    def change(db, person):
        a = hs.add_ailment(db, person.user_id, source=SOURCE_AGENT, name=name, started_on=started_on,
                           ended_on=ended_on, severity=severity, notes=notes, private=private,
                           treatment_ids=treatment_ids)
        return f"✓ Ailment '{a.name}' noted (id {a.id})."
    return _run(ctx, change)


@mcp.tool()
def update_ailment(
    ailment_id: int,
    name: str | None = None,
    started_on: str | None = None,
    ended_on: str | None = None,
    severity: int | None = None,
    notes: str | None = None,
    private: bool | None = None,
    treatment_ids: list[int] | None = None,
    ctx: Context | None = None,
) -> str:
    """
    Change one of this person's ailments. Only the fields you give change;
    give ended_on as "" to say it's still going, severity as 0 to clear it.
    treatment_ids replaces the treatments it had: give them all, or [] for none.

    Args:
        ailment_id: The id from get_my_health.
        (the other fields as in log_ailment)
    """
    def change(db, person):
        a = hs.update_ailment(db, person.user_id, ailment_id, source=SOURCE_AGENT, **_changes(
            name=name, started_on=started_on, ended_on=ended_on, severity=severity, notes=notes,
            private=private, treatment_ids=treatment_ids))
        return f"✓ Ailment '{a.name}' updated."
    return _run(ctx, change)


@mcp.tool()
def end_ailment(ailment_id: int, ended_on: str = "", ctx: Context | None = None) -> str:
    """
    The person is over it: mark the ailment as ended.

    Args:
        ailment_id: The id from get_my_health.
        ended_on:   YYYY-MM-DD; empty for today.
    """
    def change(db, person):
        a = hs.end_ailment(db, person.user_id, ailment_id, ended_on, source=SOURCE_AGENT)
        return f"✓ Ailment '{a.name}' ended on {a.ended_on.isoformat()}."
    return _run(ctx, change)


@mcp.tool()
def delete_ailment(ailment_id: int, ctx: Context | None = None) -> str:
    """
    Delete an ailment entered by mistake.

    Args:
        ailment_id: The id from get_my_health.
    """
    def change(db, person):
        hs.delete_ailment(db, person.user_id, ailment_id)
        return f"✓ Ailment {ailment_id} deleted."
    return _run(ctx, change)


@mcp.tool()
def log_vital_sign(
    kind: str,
    value: float,
    diastolic: float | None = None,
    unit: str = "",
    measured_at: str = "",
    moment: str = "",
    notes: str = "",
    private: bool = False,
    ctx: Context | None = None,
) -> str:
    """
    Note a vital sign this person measured. To correct one, delete it with
    delete_vital_sign and note it again.

    Args:
        kind:        "pressure", "glucose", "weight" or "temperature".
        value:       The number. For the blood pressure, the systolic (the high one).
        diastolic:   Only for the blood pressure, and required there: the low number.
        unit:        For the weight, "kg" (the default) or "lb", as the person said it. The
                     others have one unit: mmHg, mg/dL and °C. Convert if they use another.
        measured_at: "YYYY-MM-DD HH:MM", local time; empty for now.
        moment:      Only for glucose, if they say: "fasting" or "after_meal".
        notes:       Anything worth knowing, in the person's language (the app is in Spanish).
        private:     True: only this person sees it, not even their caregivers.
    """
    def change(db, person):
        r = vs.add_reading(db, person.user_id, kind, value, diastolic, unit=unit, at=measured_at,
                           moment=moment, notes=notes, private=private, source=SOURCE_AGENT)
        return f"✓ {r.kind.capitalize()} noted (id {r.id})."
    return _run(ctx, change)


@mcp.tool()
def get_vital_signs(kind: str, days: int = 30, ctx: Context | None = None) -> dict:
    """
    This person's readings of one vital sign over the last `days` days
    (today included), oldest first: id, measured_at (local time), value and
    unit (systolic and diastolic for the blood pressure), moment (fasting or
    after_meal, for glucose), notes, private, and written_by (app, agent or
    caregiver).

    Args:
        kind: "pressure", "glucose", "weight" or "temperature".
        days: How many days back (1-3650).
    """
    person = _person(ctx)
    if person is None:
        return {"error": NEEDS_PERSONAL_KEY}
    try:
        with get_db(person.household_id) as db:
            items = vs.readings(db, person.user_id, kind, max(1, min(days, 3650)))
            return {"kind": kind, "readings": [vs.reading_dict(r) for r in items]}
    except ValueError as e:
        return {"error": str(e)}


@mcp.tool()
def delete_vital_sign(reading_id: int, ctx: Context | None = None) -> str:
    """
    Delete a vital sign noted by mistake.

    Args:
        reading_id: The id from get_vital_signs or log_vital_sign.
    """
    def change(db, person):
        vs.delete_reading(db, person.user_id, reading_id)
        return f"✓ Reading {reading_id} deleted."
    return _run(ctx, change)


@mcp.tool()
def set_health_hidden(hidden: bool, ctx: Context | None = None) -> str:
    """
    Hide all of this person's health information from the rest of the
    household (hidden=true), or share it again (false). Entries marked
    private stay private either way. Only do this when the person asks.
    """
    def change(db, person):
        hs.set_health_private(db, person.user_id, hidden)
        return ("✓ Health information hidden: only you see it." if hidden
                else "✓ Health information shared with the household again (except private entries).")
    return _run(ctx, change)


# ============================================================
# Who may connect (SSE mode)
# ============================================================

def authorized(auth_header: str, api_key: str) -> bool:
    """
    Whether a request's Authorization header lets it in: the household's
    shared key, or an active person's own key (each tool then sees whose it
    is, see _caller). Without MCP_API_KEY, requests without a key are let in
    too (the server then only answers localhost, see below).
    """
    if not auth_header:
        return not api_key
    # compare_digest takes the same time whether or not the
    # token matches, so response timing can't leak it.
    if api_key and secrets.compare_digest(auth_header.encode(), f"Bearer {api_key}".encode()):
        return True
    key = auth_header[7:].strip() if auth_header[:7].lower() == "bearer " else ""
    with get_db(ALL_HOUSEHOLDS) as db:
        return user_for_key(db, key, touch=False) is not None


# ============================================================
# Entry point
# ============================================================

if __name__ == "__main__":
    transport = os.getenv("MCP_TRANSPORT", "stdio")

    if transport == "sse":
        import uvicorn
        from dotenv import load_dotenv
        from mcp.server.transport_security import TransportSecuritySettings
        from starlette.datastructures import Headers
        from starlette.responses import PlainTextResponse

        # Load MCP_HOST, MCP_PORT and MCP_API_KEY from the project's .env file,
        # if there is one. Variables already set in the environment win, so
        # Docker's settings are never overridden. (stdio mode skips this: the
        # MCP client that launches the server decides everything there.)
        load_dotenv(Path(__file__).resolve().parent.parent / ".env")

        host    = os.getenv("MCP_HOST") or "0.0.0.0"
        port    = int(os.getenv("MCP_PORT") or 8081)
        api_key = os.getenv("MCP_API_KEY", "")

        if not api_key:
            print("WARNING: MCP_API_KEY is not set — server is unauthenticated and "
                  "only accepts requests addressed to localhost", flush=True)

        class BearerAuthMiddleware:
            """
            Reject requests that don't carry the correct bearer token.

            Plain ASGI middleware on purpose: Starlette's BaseHTTPMiddleware
            mishandles streaming (SSE) responses and logs a traceback every
            time a client disconnects.
            """
            def __init__(self, app):
                self.app = app

            async def __call__(self, scope, receive, send):
                if scope["type"] == "http" and not authorized(Headers(scope=scope).get("Authorization", ""), api_key):
                    await PlainTextResponse("Unauthorized", status_code=401)(scope, receive, send)
                    return
                await self.app(scope, receive, send)


        # Get the raw Starlette app from MCPServer and wrap it with auth.
        # The SDK's DNS-rebinding protection only accepts requests addressed
        # to localhost, so clients connecting through a domain or IP (directly
        # or via a reverse proxy like Caddy) get "421 Invalid Host header".
        # Turn it off only when the bearer token protects the server; without
        # a token, stay localhost-only. This is independent of MCP_HOST, which
        # only picks the network interface to listen on.
        if api_key:
            sse_app = mcp.sse_app(
                transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False)
            )
        else:
            sse_app = mcp.sse_app()  # default: DNS-rebinding protection, localhost only
        app = BearerAuthMiddleware(sse_app)
        print(f"Starting MCP server (SSE) on {host}:{port}", flush=True)
        uvicorn.run(app, host=host, port=port)

    else:
        # stdio mode — used for local development and direct subprocess launch.
        mcp.run()
