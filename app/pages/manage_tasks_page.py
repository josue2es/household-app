"""
All tasks — admins and managers see every task here, open one to edit it,
and delete tasks that are no longer needed (their history is kept).
"""
from nicegui import ui

from app import auth
from app.database import get_db
from app.live import LiveView
from app.models import ROLE_ADMIN, ROLE_MANAGER
from app.services.check_service import delete_unrated_checks_of_task
from app.services.photo_service import delete_photo
from app.services.task_service import (
    SPECIFIC_DATE_TYPES,
    frequency_label,
    get_active_tasks,
    remove_task,
    tasks_fingerprint,
)
from app.ui_helpers import empty_state, mobile_layout, pill, section_title, show_error, tour_target


def render(user: dict):
    with mobile_layout("Todas las tareas", active_tab="tasks", back="/tasks", user=user):
        @ui.refreshable
        def content():
            _build_page(refresh)

        def refresh():
            live.refresh()

        def fingerprint():
            with get_db() as db:
                return tasks_fingerprint(db)

        content()
        live = LiveView(fingerprint, content.refresh)

        with ui.page_sticky(position="bottom-right", x_offset=20, y_offset=104):
            ui.button(
                icon="add",
                on_click=lambda: ui.navigate.to("/tasks/new?back=/tasks/all"),
            ).props("fab color=primary aria-label='Nueva tarea'")


def _build_page(refresh):
    with get_db() as db:
        tasks = [
            {
                "id": t.id,
                "name": t.name,
                "description": t.description or "",
                "fixed_day": t.frequency_type in SPECIFIC_DATE_TYPES,
                "frequency": frequency_label(t.frequency_type, t.frequency_config, detailed=True),
                "assignee": t.assigned_to.name if t.assigned_to else None,
            }
            for t in get_active_tasks(db)
        ]

    if not tasks:
        empty_state("checklist", "Aún no hay tareas", "Crea la primera con el botón +")
        return

    ui.label("Toca una tarea para cambiarla.").classes("text-sm text-muted px-1")
    for title, group in [("Con día fijo", [t for t in tasks if t["fixed_day"]]),
                         ("Flexibles", [t for t in tasks if not t["fixed_day"]])]:
        if not group:
            continue
        section_title(title, len(group))
        with ui.card().classes("w-full p-0 gap-0 overflow-hidden"):
            for task in group:
                _task_row(task, refresh)


def _task_row(task: dict, refresh):
    edit_url = f"/tasks/{task['id']}/edit"
    with tour_target(ui.element("div").classes("hogar-row"), "task-row"):
        with ui.column().classes("gap-1 flex-1 min-w-0 cursor-pointer").on(
            "click", lambda: ui.navigate.to(edit_url)
        ):
            ui.label(task["name"]).classes("font-medium leading-snug")
            if task["description"]:
                ui.label(task["description"]).classes("text-xs text-muted truncate -mt-1 w-full")
            if task["assignee"]:
                with ui.row().classes("gap-1 flex-wrap"):
                    pill(task["frequency"])
                    pill(task["assignee"], "info", icon="person")
            else:
                pill(task["frequency"])
        with ui.button(icon="more_vert").props("flat round dense color=subtle aria-label='Opciones'"):
            with ui.menu():
                ui.menu_item("Editar", on_click=lambda: ui.navigate.to(edit_url)).props("dense")
                ui.menu_item("Eliminar", on_click=lambda: _confirm_delete(task, refresh)).props("dense")


def _confirm_delete(task: dict, refresh):
    with ui.dialog() as dialog, ui.card().classes("w-80 p-5 gap-3"):
        ui.label(f"¿Eliminar «{task['name']}»?").classes("text-base font-semibold")
        ui.label(
            "Deja de aparecer en las listas, y sus revisiones sin evaluar se borran. "
            "Lo que ya se hizo queda en el historial."
        ).classes("text-sm text-muted")
        with ui.row().classes("w-full gap-2 mt-1"):
            ui.button("Cancelar", on_click=dialog.close).classes("flex-1").props("outline color=subtle")

            def confirm():
                dialog.close()
                user = auth.current_user()
                if user is None or user["role"] not in (ROLE_ADMIN, ROLE_MANAGER):
                    ui.navigate.to("/login")
                    return
                try:
                    with get_db() as db:
                        remove_task(db, task["id"])
                        photos = delete_unrated_checks_of_task(db, task["id"])
                except ValueError as e:
                    show_error(str(e))
                    return
                for path in photos:
                    delete_photo(path)
                ui.notify(f"«{task['name']}» eliminada", type="info", position="top")
                refresh()

            ui.button("Eliminar", on_click=confirm).classes("flex-1").props("color=negative")
    dialog.open()
