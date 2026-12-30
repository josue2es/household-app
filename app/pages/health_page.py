"""
Salud — each person's treatments and ailments, and what the others share.

Like Tareas, it has two halves with a switch on top: the medical treatments
and the supplements. Each starts with the doses of the day, to tick off, and
how the last 7 days went (yours, and those of the people in your care); then
your entries of that kind, to add, change, end or delete. The medical half
goes on with your ailments, the ones still going apart from the ones that are
over, each with what was taken for it, and your vital signs (their charts are
in vitals_page). Then come the rest of the household's entries that you may
see (see health_service for who sees what). Each person's AI agent can keep their entries up to date through the
MCP server, with a key made at the bottom of this page.
"""
from datetime import date, datetime, timedelta

from nicegui import ui

from app.database import get_db
from app.live import LiveView
from app.models import KIND_MEDICAL, KIND_SUPPLEMENT, SOURCE_AGENT
from app.pages.vitals_page import render_vital_rows, vital_dialog
from app.services import health_service as hs
from app.services import vitals_service as vs
from app.services.agent_key_service import create_key, list_keys, revoke_key
from app.services.check_service import local_today
from app.services.task_service import LOCAL_TZ, WEEKDAY_NAMES
from app.ui_helpers import (
    check_circle_button, confirm_dialog, empty_state, format_day, local_time, mobile_layout, pill,
    require_role, save_change as _save, section_title, show_error, show_success, tour_target,
)

# How many of your past ailments are in sight; the older ones are folded away
PAST_AILMENTS = 5

# How many days the summary of the doses covers, today included
WEEK_DAYS = 7

# What each kind of treatment is called on the page
KIND_TEXTS = {
    KIND_MEDICAL: {
        "icon": "medication", "view": "Tratamientos",
        "title": "Tratamientos activos", "add": "Agregar tratamiento", "finished": "Tratamientos terminados",
        "new": "Nuevo tratamiento", "edit": "Editar tratamiento", "noun": "Tratamiento",
        "name": "Medicina o tratamiento", "name_example": "Amoxicilina 500 mg",
        "schedule_example": "Cada 8 horas, con comida", "reason_example": "Infección de garganta",
    },
    KIND_SUPPLEMENT: {
        "icon": "spa", "view": "Suplementos",
        "title": "Suplementos activos", "add": "Agregar suplemento", "finished": "Suplementos terminados",
        "new": "Nuevo suplemento", "edit": "Editar suplemento", "noun": "Suplemento",
        "name": "Suplemento", "name_example": "Vitamina D 1000 UI",
        "schedule_example": "Cada mañana, con el desayuno", "reason_example": "Recomendado por mi nutricionista",
    },
}


def render(user: dict, view: str | None = None):
    """view: the half to open on, one of hs.KINDS (a notification about a supplement opens on them)."""
    with mobile_layout("Salud", active_tab="health", user=user):
        shown = {"kind": view if view in hs.KINDS else KIND_MEDICAL}  # kept across refreshes

        @ui.refreshable
        def content():
            _build_page(user, shown, refresh)

        def refresh():
            live.refresh()

        def fingerprint():
            with get_db() as db:
                return hs.health_fingerprint(db), _keys_fingerprint(db, user["id"])

        content()
        # Changes made by the person's agent (or on another phone) show up on their own
        live = LiveView(fingerprint, content.refresh)


def _keys_fingerprint(db, user_id: int) -> tuple:
    return tuple(k.id for k in list_keys(db, user_id))


# ---------- Reading what the page shows (plain data: the session closes) ----------

def _treatment_row(t, today: date, ailments: list) -> dict:
    """ailments: the person's ones shown on the page (a private one isn't named here to the others)."""
    return {
        "id": t.id, "kind": t.kind, "name": t.name, "dose": t.dose, "schedule": t.schedule, "reason": t.reason,
        "start_date": t.start_date, "end_date": t.end_date, "notes": t.notes, "private": t.private,
        "by_agent": t.source == SOURCE_AGENT, "state": hs.treatment_state(t, today),
        "dose_times": list(t.dose_times or []), "reminders": t.reminders,
        "stock": t.stock, "units_per_dose": t.units_per_dose,
        "days_left": hs.days_left(t), "low": hs.is_low(t, today),
        "ailments": [{"id": a.id, "name": a.name} for a in hs.visible_links(t.ailments, ailments)],
    }


def _ailment_row(a, today: date, treatments: list) -> dict:
    """treatments: the person's ones shown on the page, as in _treatment_row."""
    return {
        "id": a.id, "name": a.name, "started_on": a.started_on, "ended_on": a.ended_on,
        "severity": a.severity, "notes": a.notes, "private": a.private,
        "by_agent": a.source == SOURCE_AGENT, "current": hs.ailment_is_current(a, today),
        "treatments": [
            {"id": t.id, "kind": t.kind, "name": t.name, "dose": t.dose, "schedule": t.schedule,
             "start_date": t.start_date, "end_date": t.end_date}
            for t in hs.visible_links(a.treatments, treatments)
        ],
    }


def _person_option(u) -> dict:
    return {"id": u.id, "name": u.name, "color": u.avatar_color}


def _load(user_id: int) -> tuple[list[dict], list[dict], list[hs.DoseSlot], dict, dict[int, dict]]:
    """The people, the agent keys, your doses, your caregivers (and who else could be one),
    and the last days' doses of the treatments whose doses you see, by id."""
    today = local_today()
    with get_db() as db:
        household = hs.household_health(db, user_id)
        people = [
            {
                "id": p.user_id, "name": p.name, "color": p.avatar_color, "is_me": p.is_me,
                "hides_all": p.hides_all, "in_my_care": p.in_my_care,
                "managed": p.managed,
                # Who else keeps this profile, and who else could
                "caregivers": [_person_option(u) for u in hs.caregivers_of(db, p.user_id)] if p.managed else [],
                "possible": [_person_option(u) for u in hs.possible_caregivers(db, p.user_id)] if p.managed else [],
                "doses": hs.care_doses_for_day(db, user_id, p.user_id, today) if p.in_my_care else [],
                "treatments": [_treatment_row(t, today, p.ailments) for t in p.treatments],
                "ailments": [_ailment_row(a, today, p.treatments) for a in p.ailments],
                # Only yours and of those in your care, like the doses
                "vitals": vs.recent(db, p.user_id, by=user_id) if p.is_me or p.in_my_care else {},
            }
            for p in household
        ]
        keys = [{"id": k.id, "label": k.label, "hint": k.hint, "last_used_at": k.last_used_at}
                for k in list_keys(db, user_id)]
        doses = hs.doses_for_day(db, user_id, today)  # plain dataclasses: safe after the session
        care = {"mine": [_person_option(u) for u in hs.caregivers_of(db, user_id)],
                "possible": [_person_option(u) for u in hs.possible_caregivers(db, user_id)]}
        followed = [t for p in household for t in p.treatments
                    if (p.is_me or (p.in_my_care and not t.private)) and hs.is_current_on(t, today)]
        week = hs.adherence(db, followed, WEEK_DAYS)
    return people, keys, doses, care, week


