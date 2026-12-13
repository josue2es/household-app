"""
Estadísticas — admins and managers see how much of the housekeeper's
work gets done, how it's rated, and which chores get skipped most.
(What counts is explained in app/services/stats_service.py.)

Charts follow the app's chart rules: one hue per chart, thin marks, the
value printed only on the latest point, a tooltip on tap, and the
numbers in a table under each chart ("Ver los datos").
"""
from datetime import timedelta

from nicegui import ui

from app import auth
from app.database import get_db
from app.services.check_service import average_rating, local_today
from app.services.stats_service import most_skipped, weekly
from app.ui_helpers import MONTH_NAMES, empty_state, mobile_layout, tour_target

WEEKS = 8

# Chart colors (checked with the dataviz palette validator: >= 3:1 on each surface).
LIGHT = {"series": "#4f46e5", "surface": "#ffffff", "text": "#1d2130", "muted": "#6b7084", "grid": "#e6e8ef"}
DARK = {"series": "#818cf8", "surface": "#1b1e2a", "text": "#e7e9f0", "muted": "#9a9fb2", "grid": "#2e3242"}


def render(user: dict):
    with mobile_layout("Estadísticas", active_tab="stats", back=auth.home_page(user["role"])):
        today = local_today()
        with get_db() as db:
            weeks = weekly(db, today, WEEKS)
            skipped = most_skipped(db, today)
            avg, rated = average_rating(db, today - timedelta(days=29))

        if not any(w.due for w in weeks) and not rated:
            empty_state("insights", "Aún no hay datos",
                        "Las estadísticas aparecen después del primer día con tareas.")
            return

        _kpis(weeks, avg, rated)
        charts = ui.column().classes("w-full gap-3")
        _skipped_card(skipped)

        async def draw_charts():
            # The chart colors depend on light or dark mode, which only the phone knows
            dark = await ui.run_javascript("document.body.classList.contains('body--dark')")
            colors = DARK if dark else LIGHT
            with charts:
                _completion_chart(weeks, today, colors)
                _rating_chart(weeks, today, colors)

        ui.timer(0, draw_charts, once=True)


# ---------- Headline numbers ----------

def _kpis(weeks, avg, rated):
    recent, before = weeks[-4:], weeks[-8:-4]
    recent_pct = _percent(recent)
    before_pct = _percent(before)
    with tour_target(ui.element("div").classes("grid grid-cols-2 gap-3 w-full"), "stats-kpis"):
        with ui.card().classes("p-4 gap-0"):
            ui.label("Hechas a tiempo").classes("text-xs text-muted")
            ui.label("—" if recent_pct is None else f"{recent_pct}%").classes("text-3xl font-bold")
            ui.label("últimas 4 semanas").classes("text-xs text-muted")
            if recent_pct is not None and before_pct is not None and recent_pct != before_pct:
                up = recent_pct > before_pct
                with ui.row().classes("items-center gap-1 mt-1 no-wrap"):
                    ui.icon("trending_up" if up else "trending_down", size="16px").classes(
                        "text-positive" if up else "text-negative"
                    )
                    ui.label(f"{recent_pct - before_pct:+d} pts vs. las 4 anteriores").classes("text-xs")
        with ui.card().classes("p-4 gap-0"):
            ui.label("Calificación").classes("text-xs text-muted")
            ui.label("—" if not rated else f"{avg:.1f} ★").classes("text-3xl font-bold")
            ui.label(f"{rated} evaluaciones en 30 días" if rated else "sin evaluaciones en 30 días").classes(
                "text-xs text-muted"
            )


def _percent(weeks) -> int | None:
    due = sum(w.due for w in weeks)
    return round(100 * sum(w.done for w in weeks) / due) if due else None


def _week_label(week, today) -> str:
    return f"{week.start.day} {MONTH_NAMES[week.start.month - 1]}"


def _week_name(week, today) -> str:
    if week.start <= today < week.start + timedelta(days=7):
        return "Esta semana (hasta ayer)"
    return f"Semana del {_week_label(week, today)}"


# ---------- Charts ----------

def _axis(colors, **extra):
    return {
        "axisLine": {"lineStyle": {"color": colors["grid"]}},
        "axisTick": {"show": False},
        "axisLabel": {"color": colors["muted"], "fontSize": 11},
        "splitLine": {"lineStyle": {"color": colors["grid"], "width": 1}},
        **extra,
    }


def _tooltip(colors, trigger):
    return {
        "trigger": trigger,
        "confine": True,
        "backgroundColor": colors["surface"],
        "borderColor": colors["grid"],
        "textStyle": {"color": colors["text"], "fontSize": 13},
        ":formatter": "p => (Array.isArray(p) ? p[0] : p).data.tip",
        **({"axisPointer": {"type": "line", "lineStyle": {"color": colors["muted"], "width": 1}}}
           if trigger == "axis" else {}),
    }


def _card(title: str, subtitle: str):
    card = ui.card().classes("w-full p-4 gap-1")
    with card:
        ui.label(title).classes("font-semibold")
        ui.label(subtitle).classes("text-xs text-muted")
    return card


