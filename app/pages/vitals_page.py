"""
Signos vitales — one person's blood pressure, glucose, weight and
temperature over time: a chart, and the readings under it to change or
delete. Yours, or those of someone in your care (see vitals_service for who
sees and changes what). The Salud page links here, and uses the rows and the
form of this module too.
"""
from datetime import datetime, timedelta

from nicegui import ui

from app.charts import DARK, LIGHT, axis, tooltip
from app.database import get_db
from app.live import LiveView
from app.models import VITAL_GLUCOSE, VITAL_PRESSURE, VITAL_TEMPERATURE, VITAL_WEIGHT, User
from app.services import health_service as hs
from app.services import vitals_service as vs
from app.services.check_service import local_today
from app.services.task_service import LOCAL_TZ
from app.ui_helpers import (
    MONTH_NAMES, confirm_dialog, empty_state, format_day, mobile_layout, pill, save_change, section_title,
)

ICONS = {VITAL_PRESSURE: "favorite", VITAL_GLUCOSE: "water_drop", VITAL_WEIGHT: "monitor_weight",
         VITAL_TEMPERATURE: "thermostat"}

# How far back the chart goes (days; 0: everything)
PERIODS = {30: "30 días", 90: "3 meses", 365: "1 año", 0: "Todo"}

# How many readings the list shows at first, and how many more each time
LIST_STEP = 30

# With more points than this, the line goes without a dot on each
MAX_DOTS = 60


def vitals_url(person_id: int, kind: str) -> str:
    return f"/health/vitals?person={person_id}&kind={kind}"


def render(user: dict, person_id: int | None, kind: str | None):
    person_id = person_id or user["id"]
    mine = person_id == user["id"]
    with get_db() as db:
        allowed = vs.may_see(db, person_id, user["id"])
        name = db.get(User, person_id).name if allowed else ""
    if not allowed:
        ui.navigate.to("/health")
        return

    person = None if mine else {"id": person_id, "name": name}
    # dark: only the phone knows, so the page is drawn once it says
    state = {"kind": kind if kind in vs.KINDS else None, "days": None, "shown": LIST_STEP, "dark": None}

    with mobile_layout("Signos vitales", active_tab="health", subtitle="" if mine else name, back="/health",
                       user=user):
        @ui.refreshable
        def content():
            if state["dark"] is not None:
                _build_page(user, person, state, refresh)

        def refresh():
            live.refresh()

        def fingerprint():
            with get_db() as db:
                return hs.health_fingerprint(db)

        content()
        live = LiveView(fingerprint, content.refresh)

        async def draw():
            state["dark"] = bool(await ui.run_javascript("document.body.classList.contains('body--dark')"))
            content.refresh()

        ui.timer(0, draw, once=True)


def _build_page(user: dict, person: dict | None, state: dict, refresh):
    owner_id = person["id"] if person else user["id"]
    with get_db() as db:
        if not vs.may_see(db, owner_id, user["id"]):  # they stopped being the caregiver meanwhile
            ui.navigate.to("/health")
            return
        if state["kind"] is None:
            state["kind"] = next(iter(vs.recent(db, owner_id, by=user["id"])), VITAL_PRESSURE)
        everything = vs.readings(db, owner_id, state["kind"], by=user["id"])
    kind = state["kind"]
    if state["days"] is None:
        state["days"] = _best_period(everything)

    def choose(**changes):
        state.update(changes, shown=LIST_STEP)
        refresh()

    _toggle(vs.KIND_LABELS, kind, lambda e: choose(kind=e.value, days=None))
    ui.button("Anotar una medición", icon="add",
              on_click=lambda: vital_dialog(None, refresh, kind=kind, person=person, last=everything)).props(
        "outline color=primary no-caps").classes("w-full")
    if not everything:
        empty_state(ICONS[kind], "Aún no hay mediciones", "Anota la primera y aquí verás cómo va cambiando.")
        return

    items = [r for r in everything if not state["days"] or r.at.date() > local_today() - timedelta(days=state["days"])]
    unit = everything[-1].unit
    with ui.card().classes("w-full p-4 gap-2"):
        last = everything[-1]
        with ui.column().classes("gap-0"):
            ui.label("Última medición").classes("text-xs text-muted")
            with ui.row().classes("items-baseline gap-2"):
                ui.label(last.text).classes("text-3xl font-bold")
                ui.label(unit).classes("text-sm text-muted")
            ui.label(_when_label(last)).classes("text-xs text-muted")
        _toggle(PERIODS, state["days"], lambda e: choose(days=e.value))
        if items:
            _chart(kind, items, unit, DARK if state["dark"] else LIGHT)
        else:
            ui.label("Sin mediciones en este periodo.").classes("text-sm text-muted py-4")

    if not items:
        return
    section_title("Mediciones", len(items))
    with ui.card().classes("w-full p-0 gap-0 overflow-hidden"):
        for r in items[::-1][:state["shown"]]:
            _render_reading(r, refresh, person)
    if len(items) > state["shown"]:
        def more():
            state["shown"] += LIST_STEP
            refresh()
        ui.button("Ver más", on_click=more).props("flat no-caps color=primary").classes("self-center")