# ---------- The page ----------

def _doses_due(doses: list[hs.DoseSlot], kind: str) -> int:
    """How many of these doses are due by now and not marked yet."""
    now = datetime.now(LOCAL_TZ).strftime("%H:%M")
    return sum(1 for d in doses if d.kind == kind and d.time and d.time <= now and d.log_id is None)


def _build_page(user: dict, shown: dict, refresh):
    people, keys, doses, care, week = _load(user["id"])
    me = next(p for p in people if p["is_me"])
    others = [p for p in people if not p["is_me"]]

    kind = shown["kind"]

    # The count says there's something to take, also in the half that isn't in sight
    every_dose = doses + [d for p in others for d in p["doses"]]
    labels = {k: KIND_TEXTS[k]["view"] + (f" ({due})" if (due := _doses_due(every_dose, k)) else "") for k in hs.KINDS}
    ui.toggle(labels, value=kind, on_change=lambda e: (shown.update(kind=e.value), refresh())).props(
        "spread no-caps unelevated rounded toggle-color=primary color=surface text-color=subtle"
    ).classes("w-full hogar-toggle")

    # --- Yours ---
    with tour_target(ui.column().classes("w-full gap-3"), "health-mine"):
        # The doses and how the week went come first: yours, then those of the people in your care
        of_kind = [d for d in doses if d.kind == kind]
        if of_kind:
            _render_doses("Tomas de hoy", of_kind, refresh)
        _render_week("Últimos 7 días", me["treatments"], week, kind)
        for person in others:
            of_kind = [d for d in person["doses"] if d.kind == kind]
            if of_kind:
                _render_doses(f"Tomas de hoy de {person['name']}", of_kind, refresh, owner_id=person["id"])
            _render_week(f"Últimos 7 días de {person['name']}", person["treatments"], week, kind)

        texts = KIND_TEXTS[kind]
        current = [t for t in me["treatments"] if t["kind"] == kind and t["state"] != hs.FINISHED]
        section_title(texts["title"], len(current))
        if current:
            with ui.card().classes("w-full p-0 gap-0 overflow-hidden"):
                for t in current:
                    _render_treatment(t, refresh, editable=True)
        ui.button(texts["add"], icon="add", on_click=lambda: _treatment_dialog(None, refresh, kind)).props(
            "outline color=primary no-caps").classes("w-full")
        finished = [t for t in me["treatments"] if t["kind"] == kind and t["state"] == hs.FINISHED]
        if finished:
            with ui.card().classes("w-full p-0 gap-0 overflow-hidden"), _folded(
                    f"{texts['finished']} ({len(finished)})"):
                for t in finished:
                    _render_treatment(t, refresh, editable=True)

        if kind == KIND_MEDICAL:
            _render_my_ailments(me["ailments"], refresh)

            section_title("Tus signos vitales")
            if me["vitals"]:
                with ui.card().classes("w-full p-0 gap-0 overflow-hidden"):
                    render_vital_rows(me["vitals"], me["id"])
            ui.button("Anotar una medición", icon="add", on_click=lambda: _vital_dialog(me, refresh)).props(
                "outline color=primary no-caps").classes("w-full")
            if not me["vitals"]:
                ui.label("Presión, glucosa, peso y temperatura, con su gráfica. Solo las ven tú y quien te cuida.").classes(
                    "text-xs text-muted px-1 -mt-2")

    # --- The people in your care ---
    in_care = [p for p in others if p["in_my_care"]]
    section_title("A quién cuidas", len(in_care) or None)
    for person in in_care:
        _render_person(person, refresh, kind)
    ui.button("Agregar a una persona", icon="person_add", on_click=lambda: _profile_dialog(None, refresh)).props(
        "outline color=primary no-caps").classes("w-full")
    ui.label("Para un niño o un adulto mayor que no usa la app: tú llevas sus tomas, sin contraseñas.").classes(
        "text-xs text-muted px-1 -mt-2")

    # Who sees yours
    with tour_target(ui.card().classes("w-full p-3"), "health-hide"):
        with ui.row().classes("w-full items-center gap-3 no-wrap"):
            ui.icon("visibility_off" if me["hides_all"] else "visibility", size="24px").classes("text-muted")
            with ui.column().classes("gap-0 flex-1 min-w-0"):
                ui.label("Ocultar mi información a los demás").classes("font-medium")
                ui.label(
                    ("Ahora solo la ven tú y quien te cuida." if care["mine"] else "Ahora solo tú la ves.")
                    if me["hides_all"]
                    else "La casa ve lo tuyo, menos lo que marcas como privado."
                ).classes("text-xs text-muted")

            def toggle(e):
                if require_role() is None:
                    return
                with get_db() as db:
                    hs.set_health_private(db, user["id"], bool(e.value))
                refresh()

            ui.switch(value=me["hides_all"], on_change=toggle).props("color=primary")

    _render_caregivers(care, refresh)

    # --- The rest of the household ---
    tour_target(section_title("La casa"), "health-others")
    rest = [p for p in others if not p["in_my_care"] and (
        any(t["kind"] == kind for t in p["treatments"]) or (kind == KIND_MEDICAL and p["ailments"]))]
    if not rest and kind == KIND_MEDICAL:
        empty_state("diversity_3", "Nadie más comparte sus tratamientos o dolencias",
                    "Cuando alguien anote uno, aparecerá aquí.")
    elif not rest:
        empty_state("diversity_3", "Nadie más comparte sus suplementos", "Cuando alguien anote uno, aparecerá aquí.")
    for person in rest:
        _render_person(person, refresh, kind)

    # --- Your agent ---
    _render_agent_keys(user, keys, refresh)


def _vital_dialog(person: dict, refresh):
    """Note a reading of this person: you, or someone in your care. It starts on what was measured last."""
    items = [r for readings in person["vitals"].values() for r in readings]
    latest = max(items, key=lambda r: r.at, default=None)
    vital_dialog(None, refresh, person=None if person["is_me"] else person, last=items,
                 **({"kind": latest.kind} if latest else {}))


