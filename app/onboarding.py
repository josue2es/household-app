"""
The guide ("Cómo usar la app") and the news ("Novedades").

- The guide is a few slides that explain the app to each role. It opens by
  itself the first time a person opens a page, and again from the avatar
  menu → Cómo usar la app.
- The news lists the entries of app/changelog.py. When there are entries the
  person hasn't seen, it opens by itself on their next page; it's always in
  the avatar menu → Novedades.

What each person has seen is kept in the database (users.news_seen), not in
the phone, so it follows them to any phone and survives logging out.

mobile_layout() (app/ui_helpers.py) calls `show_on_arrival` on every page.
"""
from dataclasses import dataclass

from nicegui import ui

from app import changelog
from app.database import get_db
from app.models import ROLE_ADMIN, ROLE_HOUSEKEEPER, ROLE_MANAGER
from app.services.user_service import mark_news_seen
from app.ui_helpers import MONTH_NAMES, pill


@dataclass(frozen=True)
class Slide:
    icon: str   # a Material icon name
    title: str
    text: str


# ---------- The guide's slides, by role ----------
# Keep each text short: it's read on a phone, one slide at a time.
# The first slide's title is replaced by a greeting with the person's name.

_WELCOME = "Hola"

_SHOPPING = Slide(
    "shopping_cart", "La lista de compras",
    "En Compras, escribe o dicta (🎤) lo que falta en la casa. Cuando lo compres, "
    "toca el círculo. Todos ven la misma lista al momento.",
)

_MENU = Slide(
    "account_circle", "Tu menú",
    "Toca tu inicial, arriba a la derecha, para activar las notificaciones, cambiar a modo "
    "oscuro, ver las novedades o volver a ver esta guía.",
)

_ADD_TASKS = Slide(
    "add_task", "Organiza las tareas",
    "Con el botón + agregas una tarea y eliges cada cuánto se repite. En «Administrar "
    "tareas» las cambias, las borras o se las asignas a una persona.",
)

SLIDES: dict[str, list[Slide]] = {
    ROLE_HOUSEKEEPER: [
        Slide("home", _WELCOME,
              "Aquí verás las tareas de cada día y la lista de compras de la casa. "
              "Desliza para ver cómo funciona."),
        Slide("check_circle", "Tus tareas de hoy",
              "En Tareas aparece solo lo de hoy. Toca el círculo de una tarea cuando la "
              "termines. ¿Fue un error? Toca «Deshacer»."),
        Slide("photo_camera", "Tareas con foto",
              "Cada día, 2 tareas se completan con una foto: toca «Tomar foto y completar» "
              "y fotografía el trabajo terminado."),
        Slide("date_range", "Sin día fijo y la semana",
              "Las tareas «Libre» no tienen día fijo: siguen en la lista hasta que las hagas. "
              "Toca «Semana» para ver los próximos 7 días."),
        Slide("star_rate", "Tus evaluaciones",
              "En Evaluaciones verás las estrellas y los comentarios de tus fotos. "
              "Un número rojo en la pestaña avisa que hay algo nuevo."),
        _SHOPPING,
        _MENU,
    ],
    ROLE_MANAGER: [
        Slide("home", _WELCOME,
              "Aquí revisas el trabajo de la casa y organizas las tareas y las compras. "
              "Desliza para ver cómo funciona."),
        Slide("fact_check", "Revisa las fotos",
              "Cada día llegan 2 fotos de tareas terminadas. En Revisión, califícalas de 1 "
              "a 5 estrellas y comenta si algo faltó. ‹ › cambia de día."),
        Slide("search", "Tus inspecciones",
              "También te tocan 2 inspecciones al día: revisa la tarea en persona, toma una "
              "foto y califícala. Nadie sabe cuáles son hasta que las calificas."),
        _ADD_TASKS,
        Slide("insights", "Estadísticas y días libres",
              "Desde tu menú: Estadísticas muestra cómo va el trabajo y en Días libres "
              "marcas los días que la ama de llaves no trabaja."),
        _SHOPPING,
        _MENU,
    ],
    ROLE_ADMIN: [
        Slide("home", _WELCOME,
              "Aquí ves todo lo de la casa: tareas, revisiones, compras y cuentas. "
              "Desliza para ver cómo funciona."),
        _ADD_TASKS,
        Slide("fact_check", "Revisión",
              "Ves las fotos de cada día y cómo las calificó el supervisor. Si una revisión "
              "pendiente sobra, bórrala con el ícono de la basura."),
        Slide("group", "Usuarios",
              "Crea las cuentas del supervisor y de la ama de llaves. Desde el menú ⋮ de "
              "cada cuenta cambias su contraseña o la desactivas."),
        _SHOPPING,
        _MENU,
    ],
}