def _toggle(options: dict, value, on_change):
    ui.toggle(options, value=value, on_change=on_change).props(
        "spread no-caps unelevated rounded toggle-color=primary color=surface text-color=subtle dense"
    ).classes("w-full hogar-toggle hogar-toggle--tight")


def _best_period(items: list[vs.Reading]) -> int:
    """The shortest period with something to compare: two readings."""
    today = local_today()
    return next((days for days in PERIODS
                 if days and sum(r.at.date() > today - timedelta(days=days) for r in items) >= 2), 0)


def _when_label(r: vs.Reading) -> str:
    """'hoy 08:10 · En ayunas'."""
    day, today = r.at.date(), local_today()
    if day == today:
        label = "hoy"
    elif day == today - timedelta(days=1):
        label = "ayer"
    else:
        label = format_day(day) + (f" {day.year}" if day.year != today.year else "")
    return f"{label} {r.at:%H:%M}" + (f" · {vs.MOMENTS[r.moment]}" if r.moment else "")


# ---------- The chart ----------

def _chart(kind: str, items: list[vs.Reading], unit: str, colors: dict):
    """The readings over time; the pressure's two numbers are two lines on the same axis."""
    today = local_today()
    # At least a week wide, so readings of a single day don't look like a long time
    first = min(items[0].at.date(), today - timedelta(days=6))
    names = ("Alta (sistólica)", "Baja (diastólica)") if kind == VITAL_PRESSURE else (vs.KIND_LABELS[kind],)

    def points(of) -> list[dict]:
        return [{"value": [f"{r.at:%Y-%m-%dT%H:%M:%S}", vs.in_unit(of(r), r.unit, unit)],  # no zone: the house's time
                 "tip": f"{_when_label(r)}<br><b>{r.text} {r.unit}</b>"} for r in items]

    def series(name: str, color: str, data: list[dict]) -> dict:
        value = vs.number(data[-1]["value"][1])
        data[-1] = {**data[-1], "symbol": "circle", "symbolSize": 9,
                    "label": {"show": True, "position": "top", "formatter": value,
                              "color": colors["text"], "fontWeight": 600}}
        return {
            "type": "line", "name": name, "data": data,
            "lineStyle": {"color": color, "width": 2, "cap": "round", "join": "round"},
            "symbol": "circle" if len(data) <= MAX_DOTS else "none", "symbolSize": 8,
            "itemStyle": {"color": color, "borderColor": colors["surface"], "borderWidth": 2},
        }

    lines = [series(names[0], colors["series"], points(lambda r: r.value))]
    if kind == VITAL_PRESSURE:
        lines.append(series(names[1], colors["series2"], points(lambda r: r.value2)))
    months = "[" + ",".join(f"'{m}'" for m in MONTH_NAMES) + "]"
    long = (today - first).days > 300
    date_label = ("v => { const d = new Date(v); return "
                  + (f"{months}[d.getMonth()] + ' ' + d.getFullYear()" if long
                     else f"d.getDate() + ' ' + {months}[d.getMonth()]") + "; }")
    # When every reading is the same (or there's only one), the chart can't choose a scale by itself
    values = [point["value"][1] for line in lines for point in line["data"]]
    margin = 1 if kind in (VITAL_TEMPERATURE, VITAL_WEIGHT) else 10
    flat = {"min": round(min(values) - margin), "max": round(max(values) + margin)} if len(set(values)) == 1 else {}
    ui.echart({
        "animation": False,
        "grid": {"left": 40, "right": 20, "top": 36 if len(lines) > 1 else 24, "bottom": 24},
        **({"legend": {"top": 0, "left": 0, "itemWidth": 16, "itemHeight": 8, "selectedMode": False,
                       "textStyle": {"color": colors["muted"], "fontSize": 12}}} if len(lines) > 1 else {}),
        "xAxis": {"type": "time", "min": f"{first}T00:00:00", "max": f"{today}T23:59:59",
                  "minInterval": 24 * 3600 * 1000, "splitNumber": 4,
                  **axis(colors, splitLine={"show": False},
                         axisLabel={"color": colors["muted"], "fontSize": 11, "hideOverlap": True,
                                    ":formatter": date_label})},
        # Not from zero: what matters is the change
        "yAxis": {"type": "value", "scale": True, "splitNumber": 4, **flat,
                  "minInterval": 0.5 if kind in (VITAL_TEMPERATURE, VITAL_WEIGHT) else 5,
                  **axis(colors, axisLine={"show": False},
                         axisLabel={"color": colors["muted"], "fontSize": 11,
                                    ":formatter": "v => String(v).replace('.', ',')"})},
        "tooltip": tooltip(colors, "axis"),
        "series": lines,
    }).classes("w-full h-56").props(
        f'role=img aria-label="Gráfica de {vs.KIND_LABELS[kind].lower()}: {len(items)} mediciones, abajo en la lista"')


