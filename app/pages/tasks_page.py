"""Tasks dashboard."""
from datetime import timedelta
from nicegui import ui, run

from app.database import get_db
from app.household_scope import in_this_household
from app.live import LiveView
from app.services.push_service import notify_new_photo
from app.services.day_off_service import days_off_between, is_day_off
from app.models import ROLE_ADMIN, ROLE_FAMILY, ROLE_MANAGER, ROLE_HOUSEKEEPER, Task
from app.pages.shifts_page import clock_card, status_card
from app.services.shift_service import shifts_fingerprint
from app.ui_helpers import (
    mobile_layout, camera_button, photo_view, photo_url, stars, local_time, show_error,
    format_day, section_title, pill, check_circle_button, undo_snackbar, tour_target, confirm_dialog,
    require_role,
)
from app.services.photo_service import delete_photo
from app.services.check_service import (
    KIND_PHOTO,
    local_today,
    ensure_daily_checks,
    get_checks,
    submit_photo,
    task_needs_photo,
    undo_proof,
    checks_fingerprint,
)
from app.services.task_service import (
    SPECIFIC_DATE_TYPES,
    FLEXIBLE_TYPES,
    _active_tasks,
    get_tasks_for_today,
    task_scope,
    get_flexible_urgency,
    complete_task,
    undo_task_completion,
    get_completions_on,
    is_task_due_today,
    tasks_fingerprint,
    frequency_label,
)
from sqlalchemy.orm import joinedload


def render(user: dict):
    today = local_today()
    with mobile_layout("Tareas", active_tab="tasks", subtitle=format_day(today).capitalize(), user=user):
        # Kept across refreshes: today or the week, and whether the
        # "Completadas" list is open.
        view = {"mode": "today", "show_done": False}

        # Defined inside render(), not at module level: a module-level
        # refreshable would refresh the page of everyone who has it open.
        @ui.refreshable
        def content():
            tour_target(ui.toggle({"today": "Hoy", "week": "Semana"}, value=view["mode"],
                                  on_change=lambda e: (view.update(mode=e.value), refresh())).props(
                "spread no-caps unelevated rounded toggle-color=primary color=surface text-color=subtle"
            ).classes("w-full hogar-toggle"), "week-toggle")
            if view["mode"] == "week":
                _build_week(user)
            else:
                _build_page(user, view, refresh)

        def refresh():
            live.refresh()

        content()
        # Changes made on other phones (or by the MCP server) show up on their own
        live = LiveView(_fingerprint, content.refresh)

        # --- Add button ---
        if user["role"] in (ROLE_ADMIN, ROLE_MANAGER):
            with ui.page_sticky(position="bottom-right", x_offset=20, y_offset=104):
                tour_target(ui.button(
                    icon="add",
                    on_click=lambda: ui.navigate.to("/tasks/new"),
                ).props("fab color=primary aria-label='Nueva tarea'"), "add-task")


def _fingerprint() -> tuple:
    """What this page shows, in short: it changes whenever the page should (app/live.py)."""
    today = local_today()
    with get_db() as db:
        return today, tasks_fingerprint(db), checks_fingerprint(db, today), is_day_off(db, today), shifts_fingerprint(db)


