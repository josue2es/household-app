"""
Días libres — admins and managers mark the days the housekeeper doesn't
work, on a calendar (see day_off_service for what a day off changes).
"""
from datetime import date

from nicegui import ui

from app import auth
from app.database import get_db
from app.models import ROLE_ADMIN, ROLE_MANAGER
from app.services.check_service import local_today
from app.services.day_off_service import all_days_off, set_days_off
from app.ui_helpers import format_day, mobile_layout, tour_target


def render(user: dict):
    with mobile_layout("Días libres", active_tab="tasks", back="/tasks", user=user):
        with get_db() as db:
            all_days = all_days_off(db)
        days = [d.isoformat() for d in all_days]

        ui.label(
            "Toca los días que la ama de llaves no trabaja. Esos días no se sortean "
            "revisiones ni se envía el recordatorio de la mañana, y no cuentan como "
            "tareas sin hacer en las estadísticas."
        ).classes("text-sm text-muted px-1")

        @ui.refreshable
        def upcoming(initial: list[date] | None = None):
            _render_upcoming(initial)

        def save(e):
            current = auth.current_user()
            if current is None or current["role"] not in (ROLE_ADMIN, ROLE_MANAGER):
                ui.navigate.to("/login")
                return
            chosen = {date.fromisoformat(d) for d in (e.value or [])}
            with get_db() as db:
                added, removed = set_days_off(db, chosen, current["id"])
            if added:
                ui.notify("Día libre agregado", type="positive", position="top")
            elif removed:
                ui.notify("Día libre quitado", type="info", position="top")
            upcoming.refresh(sorted(chosen))

        with tour_target(ui.card().classes("w-full p-2 items-center"), "days-off-calendar"):
            today = local_today()
            ui.date(days, on_change=save).props(
                f"multiple flat minimal first-day-of-week=1 color=primary today-btn "
                f"default-year-month={today:%Y/%m}"
            ).classes("w-full")

        upcoming(all_days)


def _render_upcoming(all_days: list[date] | None = None):
    today = local_today()
    if all_days is None:
        with get_db() as db:
            all_days = all_days_off(db)
    days = [d for d in all_days if d >= today]
    if not days:
        ui.label("No hay días libres próximos.").classes("text-sm text-muted px-1")
        return
    ui.label("Próximos días libres").classes("text-sm font-semibold px-1 mt-1")
    with ui.row().classes("gap-1 flex-wrap px-1"):
        for day in days:
            label = "Hoy" if day == today else format_day(day).capitalize()
            ui.chip(label, icon="beach_access").props("outline color=primary dense")
