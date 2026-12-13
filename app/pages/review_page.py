"""
Review page — the manager rates the day's checks.

Two sections per day (see check_service.py for the rules):
  - "Fotos de la ama de llaves": the photos she took as proof. The manager
    looks at each one and rates it from 1 to 5 stars, with a comment.
  - "Inspecciones": tasks the manager checks in person. They take a photo
    and rate it the same way. The housekeeper can't see these until rated.

Admins see the same page; they can't rate, but they can delete checks
nobody has rated yet. Unrated checks are also deleted automatically
PENDING_KEEP_DAYS after their day (see check_service.purge_stale_checks).
"""
from datetime import date, timedelta
from nicegui import ui, run

from app import auth
from app.database import get_db
from app.live import LiveView
from app.services.push_service import notify_new_rating
from app.services.day_off_service import is_day_off
from app.models import ROLE_ADMIN, ROLE_MANAGER, ROLE_LABELS, ROLE_HOUSEKEEPER, TaskCheck
from app.ui_helpers import (
    mobile_layout, camera_button, photo_view, photo_url, stars, star_rating,
    format_day, local_time, show_error, show_success, section_title, pill, empty_state,
    refresh_nav, tour_target,
)
from app.services.photo_service import delete_photo
from app.services.task_service import get_completions_on, tasks_fingerprint
from app.services.check_service import (
    KIND_PHOTO,
    KIND_INSPECTION,
    PENDING_KEEP_DAYS,
    local_today,
    get_checks,
    can_review,
    submit_photo,
    review_check,
    delete_check,
    purge_stale_checks,
    pending_review_days,
    average_rating,
    checks_fingerprint,
)

HOUSEKEEPER = ROLE_LABELS[ROLE_HOUSEKEEPER].lower()


def render(user: dict, day: str | None = None):
    today = local_today()
    try:
        shown_day = min(date.fromisoformat(day), today) if day else today
    except ValueError:
        shown_day = today
    can_edit = user["role"] == ROLE_MANAGER
    can_delete = user["role"] == ROLE_ADMIN

    with mobile_layout("Revisión", active_tab="review", user=user):
        # Defined inside render(), not at module level: a module-level
        # refreshable would refresh the page of everyone who has it open.
        @ui.refreshable
        def content():
            _build_page(shown_day, today, can_edit, can_delete, refresh)

        def refresh():
            live.refresh()
            refresh_nav()  # the "pending reviews" counter

        def fingerprint():
            with get_db() as db:
                return (local_today(), checks_fingerprint(db, shown_day), tasks_fingerprint(db),
                        pending_review_days(db, today))

        content()
        # Changes by others (a new photo, a deleted review) are offered with an
        # "Actualizar" button rather than redrawn, which could lose a comment
        # being typed.
        live = LiveView(fingerprint, content.refresh, ask_first=True)


def _build_page(day: date, today: date, can_edit: bool, can_delete: bool, refresh):
    """The page's content. `refresh()` rebuilds it in place after a change."""
    # Normally done by the hourly timer in main.py; here too, so this page
    # never shows a check that is past its time.
    purge_stale_checks(today)
    with get_db() as db:
        all_checks = get_checks(db, day)
        done_by_task = get_completions_on(db, [c.task_id for c in all_checks], day)
        photo_checks = [_check_data(c, done_by_task.get(c.task_id), today)
                        for c in all_checks if c.kind == KIND_PHOTO]
        inspections = [_check_data(c, done_by_task.get(c.task_id), today)
                       for c in all_checks if c.kind == KIND_INSPECTION]
        earlier_pending = pending_review_days(db, today) if day == today else []
        day_off = is_day_off(db, day)
        avg, count = average_rating(db, today - timedelta(days=29))

    _day_navigator(day, today)

    if earlier_pending:
        with tour_target(ui.card().classes("w-full p-3 gap-2 bg-amber-50 border-amber-200"), "review-pending"):
            with ui.row().classes("items-center gap-2 no-wrap"):
                ui.icon("history", size="20px").classes("text-amber-800")
                ui.label("Pendientes de días anteriores").classes("text-sm font-semibold text-amber-900")
            with ui.row().classes("gap-1 flex-wrap"):
                for d in earlier_pending:
                    ui.chip(
                        format_day(d),
                        on_click=lambda d=d: ui.navigate.to(f"/review?day={d}"),
                    ).props("clickable color=amber-2 text-color=amber-10")
            ui.label(
                f"Las que no se evalúen se borran solas a los {PENDING_KEEP_DAYS} días."
            ).classes("text-xs text-amber-900")

    if count:
        with ui.row().classes("w-full items-center gap-2 px-1"):
            ui.label("Promedio últimos 30 días:").classes("text-sm text-muted")
            ui.label(f"{avg:.1f}").classes("text-sm font-semibold")
            stars(avg, size="xs")
            ui.label(f"({count})").classes("text-xs text-muted")

    if not photo_checks and not inspections:
        if day_off:
            empty_state("beach_access", "Día libre", f"No se sortean revisiones el día libre de la {HOUSEKEEPER}.")
            return
        if day < today - timedelta(days=PENDING_KEEP_DAYS):
            hint = f"Las revisiones sin evaluar se borran a los {PENDING_KEEP_DAYS} días."
        else:
            hint = f"Las tareas a revisar se sortean cuando la {HOUSEKEEPER} abre la app."
        empty_state("event_busy", "No hay revisiones este día", hint)
        return

    section_title(f"Fotos de la {HOUSEKEEPER}")
    if not photo_checks:
        ui.label("No había tareas para foto este día.").classes("text-sm text-muted px-1")
    for check in photo_checks:
        _render_check_card(check, can_edit, can_delete, refresh)

    section_title("Inspecciones")
    if can_edit:
        ui.label(
            f"Revisa estas tareas en persona y toma una foto. La {HOUSEKEEPER} no sabe cuáles son."
        ).classes("text-xs text-muted -mt-2 px-1")
    if not inspections:
        ui.label("No había más tareas para inspeccionar este día.").classes("text-sm text-muted px-1")
    for check in inspections:
        _render_check_card(check, can_edit, can_delete, refresh)