# ---------- Rows ----------

def _render_reading(r: vs.Reading, refresh, person: dict | None):
    row = ui.element("div").classes("hogar-row" + (" hogar-row--tappable" if r.editable else "")).props(
        f'data-reading="{r.id}"')
    if r.editable:
        row.on("click", lambda: vital_dialog(r, refresh, person=person))
    with row:
        with ui.column().classes("gap-0 flex-1 min-w-0 hogar-wrap"):
            with ui.row().classes("items-center gap-1"):
                ui.label(f"{r.text} {r.unit}").classes("font-medium")
                if r.private:
                    pill("Privado", "neutral", icon="lock")
                if r.by_agent:
                    pill("Agente", "info", icon="smart_toy")
            ui.label(_when_label(r) + (f" · la anotó {r.noted_by}" if r.noted_by else "")).classes(
                "text-xs text-muted")
            if r.notes:
                ui.label(r.notes).classes("text-sm")
        if r.editable:
            ui.icon("chevron_right", size="20px").classes("text-muted")


def render_vital_rows(recent: dict[str, list[vs.Reading]], person_id: int):
    """On the Salud page: the last reading of each kind with its small line; tapping one opens its chart."""
    for kind, items in recent.items():
        last = items[-1]
        with ui.element("div").classes("hogar-row hogar-row--tappable").props(f'data-vital="{kind}"').on(
            "click", lambda kind=kind: ui.navigate.to(vitals_url(person_id, kind))
        ):
            with ui.element("div").classes("hogar-icon-badge"):
                ui.icon(ICONS[kind], size="22px")
            with ui.column().classes("gap-0 flex-1 min-w-0 hogar-wrap"):
                ui.label(vs.KIND_LABELS[kind]).classes("text-xs text-muted")
                ui.label(f"{last.text} {last.unit}").classes("font-medium")
                ui.label(_when_label(last)).classes("text-xs text-muted")
            _sparkline(items)
            ui.icon("chevron_right", size="20px").classes("text-muted")


def _sparkline(items: list[vs.Reading]):
    """The last readings as a small line, without numbers: which way it's going. Needs two."""
    if len(items) < 2:
        return
    width, height, margin = 72, 28, 3
    unit = items[-1].unit
    lines = [[vs.in_unit(r.value, r.unit, unit) for r in items]]
    if items[-1].value2 is not None:
        lines.append([r.value2 for r in items])
    low, high = min(map(min, lines)), max(map(max, lines))
    step = (width - 2 * margin) / (len(items) - 1)

    def y(value: float) -> float:
        return height / 2 if high == low else margin + (height - 2 * margin) * (high - value) / (high - low)

    drawn = "".join(
        f'<polyline fill="none" stroke="var({color})" stroke-width="2" stroke-linecap="round" '
        f'stroke-linejoin="round" points="{" ".join(f"{margin + i * step:.1f},{y(v):.1f}" for i, v in enumerate(line))}"/>'
        for color, line in zip(("--chart-series", "--chart-series2"), lines))
    ui.html(f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}" aria-hidden="true">{drawn}</svg>',
            sanitize=False).classes("shrink-0")  # only numbers of ours


# ---------- The form ----------

