"""
Add or edit a task — a form with a dynamic frequency selector.

The fields shown change based on the chosen frequency type.
This is a great example of NiceGUI's reactive UI pattern.
"""
from nicegui import ui
from app.database import get_db
from app.models import ROLE_ADMIN, ROLE_LABELS, ROLE_MANAGER, Task, User
from app.ui_helpers import mobile_layout, require_role, show_success, show_error, tour_target
from app.services.check_service import local_today
from app.services.task_service import create_task, update_task


WEEKDAYS = [
    ("Lunes", 0), ("Martes", 1), ("Miércoles", 2),
    ("Jueves", 3), ("Viernes", 4), ("Sábado", 5), ("Domingo", 6),
]

FREQUENCY_OPTIONS = {
    "once": "Una sola vez (fecha específica)",
    "daily": "Diario",
    "weekly": "Semanal (día específico)",
    "specific_days": "Días específicos de la semana",
    "monthly": "Mensual (día específico)",
    "weekly_any": "Semanal (cualquier día)",
    "monthly_any": "Mensual (cualquier día)",
    "bimonthly_any": "Bimestral (cualquier día)",
    "every_x_days": "Cada X días",
}

UNASSIGNED = 0  # the "Cualquiera" option (a select's options can't use None)

# Where the form may go back to (from the URL's ?back=...).
BACK_PAGES = {"/tasks", "/tasks/all"}


def render(task_id: int | None = None, back: str | None = None, user: dict | None = None):
    """The form for a new task, or for editing `task_id`."""
    back = back if back in BACK_PAGES else ("/tasks/all" if task_id else "/tasks")
    task = _load_task(task_id) if task_id else None
    title = "Editar tarea" if task_id else "Nueva tarea"

    with mobile_layout(title, active_tab="tasks", back=back, user=user):
        if task_id and task is None:
            with ui.card().classes("w-full p-5 gap-2"):
                ui.label("Esta tarea ya no existe.").classes("font-medium")
                ui.link("Ver todas las tareas", "/tasks/all").classes("text-primary")
            return

        # State holders for form values
        config = (task or {}).get("config", {})
        state = {
            "name": (task or {}).get("name", ""),
            "description": (task or {}).get("description", ""),
            "frequency_type": (task or {}).get("frequency_type", "daily"),
            "assigned": (task or {}).get("assigned") or UNASSIGNED,
            # type-specific fields:
            "once_date": config.get("date") or local_today().isoformat(),
            "weekly_day": config.get("weekday", 0),
            "specific_days": list(config.get("weekdays", [])),
            "monthly_day": config.get("day", 1),
            "x_days": config.get("days", 7),
        }

        with ui.card().classes("w-full p-4 gap-3"):
            # Fields get their starting value when they're created, not from
            # bind_value afterwards: that late change would reach the phone
            # just after the page connects and can swallow the first typing.
            name_input = ui.input("Nombre de la tarea", value=state["name"]).classes("w-full").props(
                "outlined"
            )
            name_input.bind_value(state, "name")

            desc_input = ui.textarea("Descripción (opcional)", value=state["description"]).classes(
                "w-full"
            ).props("outlined autogrow")
            desc_input.bind_value(state, "description")

            ui.label("Frecuencia").classes("text-sm text-muted mt-2")
            freq_select = tour_target(
                ui.select(FREQUENCY_OPTIONS, value=state["frequency_type"])
                .classes("w-full")
                .props("outlined"),
                "task-frequency",
            )
            freq_select.bind_value(state, "frequency_type")

            # The dynamic section — clears and re-renders when frequency_type changes
            dynamic_section = ui.column().classes("w-full gap-2")

            def render_dynamic():
                dynamic_section.clear()
                ftype = state["frequency_type"]
                with dynamic_section:
                    if ftype == "once":
                        date_input = (
                            ui.input("Fecha", value=state["once_date"])
                            .classes("w-full")
                            .props("outlined type=date")
                        )
                        date_input.bind_value(state, "once_date")

                    elif ftype == "daily":
                        ui.label("Se agregará a la lista todos los días.").classes(
                            "text-sm text-muted"
                        )

                    elif ftype == "weekly":
                        weekday_select = (
                            ui.select({i: name for name, i in WEEKDAYS}, value=state["weekly_day"])
                            .classes("w-full")
                            .props("outlined label='Día de la semana'")
                        )
                        weekday_select.bind_value(state, "weekly_day")

                    elif ftype == "specific_days":
                        ui.label("Elige los días").classes("text-sm text-muted")
                        with ui.row().classes("flex-wrap gap-2"):
                            for label, idx in WEEKDAYS:
                                _day_chip(label, idx, state)

                    elif ftype == "monthly":
                        day_select = (
                            ui.select(
                                {i: str(i) for i in range(1, 32)},
                                value=state["monthly_day"],
                                label="Día del mes",
                            )
                            .classes("w-full")
                            .props("outlined")
                        )
                        day_select.bind_value(state, "monthly_day")

                    elif ftype == "weekly_any":
                        ui.label("Aparece cada día hasta completarse en la semana.").classes(
                            "text-sm text-muted"
                        )

                    elif ftype == "monthly_any":
                        ui.label("Aparece cada día hasta completarse en el mes.").classes(
                            "text-sm text-muted"
                        )

                    elif ftype == "bimonthly_any":
                        ui.label("Aparece cada día hasta completarse en el bimestre (cada 2 meses).").classes(
                            "text-sm text-muted"
                        )

                    elif ftype == "every_x_days":
                        days_input = (
                            ui.number("Cada cuántos días", value=state["x_days"], min=1, max=365)
                            .classes("w-full")
                            .props("outlined")
                        )
                        days_input.bind_value(state, "x_days")
                        ui.label(
                            "Reaparece exactamente ese número de días después de la última vez completada."
                        ).classes("text-sm text-muted")

            render_dynamic()
            freq_select.on_value_change(lambda _: render_dynamic())

            ui.label("Asignada a").classes("text-sm text-muted mt-2")
            assignee_select = tour_target(
                ui.select(_assignee_options(state["assigned"]), value=state["assigned"])
                .classes("w-full")
                .props("outlined"),
                "task-assignee",
            )
            assignee_select.bind_value(state, "assigned")
            ui.label(
                "Una tarea asignada solo aparece en la lista de esa persona "
                "(administradores y supervisores ven todas)."
            ).classes("text-xs text-muted -mt-1")

        with ui.row().classes("w-full gap-2 mt-2"):
            ui.button("Cancelar", on_click=lambda: ui.navigate.to(back)).classes(
                "flex-1"
            ).props("outline color=subtle")
            ui.button("Guardar", on_click=lambda: _save(state, task_id, back)).classes("flex-1").props(
                "color=primary"
            )