def _build_page(user: dict, view: dict, refresh):
    """The page's content. `refresh()` rebuilds it in place after a change."""
    today = local_today()

    # The housekeeper's first visit of the day draws the day's checks.
    is_housekeeper = user["role"] == ROLE_HOUSEKEEPER
    is_family = user["role"] == ROLE_FAMILY
    if is_housekeeper:
        ensure_daily_checks(today)

    # Housekeepers see their own tasks and everyone's (unassigned) ones, family
    # members only theirs; admins and managers see all of them, with who each
    # one is for (task_scope).
    for_user, only_assigned = task_scope(user)

    with get_db() as db:
        # The photo checks are the housekeeper's work: family members don't see them.
        checks = [] if is_family else get_checks(db, today, KIND_PHOTO)
        pending, completed = get_tasks_for_today(db, for_user, today, load_assignee=True, load_user=True,
                                                 only_assigned=only_assigned)
        flexible_pending = [t for t in pending if t.frequency_type in FLEXIBLE_TYPES]
        urgency = get_flexible_urgency(db, flexible_pending, today)
        day_off = is_day_off(db, today)

        completed_by_task = {t.id: log for t, log in completed}
        pending_ids = {t.id for t in pending}
        # Only query completions separately if a photo check's task wasn't in today's
        # lists at all (e.g. a task completed before being unassigned/deactivated).
        missing_check_ids = [
            c.task_id for c in checks
            if c.task_id not in completed_by_task and c.task_id not in pending_ids
        ]
        extra_done = get_completions_on(db, missing_check_ids, today) if missing_check_ids else {}

        photo_checks = []
        for check in checks:
            done = completed_by_task.get(check.task_id) or extra_done.get(check.task_id)
            photo_checks.append({
                "id": check.id,
                "task_id": check.task_id,
                "name": check.task.name,
                "description": check.task.description,
                "photo_url": photo_url(check.id, check.photo_path) if check.photo_path else None,
                "photo_by": check.photo_by.name if check.photo_by else "",
                "photo_time": local_time(check.photo_at) if check.photo_at else "",
                "done_by": done.user.name if done else None,
                "done_time": local_time(done.completed_at) if done else "",
                "rating": check.rating,
                "comment": check.comment or "",
                "reviewer": check.reviewed_by.name if check.reviewed_by else "",
            })
        # Photo tasks get their own section, so leave them out of the lists below.
        photo_task_ids = {c["task_id"] for c in photo_checks}

        pending_data = [
            (
                t.id, t.name, t.description, t.frequency_type, t.frequency_config or {},
                urgency.get(t.id, (None, False))[0],   # days_remaining
                urgency.get(t.id, (None, False))[1],   # is_overdue
                _assignee_label(t, user),
            )
            for t in pending
            if t.id not in photo_task_ids
        ]
        completed_data = [
            (task.id, task.name, task.frequency_type, task.frequency_config or {},
             log.id, log.user.name, log.user.avatar_color, log.completed_at)
            for task, log in completed
            if task.id not in photo_task_ids
        ]

    # Split pending into specific-date vs flexible
    scheduled = [row for row in pending_data if row[3] in SPECIFIC_DATE_TYPES]
    flexible  = [row for row in pending_data if row[3] not in SPECIFIC_DATE_TYPES]

    if day_off and not is_family:
        with ui.card().classes("w-full p-4 bg-indigo-50 border-indigo-200"):
            with ui.row().classes("items-center gap-3 no-wrap"):
                ui.icon("beach_access", size="28px").classes("text-primary")
                with ui.column().classes("gap-0"):
                    if is_housekeeper:
                        ui.label("Hoy es tu día libre").classes("font-semibold")
                        ui.label("No hay revisiones hoy. ¡Descansa!").classes("text-sm text-muted")
                    else:
                        ui.label("Día libre de la ama de llaves").classes("font-semibold")
                        ui.label("Hoy no se sortean revisiones.").classes("text-sm text-muted")

    # --- Entry and exit: the housekeeper's button; for admins and managers, who is working ---
    if is_housekeeper:
        clock_card(user, refresh, link=True)
    elif not is_family:
        status_card()

    # --- Today's progress ---
    photos_taken = sum(1 for c in photo_checks if c["photo_url"])
    done_count = len(completed_data) + photos_taken
    left_count = len(scheduled) + len(photo_checks) - photos_taken
    _render_progress(user["name"], done_count, done_count + left_count, len(flexible))

    # --- CON FOTO ---
    if photo_checks:
        section_title("Con foto de comprobación")
        ui.label("Toma una foto del trabajo terminado para completarlas.").classes(
            "text-xs text-muted -mt-2 px-1"
        )
        for check in photo_checks:
            _render_photo_check_card(check, refresh)

    # --- PENDIENTES (Hoy) ---
    section_title("Pendientes (Hoy)", len(scheduled))
    if not scheduled:
        with ui.card().classes("w-full p-4"):
            with ui.row().classes("items-center gap-3 no-wrap"):
                ui.icon("celebration", size="28px").classes("text-positive")
                ui.label("¡Todo listo por hoy!").classes("text-muted")
    else:
        with ui.card().classes("w-full p-0 gap-0 overflow-hidden"):
            for row in scheduled:
                _render_pending_row(refresh, *row)

    # --- PENDIENTES (Libre) ---
    if flexible:
        tour_target(section_title("Pendientes (Libre)", len(flexible)), "flexible-tasks")
        ui.label("Sin día fijo: hazlas cualquier día antes de que venzan.").classes(
            "text-xs text-muted -mt-2 px-1"
        )
        with ui.card().classes("w-full p-0 gap-0 overflow-hidden"):
            for row in flexible:
                _render_pending_row(refresh, *row)

    # --- COMPLETADAS (folded away, so the page shows what's left to do) ---
    if completed_data:
        with ui.card().classes("w-full p-0 gap-0 overflow-hidden mt-2"):
            with tour_target(ui.expansion(f"Completadas hoy ({len(completed_data)})", icon="task_alt").classes(
                "w-full hogar-flush"
            ).props("header-class='text-positive font-semibold'").bind_value(view, "show_done"), "done-tasks"):
                for _, task_name, _, _, log_id, user_name, color, completed_at in completed_data:
                    _render_completed_row(refresh, task_name, log_id, user_name, color, completed_at)

    # --- Admins and managers: all the tasks, to edit or delete ---
    if user["role"] in (ROLE_ADMIN, ROLE_MANAGER):
        tour_target(ui.button("Administrar tareas", icon="tune",
                              on_click=lambda: ui.navigate.to("/tasks/all")).props(
            "flat color=primary"
        ).classes("self-center mt-1"), "manage-tasks")


