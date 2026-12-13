"""
'Cómo usar la app': the full guided tour, each topic on its own, and the
news. Open from the avatar menu. The tours are in app/tours.py.
"""
from nicegui import ui

from app import auth, onboarding, tours
from app.ui_helpers import mobile_layout, section_title


def render(user: dict, start: str | None = None):
    with mobile_layout("Cómo usar la app", active_tab="help", back=auth.home_page(user["role"]), user=user):
        full = tours.full_tour(user)

        # --- The full tour ---
        with ui.card().classes("w-full p-5 gap-3 hogar-help-hero"):
            with ui.row().classes("items-center gap-3 no-wrap"):
                with ui.element("div").classes("hogar-icon-badge hogar-icon-badge--lg"):
                    ui.icon(full.icon, size="30px")
                with ui.column().classes("gap-0"):
                    ui.label("Recorrido completo").classes("text-lg font-bold")
                    ui.label(f"{len(full.steps)} pasos · unos 3 minutos").classes("text-xs text-muted")
            ui.label(
                "Te enseño la app sobre las pantallas de verdad: ilumino cada botón y te explico "
                "para qué sirve. Mientras dura, nada se cambia por accidente."
            ).classes("text-sm")
            ui.button("Empezar el recorrido", icon="play_arrow",
                      on_click=lambda: tours.start(tours.full_tour(user))).classes("w-full")

        # --- Each topic ---
        section_title("Por partes")
        with ui.card().classes("w-full p-0 gap-0 overflow-hidden"):
            for topic in tours.topics(user["role"]):
                _topic_row(topic)

        # --- What's new ---
        section_title("Novedades")
        with ui.card().classes("w-full p-0 gap-0 overflow-hidden"):
            with ui.element("div").classes("hogar-row cursor-pointer").on(
                "click", lambda: onboarding.open_news(auth.current_user() or user)
            ):
                with ui.element("div").classes("hogar-icon-badge"):
                    ui.icon("campaign", size="22px")
                with ui.column().classes("gap-0 flex-1 min-w-0"):
                    ui.label("Lo nuevo en la app").classes("font-medium")
                    ui.label("Los cambios y mejoras, del más nuevo al más viejo.").classes(
                        "text-xs text-muted"
                    )
                ui.icon("chevron_right", size="22px").classes("text-muted")

    if start:
        tour = tours.find(user, start)
        if tour:
            ui.timer(0.3, lambda: tours.start(tour), once=True)


def _topic_row(topic: tours.Tour):
    with ui.element("div").classes("hogar-row cursor-pointer").on(
        "click", lambda: tours.start(topic)
    ).props(f'data-topic="{topic.key}"'):
        with ui.element("div").classes("hogar-icon-badge"):
            ui.icon(topic.icon, size="22px")
        with ui.column().classes("gap-0 flex-1 min-w-0"):
            ui.label(topic.title).classes("font-medium")
            ui.label(topic.description).classes("text-xs text-muted")
        ui.icon("play_circle", size="26px").classes("text-primary")