def _render_caregivers(care: dict, refresh):
    """Who looks after you: only you name them."""
    section_title("Quién te cuida", len(care["mine"]) or None)
    with ui.card().classes("w-full p-4 gap-3"):
        ui.label(
            "Quien elijas ve tus tratamientos, suplementos, dolencias y signos vitales (aunque los ocultes a los "
            "demás), puede marcar tus tomas, anotar cuántas quedan y tus mediciones, y recibe un aviso si una pasa 30 minutos sin marcar "
            "o si algo se acaba. No ve lo que marcas "
            "«Solo para mí» ni puede cambiar lo que anotas."
        ).classes("text-xs text-muted")
        for c in care["mine"]:
            with ui.row().classes("w-full items-center gap-3 no-wrap").props(f'data-caregiver="{c["id"]}"'):
                with ui.avatar(color=c["color"], size="sm"):
                    ui.label(c["name"][:1].upper()).classes("text-white")
                ui.label(c["name"]).classes("text-sm font-medium flex-1 min-w-0 hogar-wrap")
                ui.button(icon="close", on_click=lambda c=c: confirm_dialog(
                    f"¿Quitar a {c['name']}?",
                    "Deja de ver tus tomas y de recibir avisos ahora mismo.", "Quitar",
                    lambda: _save(lambda db, uid: hs.remove_caregiver(db, uid, c["id"], by=uid),
                                  f"{c['name']} ya no te cuida", None, refresh),
                )).props("flat round dense color=subtle aria-label='Quitar cuidador'")
        if care["possible"]:
            ui.button("Elegir quién me cuida", icon="add",
                      on_click=lambda: _caregiver_dialog(care["possible"], refresh)).props(
                "flat no-caps color=primary").classes("self-start -ml-2")


def _caregiver_dialog(possible: list[dict], refresh):
    names = {p["id"]: p["name"] for p in possible}
    with ui.dialog() as dialog, ui.card().classes("w-full max-w-sm p-5 gap-3"):
        ui.label("¿Quién te cuida?").classes("text-base font-semibold")
        chosen = ui.select(names, label="Persona").classes("w-full").props("outlined dense")
        ui.label("Verá tu información de salud y podrá marcar tus tomas. Puedes quitarlo cuando quieras.").classes(
            "text-xs text-muted")

        def save():
            if chosen.value is None:
                show_error("Elige a una persona")
                return
            _save(lambda db, uid: hs.add_caregiver(db, uid, chosen.value),
                  f"{names[chosen.value]} ahora te cuida", dialog, refresh)

        with ui.row().classes("w-full gap-2 mt-1"):
            ui.button("Cancelar", on_click=dialog.close).classes("flex-1").props("outline color=subtle")
            ui.button("Guardar", on_click=save).classes("flex-1").props("color=primary")
    dialog.on("hide", dialog.delete)
    dialog.open()


def _profile_dialog(person: dict | None, refresh):
    """Add someone who doesn't use the app (person None), or change the profile of one you keep."""
    with ui.dialog() as dialog, ui.card().classes("w-full max-w-sm p-5 gap-3"):
        ui.label("Editar perfil" if person else "Agregar a una persona").classes("text-base font-semibold")
        name = ui.input("Nombre", value=person["name"] if person else "").classes("w-full").props(
            "outlined dense maxlength=50")
        shared = ui.checkbox("La casa también puede ver su información",
                             value=bool(person) and not person["hides_all"])
        if not person:
            ui.label("No necesita cuenta ni contraseña. Tú anotas sus tratamientos y recibes sus avisos.").classes(
                "text-xs text-muted")

        def save():
            who = (name.value or "").strip()
            if person:
                _save(lambda db, uid: hs.update_person_in_care(db, person["id"], by=uid, name=who, shared=shared.value),
                      "Perfil guardado", dialog, refresh)
            else:
                _save(lambda db, uid: hs.add_person_in_care(db, uid, who, shared=shared.value),
                      f"{who} está a tu cuidado", dialog, refresh)

        with ui.row().classes("w-full gap-2 mt-1"):
            ui.button("Cancelar", on_click=dialog.close).classes("flex-1").props("outline color=subtle")
            ui.button("Guardar", on_click=save).classes("flex-1").props("color=primary")
        if person:
            _profile_caregivers(person, dialog, refresh)
            ui.button("Quitar este perfil", icon="person_remove", on_click=lambda: confirm_dialog(
                f"¿Quitar a {person['name']}?",
                "Nadie más verá sus registros ni recibirá sus avisos. No se borran: un administrador puede "
                "activarlo de nuevo en Usuarios.",
                "Quitar",
                lambda: _save(lambda db, uid: hs.archive_person_in_care(db, person["id"], by=uid),
                              "Perfil quitado", dialog, refresh),
            )).props("flat dense no-caps color=negative").classes("self-start")
    dialog.on("hide", dialog.delete)
    dialog.open()


def _profile_caregivers(person: dict, dialog, refresh):
    """Who keeps this profile: any of them can add another, or remove one while someone is left."""
    ui.separator()
    ui.label(f"Quién cuida a {person['name']}").classes("text-sm font-medium hogar-wrap")
    for c in person["caregivers"]:
        with ui.row().classes("w-full items-center gap-2 no-wrap").props(f'data-profile-caregiver="{c["id"]}"'):
            ui.label(c["name"]).classes("text-sm flex-1 min-w-0 hogar-wrap")
            if len(person["caregivers"]) > 1:
                ui.button(icon="close", on_click=lambda c=c: _save(
                    lambda db, uid: hs.remove_caregiver(db, person["id"], c["id"], by=uid),
                    f"{c['name']} ya no cuida a {person['name']}", dialog, refresh,
                )).props("flat round dense color=subtle aria-label='Quitar cuidador'")
    if person["possible"]:
        names = {p["id"]: p["name"] for p in person["possible"]}
        ui.select(names, label="Agregar a otro cuidador", on_change=lambda e: _save(
            lambda db, uid: hs.add_caregiver(db, person["id"], e.value, by=uid),
            f"{names[e.value]} también cuida a {person['name']}", dialog, refresh,
        )).classes("w-full").props("outlined dense")