def _check_data(check: TaskCheck, done, today: date) -> dict:
    """Everything a card shows, as plain data (the DB session closes after this)."""
    return {
        "id": check.id,
        "kind": check.kind,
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
        "can_review": can_review(check, today),
    }


def _day_navigator(day: date, today: date):
    with tour_target(ui.card().classes("w-full p-1"), "review-day"):
        with ui.row().classes("w-full items-center justify-between no-wrap"):
            ui.button(
                icon="chevron_left",
                on_click=lambda: ui.navigate.to(f"/review?day={day - timedelta(days=1)}"),
            ).props("flat round color=primary aria-label='Día anterior'")
            with ui.column().classes("items-center gap-0"):
                ui.label("Hoy" if day == today else format_day(day).capitalize()).classes(
                    "font-semibold"
                )
                if day == today:
                    ui.label(format_day(day)).classes("text-xs text-muted")
                else:
                    ui.link("Volver a hoy", "/review").classes("text-xs text-primary")
            next_button = ui.button(
                icon="chevron_right",
                on_click=lambda: ui.navigate.to(f"/review?day={day + timedelta(days=1)}"),
            ).props("flat round color=primary aria-label='Día siguiente'")
            if day >= today:
                next_button.disable()


def _render_check_card(check: dict, can_edit: bool, can_delete: bool, refresh):
    card = ui.card().classes("w-full p-4 gap-3")
    tour_target(card, "review-photo" if check["kind"] == KIND_PHOTO else "review-inspection")
    with card:
        with ui.row().classes("w-full items-start gap-2 no-wrap"):
            with ui.column().classes("gap-0 flex-1 min-w-0"):
                ui.label(check["name"]).classes("font-medium")
                if check["description"]:
                    ui.label(check["description"]).classes("text-xs text-muted")
            if check["rating"] is None:
                pill("Sin evaluar")
                if can_delete:
                    tour_target(ui.button(
                        icon="delete_outline",
                        on_click=lambda: _confirm_delete(check, refresh),
                    ).props("flat round dense color=subtle aria-label='Eliminar revisión'").classes(
                        "-mt-1 -mr-2"
                    ), "review-delete")
            else:
                pill("Evaluada", "success", icon="check")

        if check["done_by"]:
            with ui.row().classes("items-center gap-1 -mt-1"):
                ui.icon("check_circle", size="16px").classes("text-positive")
                ui.label(
                    f"Marcada como hecha por {check['done_by']} a las {check['done_time']}"
                ).classes("text-xs text-green-800")
        else:
            ui.label("No se marcó como hecha").classes("text-xs text-muted -mt-1")

        if check["photo_url"]:
            photo_view(check["photo_url"])
            ui.label(f"Foto de {check['photo_by']} a las {check['photo_time']}").classes(
                "text-xs text-muted -mt-1"
            )
        elif check["kind"] == KIND_PHOTO:
            _photo_placeholder("Aún no hay foto")
        elif not can_edit:
            _photo_placeholder("Aún no se inspecciona")

        if check["kind"] == KIND_INSPECTION and can_edit:
            async def on_photo(image_bytes, check_id=check["id"]):
                manager_id = _manager_id()
                if manager_id is None:
                    return
                await run.io_bound(submit_photo, check_id, manager_id, image_bytes)
                show_success("Foto guardada")
                refresh()

            if check["photo_url"]:
                camera_button("Cambiar foto", on_photo, props="outline color=primary").classes(
                    "w-full"
                )
            else:
                camera_button("Tomar foto de inspección", on_photo).classes("w-full")

        _render_review(check, can_edit, refresh)