# ---------- Opening them ----------

def show_on_arrival(user: dict) -> None:
    """On every page: the guide the first time, or the news when there are new entries."""
    if not user.get("id"):
        return
    if user.get("news_seen") is None:
        open_guide(user, first_time=True)
    elif changelog.unseen(user["role"], user["news_seen"]):
        open_news(user)


def _seen_on_close(dialog: ui.dialog, user_id: int) -> None:
    """When the dialog closes (any way), remember it's seen and remove it from the page."""
    def handle(e):
        if not e.value:
            with get_db() as db:
                mark_news_seen(db, user_id, changelog.latest_id())
    dialog.on_value_change(handle)
    # 'hide' comes after the closing animation
    dialog.on("hide", lambda: dialog.delete())


def open_guide(user: dict, first_time: bool = False) -> None:
    """The guide's slides for this person's role."""
    slides = SLIDES.get(user.get("role"), SLIDES[ROLE_HOUSEKEEPER])
    last = str(len(slides) - 1)

    with ui.dialog(value=True) as dialog, ui.card().classes("w-full max-w-sm p-0 gap-0 hogar-guide"):
        with ui.carousel(animated=True, navigation=True).props(
            "swipeable control-color=primary height=340px "
            "transition-prev=slide-right transition-next=slide-left"
        ).classes("w-full bg-transparent") as carousel:
            for i, slide in enumerate(slides):
                title = slide.title
                if title == _WELCOME:
                    title = f"¡Hola, {user.get('name', '')}!"
                with ui.carousel_slide(name=str(i)).classes(
                    "column no-wrap items-center justify-center text-center gap-3 px-6 pb-10"
                ):
                    with ui.element("div").classes("hogar-guide__icon"):
                        ui.icon(slide.icon, size="44px")
                    ui.label(title).classes("text-xl font-bold")
                    ui.label(slide.text).classes("text-base text-muted")

        with ui.row().classes("w-full justify-between items-center px-4 pb-4 no-wrap"):
            skip = ui.button("Saltar", on_click=dialog.close).props("flat color=subtle")
            next_button = ui.button("Siguiente", on_click=lambda: (
                dialog.close() if carousel.value == last else carousel.next()
            )).classes("px-6")

    def follow(e):
        at_end = e.value == last
        next_button.set_text(("Empezar" if first_time else "Listo") if at_end else "Siguiente")
        # hidden but keeping its place, so "Siguiente" doesn't jump
        if at_end:
            skip.classes(add="invisible")
        else:
            skip.classes(remove="invisible")
    carousel.on_value_change(follow)

    _seen_on_close(dialog, user["id"])


def open_news(user: dict) -> None:
    """The changelog entries for this person's role, newest first; the unseen ones marked."""
    entries = changelog.entries_for(user.get("role"))
    seen = user.get("news_seen") or 0

    with ui.dialog(value=True) as dialog, ui.card().classes("w-full max-w-sm p-0 gap-0"):
        with ui.row().classes("w-full items-center gap-2 px-5 pt-5 pb-3 no-wrap"):
            ui.icon("campaign", size="26px").classes("text-primary")
            ui.label("Novedades").classes("text-xl font-bold")

        with ui.column().classes("w-full gap-4 px-5 pb-2 overflow-y-auto").style("max-height: 60vh"):
            if not entries:
                ui.label("Todavía no hay novedades.").classes("text-muted")
            for entry in entries:
                with ui.row().classes("w-full gap-3 no-wrap items-start hogar-news__entry"):
                    with ui.element("div").classes("hogar-news__icon"):
                        ui.icon(entry.icon, size="22px")
                    with ui.column().classes("gap-0.5 min-w-0"):
                        with ui.row().classes("items-center gap-2"):
                            ui.label(entry.title).classes("font-semibold")
                            if entry.id > seen:
                                pill("Nuevo", "info")
                        ui.label(_short_date(entry.day)).classes("text-xs text-muted")
                        ui.label(entry.text).classes("text-sm mt-1")

        with ui.row().classes("w-full justify-end px-4 py-4"):
            ui.button("Entendido", on_click=dialog.close).classes("px-6")

    _seen_on_close(dialog, user["id"])


def _short_date(day) -> str:
    """'8 dic 2026'"""
    return f"{day.day} {MONTH_NAMES[day.month - 1]} {day.year}"