def _render_person(person: dict, refresh, kind: str):
    """Someone else's entries of this kind and, with the medical ones, their ailments and vital signs."""
    medical = kind == KIND_MEDICAL
    current_t = [t for t in person["treatments"] if t["kind"] == kind and t["state"] != hs.FINISHED]
    current_a = [a for a in person["ailments"] if a["current"]] if medical else []
    with ui.card().classes("w-full p-0 gap-0 overflow-hidden"):
        with ui.row().classes("w-full items-center gap-3 no-wrap px-4 pt-3 pb-2"):
            with ui.avatar(color=person["color"], size="md"):
                ui.label(person["name"][:1].upper()).classes("text-white")
            ui.label(person["name"]).classes("font-semibold flex-1 min-w-0 hogar-wrap")
            if person["in_my_care"]:
                pill("A tu cuidado", "info", icon="volunteer_activism")
            if person["managed"]:
                ui.button(icon="settings", on_click=lambda: _profile_dialog(person, refresh)).props(
                    "flat round dense color=subtle aria-label='Editar perfil'")
        if not current_t and not current_a:
            ui.label("Nada actual.").classes("text-sm text-muted px-4 pb-3")
        for t in current_t:
            if person["managed"]:
                _render_treatment(t, refresh, editable=True, person=person)
                continue
            on_extra = on_stock = None
            if person["in_my_care"] and t["state"] == hs.CURRENT:
                def on_extra(t=t):
                    confirm_dialog(f"¿Anotar una toma de {t['name']}?",
                                   f"Queda como una toma extra de {person['name']}, a esta hora.", "Anotar",
                                   lambda: _take(t["id"], None, refresh, person["id"]), confirm_color="primary")

                def on_stock(t=t):
                    _stock_dialog(t, person, refresh)
            _render_treatment(t, None, editable=False, on_extra=on_extra, on_stock=on_stock)
        for a in current_a:
            _render_ailment(a, refresh, editable=person["managed"], person=person)
        if medical:
            render_vital_rows(person["vitals"], person["id"])
        _render_history(person, refresh, kind)
        if person["managed"]:
            with ui.row().classes("w-full gap-1 px-3 py-2"):
                for label, add in (
                    ("Tratamiento", lambda: _treatment_dialog(None, refresh, KIND_MEDICAL, person)),
                    ("Dolencia", lambda: _ailment_dialog(None, refresh, person)),
                    ("Medición", lambda: _vital_dialog(person, refresh)),
                ) if medical else (
                    ("Suplemento", lambda: _treatment_dialog(None, refresh, KIND_SUPPLEMENT, person)),
                ):
                    ui.button(label, icon="add", on_click=add).props("flat dense no-caps color=primary")
        elif person["in_my_care"]:
            if medical:
                ui.button("Medición", icon="add", on_click=lambda: _vital_dialog(person, refresh)).props(
                    "flat dense no-caps color=primary").classes("self-start mx-3 mt-2")
            ui.button("Dejar de cuidar", icon="person_remove", on_click=lambda: confirm_dialog(
                f"¿Dejar de cuidar a {person['name']}?",
                "Dejas de ver sus tomas y de recibir avisos. Para volver, tiene que elegirte de nuevo.",
                "Dejar de cuidar",
                lambda: _save(lambda db, uid: hs.remove_caregiver(db, person["id"], uid, by=uid),
                              f"Ya no cuidas a {person['name']}", None, refresh),
            )).props("flat dense no-caps color=subtle").classes("self-start mx-3 mb-2")


def _render_doses(title: str, doses: list[hs.DoseSlot], refresh, *, owner_id: int | None = None):
    """
    A list of today's doses: tick each one off when it's taken, or skip it (↶ undoes both).
    owner_id: whose they are, when it's someone in your care.
    """
    now = datetime.now(LOCAL_TZ).strftime("%H:%M")
    left = sum(1 for d in doses if d.time and d.log_id is None)
    section_title(title, left)
    with ui.card().classes("w-full p-0 gap-0 overflow-hidden"):
        for d in doses:
            with ui.element("div").classes("hogar-row").props(f'data-dose="{d.treatment_id}-{d.time or "extra"}"'):
                ui.label(d.time or "Extra").classes(
                    "w-12 text-sm font-semibold " + ("text-muted" if d.log_id else "")
                )
                with ui.column().classes("gap-0 flex-1 min-w-0 hogar-wrap"):
                    ui.label(d.name).classes("font-medium" + (" text-muted line-through" if d.taken else ""))
                    by = f" · la marcó {d.marked_by}" if d.marked_by else ""
                    if d.skipped:
                        ui.label(f"Omitida{by}").classes("text-xs text-muted")
                    elif d.taken:
                        ui.label(f"Tomada a las {local_time(d.taken_at)}{by}").classes("text-xs text-positive")
                    elif d.time <= now:  # due from its time on
                        ui.label("Pendiente" + (f" · {d.dose}" if d.dose else "")).classes("text-xs text-warning")
                    elif d.dose:
                        ui.label(d.dose).classes("text-xs text-muted")
                if d.log_id:
                    ui.button(icon="undo", on_click=lambda d=d: _untake(d, refresh, owner_id)).props(
                        "flat round dense color=subtle aria-label='Deshacer toma'"
                    )
                else:
                    ui.button("Omitir", on_click=lambda d=d: _skip(d, refresh, owner_id)).props(
                        "flat dense no-caps color=subtle size=sm aria-label='Omitir toma'"
                    )
                    check_circle_button(lambda d=d: _take(d.treatment_id, d.time, refresh, owner_id),
                                        label="Marcar como tomada")


def _take(treatment_id: int, time: str | None, refresh, owner_id: int | None = None):
    """Mark a dose: yours, or that of someone in your care (owner_id)."""
    current = require_role()
    if current is None:
        return
    try:
        with get_db() as db:
            hs.take_dose(db, owner_id or current["id"], treatment_id, time, by=current["id"])
    except ValueError as e:
        show_error(str(e))
        return
    ui.notify("Toma anotada", type="positive", position="top")
    refresh()


def _skip(d: hs.DoseSlot, refresh, owner_id: int | None = None):
    current = require_role()
    if current is None:
        return
    try:
        with get_db() as db:
            hs.skip_dose(db, owner_id or current["id"], d.treatment_id, d.time, by=current["id"])
    except ValueError as e:
        show_error(str(e))
        return
    ui.notify("Toma omitida", type="info", position="top")
    refresh()


def _untake(d: hs.DoseSlot, refresh, owner_id: int | None = None):
    current = require_role()
    if current is None:
        return
    try:
        with get_db() as db:
            hs.untake_dose(db, owner_id or current["id"], d.log_id, by=current["id"])
    except ValueError as e:
        show_error(str(e))
        return
    ui.notify("Marca quitada", type="info", position="top")
    refresh()


# How each day of the week summary went: icon, color and what it means
DAY_MARKS = {
    "taken": ("check_circle", "text-positive", "todo tomado"),
    "partial": ("remove_circle", "text-warning", "alguna sin tomar"),
    "missed": ("cancel", "text-negative", "sin tomar"),
    "skipped": ("do_not_disturb_on", "text-muted", "omitida"),
}


def _day_mark(day: dict) -> str | None:
    """Which of DAY_MARKS a day of a dose_history gets; None when no dose was due yet."""
    if day["missed"]:
        return "partial" if day["taken"] else "missed"
    if day["skipped"]:
        return "partial" if day["taken"] else "skipped"
    return "taken" if day["taken"] else None


