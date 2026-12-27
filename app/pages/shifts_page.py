"""
Entradas y salidas — the housekeeper's shifts, week by week, with the hours
worked. The housekeeper sees their own ("Mis horas") and clocks in and out;
admins and managers see everyone's and correct them. The rules are in
app/services/shift_service.py.

Tareas shows two of the cards here: clock_card (the housekeeper's button) and
status_card (for admins and managers, who is working now).
"""
from datetime import date, datetime, timedelta

from nicegui import ui

from app import auth
from app.database import get_db
from app.live import LiveView
from app.models import ROLE_ADMIN, ROLE_HOUSEKEEPER, ROLE_MANAGER
from app.services import shift_service as ss
from app.services.check_service import local_today
from app.ui_helpers import (
    MONTH_NAMES, WEEKDAY_NAMES, confirm_dialog, empty_state, format_day, mobile_layout, pill, require_role,
    show_error, show_success, tour_target, undo_snackbar,
)


def render(user: dict, week: str | None = None):
    mine = user["role"] == ROLE_HOUSEKEEPER
    monday = _parse_week(week)

    with mobile_layout("Mis horas" if mine else "Entradas y salidas", active_tab="shifts",
                       back=auth.home_page(user["role"]), user=user):
        @ui.refreshable
        def content():
            if mine:
                clock_card(user, refresh)
            _build_week(user, monday, refresh)

        def refresh():
            live.refresh()

        def fingerprint():
            with get_db() as db:
                return local_today(), ss.shifts_fingerprint(db), [(u.id, u.name) for u in ss.housekeepers(db)]

        content()
        live = LiveView(fingerprint, content.refresh)


def _parse_week(week: str | None) -> date:
    """The Monday of the week in the address; this week's without a valid one, or if it's still to come."""
    this_week = ss.week_start(local_today())
    try:
        return min(ss.week_start(date.fromisoformat(week)), this_week) if week else this_week
    except (ValueError, OverflowError):
        return this_week


# ---------- The housekeeper's button ----------

def clock_card(user: dict, refresh, link: bool = False):
    """Clock in or out, with today's hours so far. link: also a way to the week (on Tareas)."""
    today = local_today()
    with get_db() as db:
        current = ss.current_shift(db, user["id"])
        done = [s for s in ss.shifts_between(db, today, today, user["id"]) if s.end]
        missing = ss.missing_exits(db, user["id"])

    with tour_target(ui.card().classes("w-full p-4 gap-3"), "clock-card"):
        with ui.row().classes("w-full items-center gap-3 no-wrap"):
            with ui.element("div").classes("hogar-icon-badge"):
                ui.icon("work_history" if current else "schedule", size="22px")
            with ui.column().classes("gap-0 flex-1 min-w-0"):
                ui.label(f"Trabajando desde {_since(current)}" if current else
                         "Terminaste por ahora" if done else "Aún no registras tu entrada").classes("font-semibold")
                for s in done:
                    ui.label(f"Hoy: {_times(s)} · {ss.hours_text(s.minutes)}").classes("text-sm text-muted")
        if current:
            ui.button("Registrar salida", icon="logout", on_click=lambda: _clock_out(refresh)).props(
                "outline color=primary no-caps").classes("w-full")
        else:
            ui.button("Registrar entrada", icon="login", on_click=lambda: _clock_in(refresh)).props(
                "color=primary no-caps" + (" outline" if done else "")).classes("w-full")
        if missing:
            days = ", ".join(f"{format_day(s.day)} (entraste a las {s.start:%H:%M})" for s in missing)
            ui.label(f"Falta tu salida del {days}. Dile a tu supervisor a qué hora saliste.").classes(
                "text-xs text-amber-800")
        if link:
            ui.button("Ver mis horas", on_click=lambda: ui.navigate.to("/shifts")).props(
                "flat dense no-caps color=primary").classes("self-center -my-1")


def _since(shift: ss.Shift) -> str:
    """'las 08:02', or 'ayer a las 22:00'."""
    return f"las {shift.start:%H:%M}" if shift.day == local_today() else f"ayer a las {shift.start:%H:%M}"


def _clock_in(refresh):
    shift = _clock(ss.clock_in, refresh)
    if shift:
        undo_snackbar(f"Entrada registrada: {shift.start:%H:%M}", lambda: _undo(ss.undo_clock_in, shift.id, refresh))


def _clock_out(refresh):
    shift = _clock(ss.clock_out, refresh)
    if shift:
        undo_snackbar(f"Salida registrada: {shift.end:%H:%M}", lambda: _undo(ss.undo_clock_out, shift.id, refresh))


def _clock(action, refresh) -> ss.Shift | None:
    current = require_role(ROLE_HOUSEKEEPER)
    if current is None:
        return None
    shift = None
    try:
        with get_db() as db:
            shift = action(db, current["id"])
    except ValueError as e:  # e.g. already done on another phone: show how it is now
        show_error(str(e))
    refresh()
    return shift