def _assignee_label(task, user: dict) -> str | None:
    """'Para ti', someone's name, or None for an unassigned task."""
    if task.assigned_to is None:
        return None
    return "Para ti" if task.assigned_to_user_id == user["id"] else task.assigned_to.name


def _build_week(user: dict):
    """The next 7 days: each day's fixed-day tasks, days off, and the flexible tasks' deadlines."""
    today = local_today()
    days = [today + timedelta(days=i) for i in range(7)]
    for_user, only_assigned = task_scope(user)

    with get_db() as db:
        days_off = days_off_between(db, days[0], days[-1])
        candidates = (_active_tasks(db, for_user, only_assigned=only_assigned)
                      .options(joinedload(Task.assigned_to)).all())
        pending, completed = get_tasks_for_today(db, for_user, today, candidates=candidates, load_user=False)
        done_today = {task.id for task, _ in completed}

        fixed = sorted(
            (t for t in candidates if t.frequency_type in SPECIFIC_DATE_TYPES),
            key=lambda t: t.name.lower(),
        )
        # Daily tasks are the same every day: listed once, so each day shows what's special
        everyday = [(t.name, _assignee_label(t, user)) for t in fixed if t.frequency_type == "daily"]
        non_daily = [t for t in fixed if t.frequency_type != "daily"]
        plan = [
            (day, [(t.id, t.name, frequency_label(t.frequency_type, t.frequency_config, detailed=True),
                    _assignee_label(t, user)) for t in non_daily if is_task_due_today(t, day)])
            for day in days
        ]
        flexible = [t for t in pending if t.frequency_type in FLEXIBLE_TYPES]
        urgency = get_flexible_urgency(db, flexible, today)
        deadlines = [
            (t.name, urgency.get(t.id, (None, False)), _assignee_label(t, user))
            for t in flexible
        ]

    ui.label("Lo que viene en los próximos 7 días. Para marcar tareas, vuelve a «Hoy».").classes(
        "text-xs text-muted px-1"
    )
    if everyday:
        with ui.card().classes("w-full p-0 gap-0 overflow-hidden"):
            with ui.row().classes("w-full items-center gap-2 px-4 pt-3 pb-1 no-wrap"):
                ui.icon("repeat", size="18px").classes("text-primary")
                ui.label("Todos los días").classes("text-sm font-semibold flex-1")
                ui.label(str(len(everyday))).classes("text-xs text-muted")
            with ui.row().classes("gap-1 flex-wrap px-4 pb-3 pt-1"):
                for name, assignee in everyday:
                    pill(f"{name} · {assignee}" if assignee else name)
    for day, tasks in plan:
        _week_day_card(day, today, tasks, day in days_off, done_today)

    if deadlines:
        section_title("Sin día fijo", len(deadlines))
        with ui.card().classes("w-full p-0 gap-0 overflow-hidden"):
            for name, (days_remaining, is_overdue), assignee in deadlines:
                with ui.element("div").classes("hogar-row"):
                    ui.icon("event_available", size="22px").classes("text-muted mx-1")
                    with ui.column().classes("gap-1 flex-1 min-w-0"):
                        ui.label(name).classes("font-medium leading-snug")
                        with ui.row().classes("gap-1 flex-wrap"):
                            if is_overdue:
                                pill("Atrasado", "danger", icon="schedule")
                            elif days_remaining is not None:
                                due = today + timedelta(days=days_remaining)
                                tone = "warning" if days_remaining <= 3 else "neutral"
                                pill("Vence hoy" if due == today else f"Vence el {format_day(due)}", tone)
                            if assignee:
                                pill(assignee, "info", icon="person")