def _render_week(title: str, treatments: list[dict], week: dict[int, dict], kind: str):
    """The last days' doses of these treatments (the ones of this kind): how many were taken, and a mark per day."""
    histories = [(t["name"], week[t["id"]]) for t in treatments if t["kind"] == kind and t["id"] in week]
    if not histories:
        return
    section_title(title)
    today = local_today()
    days = [today - timedelta(days=n) for n in range(WEEK_DAYS - 1, -1, -1)]
    with ui.card().classes("w-full p-0 gap-0 overflow-hidden"):
        for name, history in histories:
            by_day = {day["day"]: day for day in history["days"]}
            with ui.element("div").classes("hogar-row").props("data-week"):
                with ui.column().classes("gap-1 flex-1 min-w-0 hogar-wrap"):
                    with ui.row().classes("w-full items-baseline gap-x-2 gap-y-0"):
                        ui.label(name).classes("font-medium")
                        text = f"{history['taken']} de {history['due']} toma{'s' if history['due'] != 1 else ''}"
                        if history["skipped"]:
                            text += f" · {history['skipped']} omitida{'s' if history['skipped'] != 1 else ''}"
                        ui.label(text).classes("text-xs text-muted")
                    with ui.row().classes("w-full justify-between no-wrap gap-0"):
                        for day in days:
                            mark = _day_mark(by_day[day.isoformat()]) if day.isoformat() in by_day else None
                            icon, color, meaning = DAY_MARKS.get(
                                mark, ("radio_button_unchecked", "text-gray-300", "sin tomas"))
                            with ui.column().classes("items-center gap-0").props(
                                f'role=img aria-label="{format_day(day)}: {meaning}"'
                            ):
                                ui.icon(icon, size="22px").classes(color)
                                ui.label(WEEKDAY_NAMES[day.weekday()][:2]).classes("text-xs text-muted")


def _folded(title: str):
    """What's over, folded away inside a card."""
    return ui.expansion(title, icon="history").classes("w-full hogar-flush").props("header-class='text-muted'")


def _render_my_ailments(ailments: list[dict], refresh):
    """Your ailments: the ones still going, then, apart, the ones that are over."""
    current = [a for a in ailments if a["current"]]
    past = [a for a in ailments if not a["current"]]
    section_title("Dolencias activas", len(current))
    if current:
        with ui.card().classes("w-full p-0 gap-0 overflow-hidden"):
            for a in current:
                _render_ailment(a, refresh, editable=True)
    ui.button("Anotar una dolencia", icon="add", on_click=lambda: _ailment_dialog(None, refresh)).props(
        "outline color=primary no-caps").classes("w-full")
    if past:
        section_title("Dolencias pasadas", len(past))
        with ui.card().classes("w-full p-0 gap-0 overflow-hidden"):
            for a in past[:PAST_AILMENTS]:
                _render_ailment(a, refresh, editable=True)
            if older := past[PAST_AILMENTS:]:
                with _folded(f"Ver las anteriores ({len(older)})"):
                    for a in older:
                        _render_ailment(a, refresh, editable=True)


def _render_history(person: dict, refresh, kind: str):
    """Someone else's finished treatments of this kind and, with the medical ones, their past ailments, folded away."""
    finished_t = [t for t in person["treatments"] if t["kind"] == kind and t["state"] == hs.FINISHED]
    past_a = [a for a in person["ailments"] if not a["current"]] if kind == KIND_MEDICAL else []
    if not finished_t and not past_a:
        return
    with _folded(f"Historial ({len(finished_t) + len(past_a)})"):
        for t in finished_t:
            _render_treatment(t, refresh, editable=person["managed"], person=person)
        for a in past_a:
            _render_ailment(a, refresh, editable=person["managed"], person=person)


def _day_label(d: date) -> str:
    """'lunes 12 oct', with the year when it isn't this one."""
    return format_day(d) + (f" {d.year}" if d.year != local_today().year else "")


def _dates_label(start: date | None, end: date | None, *, since: str, until: str) -> str:
    if start and end:
        return f"{_day_label(start)} – {_day_label(end)}"
    if start:
        return f"{since} {_day_label(start)}"
    if end:
        return f"{until} {_day_label(end)}"
    return ""


def _tags(entry: dict):
    if entry["private"]:
        pill("Privado", "neutral", icon="lock")
    if entry["by_agent"]:
        pill("Agente", "info", icon="smart_toy")


def _render_treatment(t: dict, refresh, *, editable: bool, on_extra=None, on_stock=None,
                      person: dict | None = None):
    """
    One treatment. on_extra: a button to note an extra dose, on_stock:
    one to say how many are left (both for a caregiver). person: whose it is,
    when you keep their profile.
    """
    row = ui.element("div").classes("hogar-row" + (" hogar-row--tappable cursor-pointer" if editable else ""))
    if editable:
        row.on("click", lambda: _treatment_dialog(t, refresh, person=person))
    with row:
        with ui.element("div").classes("hogar-icon-badge"):
            ui.icon(KIND_TEXTS[t["kind"]]["icon"], size="22px")
        with ui.column().classes("gap-0 flex-1 min-w-0 hogar-wrap"):
            with ui.row().classes("items-center gap-1"):
                ui.label(t["name"]).classes("font-medium" + (" text-muted" if t["state"] == hs.FINISHED else ""))
                if t["state"] == hs.UPCOMING:
                    pill("Próximo", "warning")
                _tags(t)
            details = " · ".join(x for x in (t["dose"], t["schedule"]) if x)
            if details:
                ui.label(details).classes("text-sm")
            if t["dose_times"] and t["state"] != hs.FINISHED:
                with ui.row().classes("items-center gap-1 text-xs text-muted"):
                    ui.icon("notifications_active" if t["reminders"] else "schedule", size="14px")
                    ui.label(" · ".join(t["dose_times"]))
            if (editable or on_stock) and t["stock"] is not None and t["state"] != hs.FINISHED:
                label = hs.stock_label(t["stock"], t["days_left"])
                if t["low"]:
                    pill(f"Se acaba · {label}", "warning", icon="inventory_2")
                else:
                    ui.label(label).classes("text-xs text-muted")
            # What it's for: its ailments, and the reason unless it's one of them
            purposes = [a["name"] for a in t["ailments"]]
            if t["reason"].casefold() not in [name.casefold() for name in purposes]:
                purposes.append(t["reason"])
            extra = " · ".join(x for x in (
                *purposes,
                _dates_label(t["start_date"], t["end_date"], since="Desde el", until="Hasta el"),
            ) if x)
            if extra:
                ui.label(extra).classes("text-xs text-muted")
        if on_stock:
            ui.button(icon="inventory_2", on_click=lambda: on_stock()).props(
                "flat round dense color=primary aria-label='Anotar cuántas quedan'")
        if on_extra:
            ui.button(icon="add", on_click=lambda: on_extra()).props(
                "flat round dense color=primary aria-label='Anotar una toma'")
        if editable:
            ui.icon("chevron_right", size="22px").classes("text-muted")