def vital_dialog(r: vs.Reading | None, refresh, *, kind: str = VITAL_PRESSURE, person: dict | None = None,
                 last: list[vs.Reading] | None = None):
    """
    Note a reading (r None) or change one: yours, or of someone in your care
    (person). last: earlier ones, so a weight starts in the unit used before.
    """
    if r:
        kind = r.kind
    weight_unit = next((x.unit for x in reversed([r] if r else last or []) if x.kind == VITAL_WEIGHT),
                       vs.UNITS[VITAL_WEIGHT][0])
    with ui.dialog() as dialog, ui.card().classes("w-full max-w-sm p-5 gap-3"):
        ui.label(("Editar medición" if r else "Anotar una medición") + (f" de {person['name']}" if person else "")
                 ).classes("text-base font-semibold hogar-wrap")
        what = ui.select(vs.KIND_LABELS, value=kind, label="Qué mides").classes("w-full").props("outlined dense")

        def number_input(label: str, value: float | None, example: str):
            return ui.input(label, value="" if value is None else f"{value:g}".replace(".", ","),
                            placeholder=example).classes("flex-1 min-w-0").props("outlined dense inputmode=decimal")

        with ui.row().classes("w-full gap-2 no-wrap") as pressure_row:
            high = number_input("Alta (sistólica)", r.value if r else None, "120")
            low = number_input("Baja (diastólica)", r.value2 if r else None, "80")
        with ui.row().classes("w-full gap-2 no-wrap items-center") as value_row:
            value = number_input("Medida", r.value if r else None, "")
            unit = ui.toggle(list(vs.UNITS[VITAL_WEIGHT]), value=weight_unit).props(
                "no-caps unelevated rounded toggle-color=primary color=surface text-color=subtle dense"
            ).classes("hogar-toggle")
        moment = ui.toggle({"": "Sin decir", **vs.MOMENTS}, value=(r.moment or "") if r else "").props(
            "spread no-caps unelevated rounded toggle-color=primary color=surface text-color=subtle dense"
        ).classes("w-full hogar-toggle hogar-toggle--tight")
        at = ui.input("Cuándo", value=f"{r.at if r else datetime.now(LOCAL_TZ):%Y-%m-%dT%H:%M}").props(
            "outlined dense type=datetime-local stack-label").classes("w-full")
        notes = ui.input("Notas", value=r.notes if r else "", placeholder="Brazo izquierdo, sentado…").classes(
            "w-full").props(f"outlined dense maxlength={vs.MAX_NOTES}")
        private = ui.checkbox("Solo para mí (tampoco lo ve quien me cuida)", value=r.private if r else False)
        private.set_visibility(person is None)

        def show_kind():
            """The fields of the chosen kind."""
            is_pressure = what.value == VITAL_PRESSURE
            pressure_row.set_visibility(is_pressure)
            value_row.set_visibility(not is_pressure)
            unit.set_visibility(what.value == VITAL_WEIGHT)
            moment.set_visibility(what.value == VITAL_GLUCOSE)
            units = vs.UNITS[what.value]
            value.props["label"] = vs.KIND_LABELS[what.value] + (f" ({units[0]})" if len(units) == 1 else "")
            value.update()

        show_kind()
        what.on_value_change(show_kind)

        def save():
            is_pressure = what.value == VITAL_PRESSURE
            fields = dict(kind=what.value, value=high.value if is_pressure else value.value,
                          value2=low.value if is_pressure else None,
                          unit=unit.value if what.value == VITAL_WEIGHT else None,
                          moment=moment.value if what.value == VITAL_GLUCOSE else None,
                          at=at.value, notes=notes.value, private=private.value)

            def change(db, uid):
                owner = person["id"] if person else uid
                if r:
                    vs.update_reading(db, owner, r.id, by=uid, **fields)
                else:
                    vs.add_reading(db, owner, by=uid, **fields)

            save_change(change, "Medición guardada" if r else "Medición anotada", dialog, refresh)

        with ui.row().classes("w-full gap-2 mt-1"):
            ui.button("Cancelar", on_click=dialog.close).classes("flex-1").props("outline color=subtle")
            ui.button("Guardar", on_click=save).classes("flex-1").props("color=primary")
        if r:
            ui.button("Borrar", icon="delete", on_click=lambda: confirm_dialog(
                "¿Borrar esta medición?", "Se quita de la lista y de la gráfica.", "Borrar",
                lambda: save_change(
                    lambda db, uid: vs.delete_reading(db, person["id"] if person else uid, r.id, by=uid),
                    "Medición borrada", dialog, refresh),
            )).props("flat dense no-caps color=negative").classes("self-start")
    dialog.on("hide", dialog.delete)
    dialog.open()