def _week_day_card(day, today, tasks: list, day_off: bool, done_today: set[int]):
    if day == today:
        title = f"Hoy · {format_day(day)}"
    elif day == today + timedelta(days=1):
        title = f"Mañana · {format_day(day)}"
    else:
        title = format_day(day).capitalize()
    with ui.card().classes("w-full p-0 gap-0 overflow-hidden"):
        with ui.row().classes("w-full items-center gap-2 px-4 pt-3 pb-1 no-wrap"):
            ui.label(title).classes("text-sm font-semibold flex-1")
            if day_off:
                pill("Día libre", "info", icon="beach_access")
            elif tasks:
                ui.label(str(len(tasks))).classes("text-xs text-muted")
        if not tasks and not day_off:
            ui.label("Solo las tareas diarias").classes("text-sm text-muted px-4 pb-3")
        for task_id, name, frequency, assignee in tasks:
            done = day == today and task_id in done_today
            with ui.element("div").classes("hogar-row").style("min-height: 44px"):
                ui.icon("check_circle" if done else "radio_button_unchecked", size="20px").classes(
                    ("text-positive" if done else "text-gray-300") + " mx-1"
                )
                ui.label(name).classes("flex-1 min-w-0" + (" line-through text-muted" if done else ""))
                if assignee:
                    pill(assignee, "info")
                pill(frequency)


def _render_progress(name: str, done: int, total: int, flexible_left: int):
    """Greeting and how much of today's work is done."""
    with tour_target(ui.card().classes("w-full p-4"), "progress"):
        with ui.row().classes("w-full items-center gap-4 no-wrap"):
            with ui.column().classes("gap-0 flex-1 min-w-0"):
                ui.label(f"Hola, {name}").classes("text-lg font-bold")
                # Impersonal wording: admins and managers see this page too.
                left = total - done
                if total == 0:
                    message = "No hay tareas con fecha de hoy"
                elif left == 0:
                    message = "¡Todo listo por hoy! 🎉"
                elif left == 1:
                    message = "Falta 1 tarea para hoy"
                else:
                    message = f"Faltan {left} tareas para hoy"
                ui.label(message).classes("text-sm text-muted")
                if flexible_left:
                    ui.label(
                        f"y {flexible_left} sin día fijo" if left else
                        f"Quedan {flexible_left} sin día fijo"
                    ).classes("text-xs text-muted")
            if total:
                color = "positive" if done == total else "primary"
                with ui.circular_progress(
                    value=done, min=0, max=total, show_value=False, size="64px", color=color,
                ).props("show-value track-color=grey-3 thickness=0.18 rounded"):
                    ui.label(f"{done}/{total}").classes("text-sm font-bold text-gray-800")


def _render_photo_check_card(check: dict, refresh):
    """One of today's photo tasks: completed by taking a photo."""
    if check["photo_url"] is None:
        with tour_target(ui.card().classes("w-full p-4 gap-3"), "photo-task"):
            with ui.row().classes("w-full items-start gap-3 no-wrap"):
                with ui.element("div").classes("rounded-full bg-amber-100 text-amber-700 p-2 flex"):
                    ui.icon("photo_camera", size="22px")
                with ui.column().classes("gap-0 flex-1 min-w-0"):
                    ui.label(check["name"]).classes("font-medium")
                    if check["description"]:
                        ui.label(check["description"]).classes("text-xs text-muted")
                    if check["done_by"]:
                        ui.label(
                            f"Marcada como hecha por {check['done_by']} a las "
                            f"{check['done_time']}: falta la foto"
                        ).classes("text-xs text-amber-800 mt-1")
                pill("Requiere foto", "warning")

            async def on_photo(image_bytes, check_id=check["id"], task_name=check["name"]):
                current = require_role()
                if current is None:
                    return
                await run.io_bound(in_this_household(submit_photo), check_id, current["id"], image_bytes)
                ui.notify("¡Foto guardada y tarea completada!", type="positive", position="top")
                refresh()
                notify_new_photo(task_name, current["name"])  # the manager's phone

            camera_button("Tomar foto y completar", on_photo).classes("w-full")
        return

    with tour_target(ui.card().classes("w-full p-4 gap-3"), "photo-task"):
        with ui.row().classes("w-full items-center gap-3 no-wrap"):
            ui.icon("check_circle", size="28px").classes("text-positive")
            with ui.column().classes("gap-0 flex-1 min-w-0"):
                ui.label(check["name"]).classes("font-medium text-muted line-through")
                ui.label(f"Foto de {check['photo_by']} a las {check['photo_time']}").classes(
                    "text-xs text-muted"
                )
            if check["rating"] is None:
                ui.button(
                    icon="undo",
                    on_click=lambda cid=check["id"]: _confirm_undo_proof(cid, refresh),
                ).props("flat round dense color=subtle aria-label='Quitar foto y reactivar'")
        photo_view(check["photo_url"], classes="w-full h-40 rounded-xl")
        if check["rating"] is None:
            pill("Esperando revisión", icon="hourglass_empty")
        else:
            with ui.row().classes("items-center gap-2"):
                stars(check["rating"])
                ui.label(f"por {check['reviewer']}").classes("text-xs text-muted")
            if check["comment"]:
                ui.label(check["comment"]).classes("text-sm whitespace-pre-line")