def _render_ailment(a: dict, refresh, *, editable: bool, person: dict | None = None):
    """One ailment, whether it's still going, and what was taken for it."""
    row = ui.element("div").classes("hogar-row" + (" hogar-row--tappable cursor-pointer" if editable else "")).props(
        f'data-ailment="{"current" if a["current"] else "past"}"')
    if editable:
        row.on("click", lambda: _ailment_dialog(a, refresh, person))
    with row:
        with ui.element("div").classes("hogar-icon-badge"):
            ui.icon("sick" if a["current"] else "task_alt", size="22px").classes("" if a["current"] else "text-muted")
        with ui.column().classes("gap-0 flex-1 min-w-0 hogar-wrap"):
            with ui.row().classes("items-center gap-1"):
                ui.label(a["name"]).classes("font-medium" + ("" if a["current"] else " text-muted"))
                pill("Activa", "info") if a["current"] else pill("Ya pasó", "neutral")
                if a["severity"]:
                    pill(hs.SEVERITY_LABELS[a["severity"]], {1: "neutral", 2: "warning", 3: "danger"}[a["severity"]])
                _tags(a)
            ui.label(_dates_label(a["started_on"], a["ended_on"], since="Desde el", until="Hasta el")).classes(
                "text-xs text-muted"
            )
            if a["notes"]:
                ui.label(a["notes"]).classes("text-sm")
            for t in a["treatments"]:
                _render_taken(t)
            if editable:
                # .stop: tapping it doesn't open the ailment's form too
                ui.button("Anexar tratamiento", icon="add").on(
                    "click.stop", lambda: _attach_dialog(a, refresh, person)
                ).props("flat dense no-caps size=sm color=primary").classes("-ml-1")
        if editable:
            ui.icon("chevron_right", size="22px").classes("text-muted")


def _render_taken(t: dict):
    """A treatment, inside the ailment it was for: what, how much and when."""
    with ui.row().classes("w-full items-start gap-2 no-wrap mt-1").props("data-taken"):
        ui.icon(KIND_TEXTS[t["kind"]]["icon"], size="18px").classes("text-muted mt-px")
        with ui.column().classes("gap-0 flex-1 min-w-0 hogar-wrap"):
            ui.label(t["name"]).classes("text-sm font-medium")
            details = " · ".join(x for x in (
                t["dose"], t["schedule"],
                _dates_label(t["start_date"], t["end_date"], since="Desde el", until="Hasta el"),
            ) if x)
            if details:
                ui.label(details).classes("text-xs text-muted")


# ---------- Dialogs ----------

def _entries_of(person: dict | None) -> tuple[dict[int, str], dict[int, str]]:
    """
    The treatments and the ailments to choose from when linking them, by id:
    yours, or those of a profile you keep. The medical ones first, then newest first.
    """
    current = require_role()
    if current is None:
        return {}, {}
    with get_db() as db:
        owner_id = person["id"] if person else current["id"]
        owner = next((p for p in hs.household_health(db, current["id"]) if p.user_id == owner_id), None)
        if owner is None:
            return {}, {}

        def label(name: str, start: date | None, end: date | None) -> str:
            dates = _dates_label(start, end, since="desde el", until="hasta el")
            return f"{name} ({dates})" if dates else name

        return ({t.id: label(t.name, t.start_date, t.end_date)
                 for t in sorted(owner.treatments, key=lambda t: hs.KINDS.index(t.kind))},
                {a.id: label(a.name, a.started_on, a.ended_on) for a in owner.ailments})


def _links_select(label: str, options: dict[int, str], chosen: list[int]):
    """Choose any number of entries to link. Hidden when there's nothing to choose."""
    select = ui.select(options, label=label, multiple=True, value=[i for i in chosen if i in options]).classes(
        "w-full").props("outlined dense use-chips options-dense")
    select.set_visibility(bool(options))
    return select


def _attach_dialog(a: dict, refresh, person: dict | None):
    """What was prescribed or taken for this ailment: something already noted, or a new treatment."""
    treatments, _ = _entries_of(person)

    def add_new():
        _treatment_dialog(None, refresh, person=person, ailment=a)

    if not treatments:
        add_new()
        return
    with ui.dialog() as dialog, ui.card().classes("w-full max-w-sm p-5 gap-3"):
        ui.label(f"¿Qué se tomó para «{a['name']}»?" if person else f"¿Qué tomaste para «{a['name']}»?").classes(
            "text-base font-semibold hogar-wrap")
        chosen = _links_select("Tratamientos ya anotados", treatments, [t["id"] for t in a["treatments"]])
        ui.button("Agregar uno nuevo", icon="add", on_click=lambda: (dialog.close(), add_new())).props(
            "flat dense no-caps color=primary").classes("self-start")
        with ui.row().classes("w-full gap-2 mt-1"):
            ui.button("Cancelar", on_click=dialog.close).classes("flex-1").props("outline color=subtle")
            ui.button("Guardar", on_click=lambda: _save(
                lambda db, uid: hs.update_ailment(db, person["id"] if person else uid, a["id"], by=uid,
                                                  treatment_ids=chosen.value),
                "Dolencia guardada", dialog, refresh,
            )).classes("flex-1").props("color=primary")
    dialog.on("hide", dialog.delete)
    dialog.open()

def _date_input(label: str, value: date | None):
    # One per line: a phone's date field doesn't shrink enough to fit two side by side
    return ui.input(label, value=value.isoformat() if value else "").props(
        "outlined dense type=date stack-label clearable"
    ).classes("w-full")


def _number(value: float | None) -> str:
    """A number as people write it here: '30', '0,5'; '' for none."""
    return "" if value is None else f"{value:g}".replace(".", ",")


def _stock_inputs(t: dict | None):
    """The two fields to count what's left of a treatment."""
    with ui.row().classes("w-full gap-2 no-wrap"):
        stock = ui.input("Cuántas quedan", value=_number(t["stock"]) if t else "", placeholder="30").classes(
            "flex-1 min-w-0").props("outlined dense inputmode=decimal")
        per_dose = ui.input("Cuántas por toma", value=_number(t["units_per_dose"]) if t else "1").classes(
            "flex-1 min-w-0").props("outlined dense inputmode=decimal")
    ui.label("Pastillas, ml… Cada toma las descuenta y te avisamos antes de que se acaben. "
             "Vacío: sin llevar la cuenta.").classes("text-xs text-muted -mt-2")
    return stock, per_dose


def _stock_dialog(t: dict, person: dict, refresh):
    """How many are left of a treatment of someone in your care."""
    with ui.dialog() as dialog, ui.card().classes("w-full max-w-sm p-5 gap-3"):
        ui.label(f"{t['name']} de {person['name']}").classes("text-base font-semibold hogar-wrap")
        stock, per_dose = _stock_inputs(t)
        with ui.row().classes("w-full gap-2 mt-1"):
            ui.button("Cancelar", on_click=dialog.close).classes("flex-1").props("outline color=subtle")
            ui.button("Guardar", on_click=lambda: _save(
                lambda db, uid: hs.set_stock(db, person["id"], t["id"], stock.value, per_dose.value, by=uid),
                "Cuenta guardada", dialog, refresh,
            )).classes("flex-1").props("color=primary")
    dialog.on("hide", dialog.delete)
    dialog.open()