def _completion_chart(weeks, today, colors):
    with _card("Tareas hechas por semana",
               "Tareas con día fijo, sin días libres. Toca una barra para ver el detalle."):
        last = max((i for i, w in enumerate(weeks) if w.due), default=None)
        data = []
        for i, w in enumerate(weeks):
            if not w.due:
                data.append(None)
                continue
            item = {"value": w.percent,
                    "tip": f"{_week_name(w, today)}<br><b>{w.percent}%</b> · {w.done} de {w.due} tareas"}
            if i == last:
                item["label"] = {"show": True, "position": "top", "formatter": "{c}%",
                                 "color": colors["text"], "fontWeight": 600}
            data.append(item)
        ui.echart({
            "animation": False,
            "grid": {"left": 40, "right": 8, "top": 24, "bottom": 24},
            "xAxis": {"type": "category", "data": [_week_label(w, today) for w in weeks],
                      **_axis(colors, splitLine={"show": False})},
            "yAxis": {"type": "value", "min": 0, "max": 100, "interval": 25,
                      **_axis(colors, axisLabel={"color": colors["muted"], "fontSize": 11,
                                                 "formatter": "{value}%"}, axisLine={"show": False})},
            "tooltip": _tooltip(colors, "item"),
            "series": [{
                "type": "bar", "data": data, "barMaxWidth": 24,
                "itemStyle": {"color": colors["series"], "borderRadius": [4, 4, 0, 0]},
                "emphasis": {"itemStyle": {"opacity": 0.85}},
            }],
        }).classes("w-full h-56")
        _data_table(["Semana", "Hechas", "Debidas", "%"],
                    [[_week_name(w, today), w.done, w.due, f"{w.percent}%"] for w in weeks if w.due])


def _rating_chart(weeks, today, colors):
    with _card("Calificación promedio por semana", "De 1 a 5 estrellas. Toca un punto para ver el detalle."):
        if not any(w.ratings for w in weeks):
            ui.label("Aún no hay evaluaciones en estas semanas.").classes("text-sm text-muted py-4")
            return
        last = max(i for i, w in enumerate(weeks) if w.ratings)
        data = []
        for i, w in enumerate(weeks):
            if not w.ratings:
                data.append(None)
                continue
            item = {"value": w.rating,
                    "tip": f"{_week_name(w, today)}<br><b>{w.rating:.1f} ★</b> · {w.ratings} evaluaciones"}
            if i == last:
                item["label"] = {"show": True, "position": "top", "formatter": "{c}",
                                 "color": colors["text"], "fontWeight": 600}
            data.append(item)
        ui.echart({
            "animation": False,
            "grid": {"left": 28, "right": 16, "top": 24, "bottom": 24},
            "xAxis": {"type": "category", "data": [_week_label(w, today) for w in weeks],
                      "boundaryGap": False, **_axis(colors, splitLine={"show": False})},
            "yAxis": {"type": "value", "min": 1, "max": 5, "interval": 1,
                      **_axis(colors, axisLine={"show": False})},
            "tooltip": _tooltip(colors, "axis"),
            "series": [{
                "type": "line", "data": data, "connectNulls": False,
                "lineStyle": {"color": colors["series"], "width": 2, "cap": "round", "join": "round"},
                "symbol": "circle", "symbolSize": 9,
                "itemStyle": {"color": colors["series"], "borderColor": colors["surface"], "borderWidth": 2},
            }],
        }).classes("w-full h-48")
        _data_table(["Semana", "Promedio", "Evaluaciones"],
                    [[_week_name(w, today), f"{w.rating:.1f}", w.ratings] for w in weeks if w.ratings])


def _data_table(headers: list[str], rows: list[list]):
    """The chart's numbers as a table, folded under it (for reading them without tapping)."""
    with ui.expansion("Ver los datos").classes("w-full text-sm").props("dense"):
        with ui.element("table").classes("hogar-data-table"):
            with ui.element("tr"):
                for header in headers:
                    with ui.element("th"):
                        ui.label(header)
            for row in rows:
                with ui.element("tr"):
                    for value in row:
                        with ui.element("td"):
                            ui.label(str(value))


# ---------- Most skipped ----------

def _skipped_card(skipped):
    with tour_target(_card("Las que más se quedan sin hacer",
                           "Últimos 30 días, sin contar hoy ni los días libres."), "stats-skipped"):
        if not skipped:
            ui.label("Nada se quedó sin hacer. ¡Muy bien!").classes("text-sm text-muted py-2")
            return
        with ui.column().classes("w-full gap-3 mt-2"):
            for s in skipped:
                with ui.column().classes("w-full gap-1"):
                    with ui.row().classes("w-full items-baseline no-wrap gap-2"):
                        ui.label(s.name).classes("text-sm font-medium flex-1 min-w-0 truncate")
                        ui.label(f"{s.missed} de {s.due} días").classes("text-xs text-muted tabular-nums")
                    meter = ui.element("div").classes("hogar-meter")
                    meter.props.update({  # set directly: a task name may contain quotes
                        "role": "meter", "aria-valuemin": 0, "aria-valuemax": s.due, "aria-valuenow": s.missed,
                        "aria-label": f"{s.name}: {s.missed} de {s.due} días sin hacer",
                    })
                    with meter:
                        ui.element("div").classes("hogar-meter__fill").style(
                            f"width: {100 * s.missed / s.due:.0f}%"
                        )