def _confirm_undo_proof(check_id: int, refresh):
    def confirm():
        if require_role() is None:
            return
        try:
            with get_db() as db:
                old_photo = undo_proof(db, check_id)
        except ValueError as e:
            show_error(str(e))
            return
        delete_photo(old_photo)
        ui.notify("Tarea reactivada", type="info", position="top")
        refresh()

    confirm_dialog(
        "¿Quitar la foto?",
        "La tarea vuelve a pendiente y tendrás que tomar otra foto.",
        "Quitar",
        confirm,
    )


def _render_pending_row(refresh, task_id, name, desc, ftype, fconfig,
                        days_remaining=None, is_overdue=False, assignee=None):
    freq_label = frequency_label(ftype, fconfig)

    # All flexible types get a countdown label.
    # For every_x_days, suppress countdown once overdue — the deadline passed and
    # "Vence hoy" would be misleading; the red "Atrasado" label tells the story.
    has_countdown = (
        ftype in FLEXIBLE_TYPES
        and days_remaining is not None
        and not (ftype == "every_x_days" and is_overdue)
    )

    # Countdown text and tone (colors in theme.css).
    countdown_label = countdown_tone = None
    if has_countdown:
        if days_remaining == 0:
            countdown_label, countdown_tone = "Vence hoy", "danger"
        elif days_remaining == 1:
            countdown_label, countdown_tone = "1 día restante", "warning"
        elif days_remaining <= 3:
            countdown_label, countdown_tone = f"{days_remaining} días restantes", "warning"
        else:
            countdown_label, countdown_tone = f"{days_remaining} días restantes", "neutral"

    with ui.element("div").classes("hogar-row" + (" bg-red-50" if is_overdue else "")):
        tour_target(check_circle_button(lambda: _complete(task_id, name, refresh)), "task-check")
        with ui.column().classes("gap-1 flex-1 min-w-0"):
            ui.label(name).classes(
                "font-medium leading-snug" + (" text-red-800" if is_overdue else "")
            )
            if desc:
                ui.label(desc).classes("text-xs text-muted -mt-1")
            if assignee or is_overdue or countdown_label:
                with ui.row().classes("gap-1 flex-wrap"):
                    pill(freq_label)
                    if assignee:
                        pill(assignee, "info", icon="person")
                    if is_overdue:
                        pill("Atrasado", "danger", icon="schedule")
                    if countdown_label:
                        pill(countdown_label, countdown_tone)
            else:
                pill(freq_label)


def _render_completed_row(refresh, task_name, log_id, user_name, color, completed_at):
    with ui.element("div").classes("hogar-row"):
        ui.icon("check_circle", size="28px").classes("text-positive mx-1.5")
        with ui.column().classes("gap-0 flex-1 min-w-0"):
            ui.label(task_name).classes("font-medium text-muted line-through")
            with ui.row().classes("items-center gap-1"):
                with ui.avatar(color=color or "blue", size="16px"):
                    ui.label(user_name[:1].upper()).classes("text-white text-[10px]")
                ui.label(f"{user_name} · {local_time(completed_at)}").classes("text-xs text-muted")
        ui.button(
            icon="undo",
            on_click=lambda: _undo(log_id, refresh, notify=True),
        ).props("flat round dense color=subtle aria-label='Reactivar tarea'")


def _complete(task_id: int, name: str, refresh):
    current = require_role()
    if current is None:
        return
    with get_db() as db:
        # The page may predate today's draw: photo tasks need their photo.
        if task_needs_photo(db, task_id, local_today()):
            ui.notify("Esta tarea requiere una foto", type="warning", position="top")
            refresh()
            return
        log_id = complete_task(db, task_id, current["id"]).id
    refresh()
    undo_snackbar(f"«{name}» completada", lambda: _undo(log_id, refresh))


def _undo(log_id: int, refresh, notify: bool = False):
    if require_role() is None:
        return
    with get_db() as db:
        undo_task_completion(db, log_id)
    if notify:
        ui.notify("Tarea reactivada", type="info", position="top")
    refresh()