def _treatment_dialog(t: dict | None, refresh, new_kind: str = KIND_MEDICAL, person: dict | None = None,
                      ailment: dict | None = None):
    """
    Add (t None) or change a treatment: yours, or that of a profile you keep
    (person). ailment: what a new one is for; it starts on the ailment's dates.
    """
    _, ailments = _entries_of(person)
    linked = [a["id"] for a in t["ailments"]] if t else [ailment["id"]] if ailment else []

    def owner(uid: int) -> int:
        return person["id"] if person else uid

    with ui.dialog() as dialog, ui.card().classes("w-full max-w-sm p-5 gap-3"):
        for_whom = f" de {person['name']}" if person else ""
        title = ui.label().classes("text-base font-semibold hogar-wrap")
        kind = ui.toggle({KIND_MEDICAL: "Tratamiento médico", KIND_SUPPLEMENT: "Suplemento"},
                         value=t["kind"] if t else new_kind).props(
            "spread no-caps unelevated rounded toggle-color=primary color=surface text-color=subtle dense"
        ).classes("w-full hogar-toggle")
        name = ui.input("", value=t["name"] if t else "").classes("w-full").props("outlined dense")
        dose = ui.input("Dosis", value=t["dose"] if t else "", placeholder="1 cápsula").classes(
            "w-full").props("outlined dense")
        schedule = ui.input("Cada cuánto", value=t["schedule"] if t else "").classes("w-full").props("outlined dense")
        reason = ui.input("Para qué", value=t["reason"] if t else "").classes("w-full").props("outlined dense")
        for_ailments = _links_select("Para qué dolencias", ailments, linked)
        times = ui.input("Horas de las tomas", value=", ".join(t["dose_times"]) if t else "",
                         placeholder="08:00, 16:00, 24:00").classes("w-full").props(
            "outlined dense hint='Separadas por comas. Vacío: sin horario fijo (si hay dolor…)'")
        reminders = ui.checkbox("Recordarme a esas horas", value=t["reminders"] if t else True)
        stock, per_dose = _stock_inputs(t)
        start = _date_input("Desde", t["start_date"] if t else ailment["started_on"] if ailment else local_today())
        end = _date_input("Hasta (vacío: sin fecha de fin)", t["end_date"] if t else ailment["ended_on"] if ailment else None)
        notes = ui.textarea("Notas", value=t["notes"] if t else "").classes("w-full").props(
            "outlined dense autogrow")
        private = ui.checkbox("Solo para mí (la casa no lo ve)", value=t["private"] if t else False)
        private.set_visibility(person is None)  # a profile's entries are shared or hidden all together

        def show_kind():
            """The title and the examples, for the chosen kind."""
            texts = KIND_TEXTS[kind.value]
            title.set_text(texts["edit" if t else "new"] + for_whom)
            name.props["label"] = texts["name"]
            name.props["placeholder"] = texts["name_example"]
            schedule.props["placeholder"] = texts["schedule_example"]
            reason.props["placeholder"] = texts["reason_example"]
            for field in (name, schedule, reason):
                field.update()

        show_kind()
        kind.on_value_change(show_kind)

        opened_stock = stock.value

        def fields() -> dict:
            # The count only if it was changed here: a dose may have been marked elsewhere meanwhile
            count = {"stock": stock.value} if (stock.value or "") != opened_stock else {}
            # The ailments too: the agent may have linked another one
            links = {"ailment_ids": for_ailments.value} if set(for_ailments.value) != set(linked) or not t else {}
            return {**count, **links, "units_per_dose": per_dose.value, "kind": kind.value, "name": name.value or "", "dose": dose.value or "", "schedule": schedule.value or "",
                    "reason": reason.value or "", "start_date": start.value or None,
                    "end_date": end.value or None, "notes": notes.value or "", "private": private.value,
                    "dose_times": times.value or "", "reminders": reminders.value}

        def save():
            noun = KIND_TEXTS[kind.value]["noun"]
            if t:
                _save(lambda db, uid: hs.update_treatment(db, owner(uid), t["id"], by=uid, **fields()),
                      f"{noun} guardado", dialog, refresh)
            else:
                _save(lambda db, uid: hs.add_treatment(db, owner(uid), by=uid, **fields()),
                      f"{noun} agregado", dialog, refresh)

        with ui.row().classes("w-full gap-2 mt-1"):
            ui.button("Cancelar", on_click=dialog.close).classes("flex-1").props("outline color=subtle")
            ui.button("Guardar", on_click=save).classes("flex-1").props("color=primary")
        if t:
            noun = KIND_TEXTS[t["kind"]]["noun"]
            with ui.row().classes("w-full gap-2 justify-between"):
                if t["state"] == hs.CURRENT:
                    ui.button("Anotar una toma", icon="medication", on_click=lambda: _save(
                        lambda db, uid: hs.take_dose(db, owner(uid), t["id"], by=uid),
                        "Toma anotada", dialog, refresh,
                    )).props("flat dense no-caps color=primary")
                    ui.button("Terminar hoy", icon="event_available", on_click=lambda: _save(
                        lambda db, uid: hs.end_treatment(db, owner(uid), t["id"], by=uid),
                        f"{noun} terminado", dialog, refresh,
                    )).props("flat dense no-caps color=primary")
                ui.button("Borrar", icon="delete", on_click=lambda: confirm_dialog(
                    f"¿Borrar este {noun.lower()}?",
                    "Si ya no se toma, mejor «Terminar hoy»: así queda en el historial.",
                    "Borrar",
                    lambda: _save(lambda db, uid: hs.delete_treatment(db, owner(uid), t["id"], by=uid),
                                  f"{noun} borrado", dialog, refresh),
                )).props("flat dense no-caps color=negative")
    dialog.on("hide", dialog.delete)
    dialog.open()