def _undo(action, shift_id: int, refresh):
    current = require_role(ROLE_HOUSEKEEPER)
    if current is None:
        return
    try:
        with get_db() as db:
            action(db, current["id"], shift_id)
    except ValueError as e:
        show_error(str(e))
    refresh()


# ---------- For admins and managers, on Tareas ----------

def status_card():
    """Each housekeeper today: working since when, already left, or not here yet. Opens the page."""
    today = local_today()
    with get_db() as db:
        people = []
        for person in ss.housekeepers(db):
            current = ss.current_shift(db, person.id)
            done = [s for s in ss.shifts_between(db, today, today, person.id) if s.end]
            if current:
                text = f"Trabajando desde {_since(current)}"
            elif done:
                text = f"Salió a las {done[-1].end:%H:%M} · {ss.hours_text(sum(s.minutes for s in done))} hoy"
            else:
                text = "Sin entrada hoy"
            people.append((person.name, text, current is not None))
        missing = len(ss.missing_exits(db))
    if not people:
        return
    with ui.card().classes("w-full p-0 gap-0 overflow-hidden"):
        for name, text, working in people:
            row = ui.element("div").classes("hogar-row hogar-row--tappable").props('role="button" tabindex="0"')
            row.on("click", lambda: ui.navigate.to("/shifts")).on("keydown.enter", lambda: ui.navigate.to("/shifts"))
            with row:
                ui.icon("work_history" if working else "schedule", size="24px").classes(
                    ("text-positive" if working else "text-muted") + " mx-1")
                with ui.column().classes("gap-0 flex-1 min-w-0"):
                    ui.label(name).classes("font-medium leading-snug hogar-wrap")
                    ui.label(text).classes("text-xs text-muted")
                ui.icon("chevron_right", size="20px").classes("text-muted")
        if missing:
            ui.label("Falta 1 salida por anotar" if missing == 1 else f"Faltan {missing} salidas por anotar").classes(
                "text-xs text-amber-800 px-4 pb-3")


# ---------- The week ----------

def _build_week(user: dict, monday: date, refresh):
    mine = user["role"] == ROLE_HOUSEKEEPER
    with get_db() as db:
        people = ss.week(db, monday, user["id"] if mine else None)
        missing = [] if mine else ss.missing_exits(db)

    if missing:
        with ui.card().classes("w-full p-3 gap-2 bg-amber-50 border-amber-200"):
            with ui.row().classes("items-center gap-2 no-wrap"):
                ui.icon("history", size="20px").classes("text-amber-800")
                ui.label("Salidas sin registrar").classes("text-sm font-semibold text-amber-900")
            with ui.row().classes("gap-1 flex-wrap"):
                for day in dict.fromkeys(s.day for s in missing):
                    ui.chip(format_day(day), on_click=lambda d=day: ui.navigate.to(f"/shifts?week={d}")).props(
                        "clickable color=amber-2 text-color=amber-10")
            ui.label("Pregunta a qué hora salió y toca ese turno para anotarla. Hasta entonces no suma horas.").classes(
                "text-xs text-amber-900")

    _week_navigator(monday)
    if not people:
        empty_state("schedule", "No hay turnos esta semana",
                    "Cuando haya una ama de llaves con cuenta, aquí verás a qué hora entra y sale.")
    for person in people:
        _person_card(person, monday, mine, refresh)


def _week_navigator(monday: date):
    sunday = monday + timedelta(days=6)
    is_this_week = monday == ss.week_start(local_today())
    first = f"{monday.day}" if monday.month == sunday.month else f"{monday.day} {MONTH_NAMES[monday.month - 1]}"
    dates = f"{first} – {sunday.day} {MONTH_NAMES[sunday.month - 1]}"
    with ui.card().classes("w-full p-1"):
        with ui.row().classes("w-full items-center justify-between no-wrap"):
            ui.button(icon="chevron_left",
                      on_click=lambda: ui.navigate.to(f"/shifts?week={monday - timedelta(days=7)}")).props(
                "flat round color=primary aria-label='Semana anterior'")
            with ui.column().classes("items-center gap-0"):
                ui.label("Esta semana" if is_this_week else dates).classes("font-semibold")
                ui.label(dates if is_this_week else str(sunday.year)).classes("text-xs text-muted")
            following = ui.button(icon="chevron_right",
                                  on_click=lambda: ui.navigate.to(f"/shifts?week={monday + timedelta(days=7)}")).props(
                "flat round color=primary aria-label='Semana siguiente'")
            following.set_enabled(not is_this_week)


