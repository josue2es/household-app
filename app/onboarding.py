"""
What opens by itself when a person arrives on a page: the guided tour, the
first time (app/tours.py), and then the news ("Novedades") whenever
app/changelog.py has entries they haven't seen. Both are also in the avatar
menu: "Cómo usar la app" (/help) and "Novedades".

What each person has seen is kept in the database (users.news_seen), not in
the phone, so it follows them to any phone and survives logging out.

mobile_layout() (app/ui_helpers.py) calls `show_on_arrival` on every page.
"""
from nicegui import ui

from app import changelog, tours
from app.database import get_db
from app.services.user_service import mark_news_seen
from app.ui_helpers import MONTH_NAMES, pill


# ---------- Opening them ----------

def show_on_arrival(user: dict) -> None:
    """On every page: the full tour the first time, or the news when there are new entries."""
    if not user.get("id"):
        return
    if user.get("news_seen") is None:
        # Marked seen now, not at the end: the tour goes through other pages,
        # and those mustn't start it again. Someone who has just been shown
        # the whole app doesn't need the older news either.
        with get_db() as db:
            mark_news_seen(db, user["id"], changelog.latest_id())
        tour = tours.full_tour(user)
        ui.timer(0.3, lambda: tours.start(tour), once=True)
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
                    with ui.element("div").classes("hogar-icon-badge"):
                        ui.icon(entry.icon, size="22px")
                    with ui.column().classes("gap-0.5 min-w-0"):
                        with ui.row().classes("items-center gap-2"):
                            ui.label(entry.title).classes("font-semibold")
                            if entry.id > seen:
                                pill("Nuevo", "info")
                        ui.label(_short_date(entry.day)).classes("text-xs text-muted")
                        ui.label(entry.text_for(user.get("role"))).classes("text-sm mt-1")
                        if entry.link:
                            label, url = entry.link
                            ui.button(label, icon="arrow_forward",
                                      on_click=lambda url=url: (dialog.close(), ui.navigate.to(url))).props(
                                "flat dense no-caps color=primary"
                            ).classes("-ml-2 mt-1")

        with ui.row().classes("w-full justify-end px-4 py-4"):
            ui.button("Entendido", on_click=dialog.close).classes("px-6")

    _seen_on_close(dialog, user["id"])


def _short_date(day) -> str:
    """'8 dic 2026'"""
    return f"{day.day} {MONTH_NAMES[day.month - 1]} {day.year}"