def _ailment_dialog(a: dict | None, refresh, person: dict | None = None):
    """As _treatment_dialog, for an ailment."""
    treatments, _ = _entries_of(person)
    linked = [t["id"] for t in a["treatments"]] if a else []

    def owner(uid: int) -> int:
        return person["id"] if person else uid

    with ui.dialog() as dialog, ui.card().classes("w-full max-w-sm p-5 gap-3"):
        ui.label(("Editar dolencia" if a else "Anotar una dolencia")
                 + (f" de {person['name']}" if person else "")).classes("text-base font-semibold hogar-wrap")
        name = ui.input("¿Qué siente o tiene?" if person else "¿Qué sientes o tienes?", value=a["name"] if a else "",
                        placeholder="Dolor de cabeza").classes("w-full").props("outlined dense")
        started = _date_input("Desde", a["started_on"] if a else local_today())
        ended = _date_input("Hasta (vacío: todavía sigue)", a["ended_on"] if a else None)
        ui.label("Intensidad").classes("text-xs text-muted -mb-2")
        severity = ui.toggle({0: "Sin decir", 1: "Leve", 2: "Moderada", 3: "Fuerte"},
                             value=(a["severity"] or 0) if a else 0).props(
            "spread no-caps unelevated rounded toggle-color=primary color=surface text-color=subtle dense"
        ).classes("w-full hogar-toggle")
        taken = _links_select("Tratamientos para esto", treatments, linked)
        notes = ui.textarea("Notas", value=a["notes"] if a else "",
                            placeholder="Qué ayudó, qué lo provocó…").classes("w-full").props("outlined dense autogrow")
        private = ui.checkbox("Solo para mí (la casa no lo ve)", value=a["private"] if a else False)
        private.set_visibility(person is None)

        def fields() -> dict:
            # What was taken only if it was changed here, as in _treatment_dialog
            links = {"treatment_ids": taken.value} if set(taken.value) != set(linked) else {}
            return {**links, "name": name.value or "", "started_on": started.value or None,
                    "ended_on": ended.value or None, "severity": severity.value or None,
                    "notes": notes.value or "", "private": private.value}

        def save():
            if a:
                _save(lambda db, uid: hs.update_ailment(db, owner(uid), a["id"], by=uid, **fields()),
                      "Dolencia guardada", dialog, refresh)
            else:
                _save(lambda db, uid: hs.add_ailment(db, owner(uid), by=uid, **fields()),
                      "Dolencia anotada", dialog, refresh)

        with ui.row().classes("w-full gap-2 mt-1"):
            ui.button("Cancelar", on_click=dialog.close).classes("flex-1").props("outline color=subtle")
            ui.button("Guardar", on_click=save).classes("flex-1").props("color=primary")
        if a:
            with ui.row().classes("w-full gap-2 justify-between"):
                if a["current"]:
                    ui.button("Ya pasó", icon="event_available", on_click=lambda: _save(
                        lambda db, uid: hs.end_ailment(db, owner(uid), a["id"], by=uid),
                        "Dolencia terminada", dialog, refresh,
                    )).props("flat dense no-caps color=primary")
                ui.button("Borrar", icon="delete", on_click=lambda: confirm_dialog(
                    "¿Borrar esta dolencia?", "Se quita del historial.", "Borrar",
                    lambda: _save(lambda db, uid: hs.delete_ailment(db, owner(uid), a["id"], by=uid),
                                  "Dolencia borrada", dialog, refresh),
                )).props("flat dense no-caps color=negative")
    dialog.on("hide", dialog.delete)
    dialog.open()


# ---------- Your agent ----------

def _render_agent_keys(user: dict, keys: list[dict], refresh):
    section_title("Tu agente")
    with tour_target(ui.card().classes("w-full p-4 gap-3"), "health-agent"):
        with ui.row().classes("items-center gap-3 no-wrap"):
            with ui.element("div").classes("hogar-icon-badge"):
                ui.icon("smart_toy", size="22px")
            with ui.column().classes("gap-0 min-w-0"):
                ui.label("Conectar tu agente").classes("font-medium")
                ui.label(
                    "Tu asistente de IA (Claude, por ejemplo) puede anotar aquí tus tratamientos, "
                    "suplementos, dolencias y signos vitales cuando se los cuentes. Dale una clave: con ella solo puede ver y "
                    "cambiar lo tuyo, y hacer lo que tú puedes hacer en la app."
                ).classes("text-xs text-muted")
        for key in keys:
            with ui.row().classes("w-full items-center gap-2 no-wrap"):
                ui.icon("key", size="20px").classes("text-muted")
                with ui.column().classes("gap-0 flex-1 min-w-0 hogar-wrap"):
                    ui.label(key["label"]).classes("text-sm font-medium")
                    used = (f"Usada el {format_day(key['last_used_at'].date())}" if key["last_used_at"]
                            else "Sin usar todavía")
                    ui.label(f"{key['hint']}… · {used}").classes("text-xs text-muted")
                ui.button(icon="delete", on_click=lambda k=key: confirm_dialog(
                    "¿Quitar esta clave?",
                    f"«{k['label']}» deja de funcionar ahora mismo: ese agente ya no podrá entrar.",
                    "Quitar",
                    lambda: _revoke(k["id"], refresh),
                )).props("flat round dense color=subtle aria-label='Quitar clave'")
        ui.button("Crear una clave", icon="add", on_click=lambda: _new_key_dialog(refresh)).props(
            "flat no-caps color=primary"
        ).classes("self-start -ml-2")


def _revoke(key_id: int, refresh):
    current = require_role()
    if current is None:
        return
    try:
        with get_db() as db:
            revoke_key(db, key_id, current["id"])
    except ValueError as e:
        show_error(str(e))
        return
    show_success("Clave quitada")
    refresh()


def _new_key_dialog(refresh):
    with ui.dialog() as dialog, ui.card().classes("w-full max-w-sm p-5 gap-3"):
        ui.label("Nueva clave para tu agente").classes("text-base font-semibold")
        body = ui.column().classes("w-full gap-3")
        with body:
            label = ui.input("¿Para qué agente es?", placeholder="Claude en mi teléfono").classes(
                "w-full").props("outlined dense")
            with ui.row().classes("w-full gap-2 mt-1"):
                ui.button("Cancelar", on_click=dialog.close).classes("flex-1").props("outline color=subtle")

                def create():
                    current = require_role()
                    if current is None:
                        return
                    try:
                        with get_db() as db:
                            _, key = create_key(db, current["id"], label.value or "")
                    except ValueError as e:
                        show_error(str(e))
                        return
                    created["yes"] = True
                    body.clear()
                    with body:
                        _show_new_key(key, dialog)

                ui.button("Crear", on_click=create).classes("flex-1").props("color=primary")

    # Redraw the page (with the new key on its list) only once the dialog is
    # closed: redrawing now would close it before the key is copied.
    created = {"yes": False}

    def on_hide():
        dialog.delete()
        if created["yes"]:
            refresh()

    dialog.on("hide", on_hide)
    dialog.open()


def _show_new_key(key: str, dialog):
    ui.label("Cópiala ahora: por seguridad no se vuelve a mostrar.").classes("text-sm font-medium")
    ui.label(key).classes("w-full p-3 rounded-lg bg-gray-100 font-mono text-xs break-all").props(
        "data-agent-key"
    )
    ui.button("Copiar", icon="content_copy", on_click=lambda: (
        ui.clipboard.write(key), ui.notify("Clave copiada", type="positive", position="top")
    )).props("flat no-caps color=primary").classes("self-start -ml-2")
    ui.label(
        "En tu agente, agrega el servidor MCP de la casa y usa esta clave en el encabezado "
        "«Authorization: Bearer <clave>». Si la pierdes, quítala y crea otra."
    ).classes("text-xs text-muted")
    ui.button("Listo", on_click=dialog.close).classes("w-full").props("color=primary")