def _person_card(person: ss.PersonWeek, monday: date, mine: bool, refresh):
    with ui.card().classes("w-full p-0 gap-0 overflow-hidden"):
        with ui.row().classes("w-full items-center gap-3 no-wrap px-4 py-3"):
            with ui.avatar(color=person.color, size="32px"):
                ui.label(person.name[:1].upper()).classes("text-white text-sm font-semibold")
            ui.label("Total de la semana" if mine else person.name).classes(
                "font-semibold flex-1 min-w-0 hogar-wrap")
            ui.label(ss.hours_text(person.minutes)).classes("text-lg font-bold whitespace-nowrap")
        if not person.shifts:
            ui.label("Sin turnos esta semana").classes("text-sm text-muted px-4 pb-3")
        for shift in person.shifts:
            _shift_row(shift, person, mine, refresh)
        if person.active and not mine:
            ui.button("Agregar un turno", icon="add",
                      on_click=lambda: _shift_dialog(None, person, monday, refresh)).props(
                "flat no-caps color=primary").classes("self-center my-1")


def _shift_row(shift: ss.Shift, person: ss.PersonWeek, mine: bool, refresh):
    row = ui.element("div").classes("hogar-row border-t" + ("" if mine else " hogar-row--tappable")).style(
        "border-color: var(--hogar-border)")
    if not mine:
        def edit():
            _shift_dialog(shift, person, shift.day, refresh)
        row.props('role="button" tabindex="0"').on("click", edit).on("keydown.enter", edit)
    with row:
        with ui.column().classes("gap-0 flex-1 min-w-0"):
            ui.label(f"{WEEKDAY_NAMES[shift.day.weekday()].capitalize()} {shift.day.day}").classes(
                "font-medium leading-snug")
            ui.label(_times(shift)).classes("text-sm text-muted")
            if shift.corrected_by is not None:
                ui.label(f"Corregido por {shift.corrected_by}" if shift.corrected_by else "Corregido").classes(
                    "text-xs text-muted hogar-wrap")
        if shift.missing_exit:
            pill("Falta la salida", "warning")
        elif shift.ongoing:
            pill("Trabajando", "success")
        else:
            ui.label(ss.hours_text(shift.minutes)).classes("font-medium whitespace-nowrap")


def _times(shift: ss.Shift) -> str:
    """'08:02 – 16:10', with the exit's day if it's another one."""
    if shift.end is None:
        return f"Entró a las {shift.start:%H:%M}"
    next_day = " (del día siguiente)" if shift.end.date() != shift.day else ""
    return f"{shift.start:%H:%M} – {shift.end:%H:%M}{next_day}"


# ---------- Correcting (admins and managers) ----------

def _shift_dialog(shift: ss.Shift | None, person: ss.PersonWeek, day: date, refresh):
    """Correct a shift, or add one (shift None) in the week of `day`."""
    if shift is None:
        # Today in this week; its Monday in an earlier one
        day = local_today() if day == ss.week_start(local_today()) else day
    with ui.dialog() as dialog, ui.card().classes("w-full max-w-sm p-5 gap-3"):
        ui.label(("Corregir turno de " if shift else "Agregar un turno a ") + person.name).classes(
            "text-base font-semibold hogar-wrap")
        on = ui.input("Día", value=day.isoformat()).props(
            f"outlined dense type=date stack-label max={local_today()}").classes("w-full")
        with ui.row().classes("w-full gap-2 no-wrap"):
            start = _time_input("Entrada", shift.start if shift else None)
            end = _time_input("Salida", shift.end if shift else None)
        ui.label("Si salió después de medianoche, pon el día en que entró.").classes("text-xs text-muted")

        def save():
            _change(lambda db, by: ss.save_shift(db, by, person.user_id, on.value, start.value, end.value,
                                                 shift_id=shift.id if shift else None),
                    "Turno corregido" if shift else "Turno agregado", dialog, refresh)

        with ui.row().classes("w-full gap-2 mt-1"):
            ui.button("Cancelar", on_click=dialog.close).classes("flex-1").props("outline color=subtle")
            ui.button("Guardar", on_click=save).classes("flex-1").props("color=primary")
        if shift:
            ui.button("Borrar", icon="delete", on_click=lambda: confirm_dialog(
                "¿Borrar este turno?", f"{format_day(shift.day).capitalize()}, {_times(shift)}. "
                "Sus horas dejan de contar.", "Borrar",
                lambda: _change(lambda db, by: ss.delete_shift(db, shift.id), "Turno borrado", dialog, refresh),
            )).props("flat dense no-caps color=negative").classes("self-start")
    dialog.on("hide", dialog.delete)
    dialog.open()


def _time_input(label: str, value: datetime | None):
    return ui.input(label, value=f"{value:%H:%M}" if value else "").props(
        "outlined dense type=time stack-label").classes("flex-1 min-w-0")


def _change(change, message: str, dialog, refresh):
    """Run `change(db, user_id)` if they're still an admin or manager; show what went wrong."""
    current = require_role(ROLE_ADMIN, ROLE_MANAGER)
    if current is None:
        return
    try:
        with get_db() as db:
            change(db, current["id"])
    except ValueError as e:
        show_error(str(e))
        return
    dialog.close()
    show_success(message)
    refresh()