def _confirm_delete(check: dict, refresh):
    """Ask before deleting an unrated check: its photo is deleted too, for good."""
    what = "inspección" if check["kind"] == KIND_INSPECTION else "revisión"
    with ui.dialog() as dialog, ui.card().classes("w-80 p-5 gap-3"):
        ui.label(f"¿Eliminar esta {what}?").classes("text-base font-semibold")
        details = f"«{check['name']}» deja de estar pendiente"
        details += " y se borra su foto." if check["photo_url"] else "."
        if check["done_by"]:
            details += " La tarea sigue marcada como hecha."
        ui.label(details + " No se puede deshacer.").classes("text-sm text-muted")
        with ui.row().classes("w-full gap-2 mt-1"):
            ui.button("Cancelar", on_click=dialog.close).classes("flex-1").props(
                "outline color=subtle"
            )

            def confirm():
                dialog.close()
                if not _is_admin():
                    return
                try:
                    with get_db() as db:
                        photo_path = delete_check(db, check["id"])
                except ValueError as e:
                    show_error(str(e))
                    refresh()
                    return
                delete_photo(photo_path)
                ui.notify(f"{what.capitalize()} eliminada", type="info", position="top")
                refresh()

            ui.button("Eliminar", on_click=confirm).classes("flex-1").props("color=negative")
    dialog.open()


def _photo_placeholder(text: str):
    with ui.element("div").classes(
        "w-full h-24 rounded-xl bg-gray-100 flex items-center justify-center gap-2 text-gray-400"
    ):
        ui.icon("no_photography", size="24px")
        ui.label(text).classes("text-sm")


def _render_review(check: dict, can_edit: bool, refresh):
    if check["rating"] is not None:
        with ui.column().classes("w-full gap-1 bg-gray-50 rounded-xl p-3"):
            with ui.row().classes("items-center gap-2"):
                stars(check["rating"])
                ui.label(f"por {check['reviewer']}").classes("text-xs text-muted")
            ui.label(check["comment"] or "Sin comentarios").classes(
                "text-sm whitespace-pre-line"
            )
        if can_edit:
            form = ui.column().classes("w-full gap-2")
            form.set_visibility(False)
            with form:
                _review_form(check, refresh)
            edit_button = ui.button("Editar evaluación", icon="edit").props("flat dense color=primary")
            edit_button.on_click(lambda: (form.set_visibility(True), edit_button.set_visibility(False)))
        return

    if not can_edit:
        ui.label("Pendiente de evaluación").classes("text-xs text-muted italic")
    elif check["can_review"]:
        _review_form(check, refresh)
    elif check["kind"] == KIND_PHOTO:
        ui.label("Podrás evaluarla cuando llegue la foto.").classes("text-xs text-muted italic")


def _review_form(check: dict, refresh):
    ui.label("¿Qué tan bien quedó?").classes("text-sm text-muted")
    rating = star_rating(value=check["rating"] or 0, size="lg")
    comment = (
        ui.textarea("Comentario: qué estuvo mal o qué mejorar (opcional)", value=check["comment"])
        .classes("w-full")
        .props("outlined autogrow")
    )

    def save():
        manager_id = _manager_id()
        if manager_id is None:
            return
        try:
            with get_db() as db:
                review_check(db, check["id"], manager_id, rating.value, comment.value)
        except ValueError as e:
            show_error(str(e))
            return
        show_success("Evaluación guardada")
        refresh()
        notify_new_rating(check["name"], int(rating.value), (comment.value or "").strip())

    ui.button("Guardar evaluación", icon="save", on_click=save).classes("w-full").props(
        "color=primary"
    )


def _is_admin() -> bool:
    """Whether the acting user is (still) an admin; sends anyone else to the login page."""
    user = auth.current_user()
    if user is None or user["role"] != ROLE_ADMIN:
        ui.navigate.to("/login")
        return False
    return True


def _manager_id() -> int | None:
    """The acting manager's id; sends anyone else to the login page."""
    user = auth.current_user()
    if user is None or user["role"] != ROLE_MANAGER:
        ui.navigate.to("/login")
        return None
    return user["id"]