def _load_task(task_id: int) -> dict | None:
    """The task's fields as plain data, or None if it doesn't exist (or was deleted)."""
    with get_db() as db:
        task = db.get(Task, task_id)
        if task is None or not task.is_active:
            return None
        return {
            "name": task.name,
            "description": task.description or "",
            "frequency_type": task.frequency_type,
            "config": dict(task.frequency_config or {}),
            "assigned": task.assigned_to_user_id,
        }


def _assignee_options(current: int) -> dict[int, str]:
    """Everyone who can be given a task (and whoever has it now, even if deactivated)."""
    with get_db() as db:
        users = (
            db.query(User)
            .filter((User.is_active.is_(True) & User.has_login.is_(True)) | (User.id == current))
            .order_by(User.name)
            .all()
        )
        options = {UNASSIGNED: "Cualquiera (sin asignar)"}
        options.update({u.id: f"{u.name} · {ROLE_LABELS.get(u.role, u.role)}" for u in users})
        return options


def _day_chip(label: str, idx: int, state: dict):
    """Toggleable day chip for the 'specific days' picker."""
    chip = ui.chip(label, removable=False).props("clickable")

    def update_color():
        if idx in state["specific_days"]:
            chip.props(remove="outline").props("color=primary text-color=white")
        else:  # outlined: reads well in light and dark mode
            chip.props(remove="text-color").props("outline color=subtle")

    update_color()

    def toggle():
        if idx in state["specific_days"]:
            state["specific_days"].remove(idx)
        else:
            state["specific_days"].append(idx)
        update_color()

    chip.on("click", toggle)


def _save(state: dict, task_id: int | None, back: str):
    if require_role(ROLE_ADMIN, ROLE_MANAGER) is None:
        return
    name = (state["name"] or "").strip()
    if not name:
        show_error("El nombre de la tarea es obligatorio")
        return

    ftype = state["frequency_type"]
    config = {}

    if ftype == "once":
        config = {"date": state["once_date"]}
    elif ftype == "weekly":
        config = {"weekday": int(state["weekly_day"])}
    elif ftype == "specific_days":
        if not state["specific_days"]:
            show_error("Selecciona al menos un día")
            return
        config = {"weekdays": sorted(state["specific_days"])}
    elif ftype == "monthly":
        config = {"day": int(state["monthly_day"])}
    elif ftype == "every_x_days":
        x = int(state.get("x_days") or 7)
        if x < 1:
            show_error("El número de días debe ser al menos 1")
            return
        config = {"days": x}

    fields = dict(
        name=name,
        description=state["description"] or "",
        frequency_type=ftype,
        frequency_config=config,
        assigned_to_user_id=state["assigned"] or None,
    )
    try:
        with get_db() as db:
            if task_id:
                update_task(db, task_id, **fields)
            else:
                create_task(db, **fields)
    except ValueError as e:
        show_error(str(e))
        return
    show_success(f"¡Tarea «{name}» guardada!" if task_id else f"¡Tarea «{name}» creada!")
    ui.navigate.to(back)
