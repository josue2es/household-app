"""
Feedback page — the housekeeper reads the manager's ratings and comments.

Shows both kinds of checks once rated: her own proof photos and the
manager's inspections. Opening the page marks the new ones as seen, which
clears the badge on the "Evaluaciones" tab.
"""
from datetime import timedelta
from nicegui import ui

from app.database import get_db
from app.live import LiveView
from app.ui_helpers import (
    mobile_layout, photo_view, photo_url, stars, format_day, pill, empty_state, tour_target,
)
from app.services.check_service import (
    KIND_PHOTO,
    local_today,
    get_feedback,
    mark_feedback_seen,
    average_rating,
    feedback_fingerprint,
)

# How far back the list goes.
FEEDBACK_DAYS = 60

KIND_LABELS = {KIND_PHOTO: "Tu foto"}  # anything else is an inspection


def render(user: dict):
    with mobile_layout("Evaluaciones", active_tab="feedback", user=user):
        last_fp = {"value": ()}

        @ui.refreshable
        def content():
            last_fp["value"] = _build_page()

        content()

        def fingerprint():
            with get_db() as db:
                return feedback_fingerprint(db, local_today() - timedelta(days=FEEDBACK_DAYS))

        LiveView(fingerprint, content.refresh, initial=last_fp["value"])  # a new rating shows up on its own


def _build_page() -> tuple:
    today = local_today()
    with get_db() as db:
        avg, count = average_rating(db, today - timedelta(days=29))
        checks = get_feedback(db, today - timedelta(days=FEEDBACK_DAYS))
        fp = tuple(
            (c.id, c.rating, c.comment, c.reviewed_at)
            for c in sorted(checks, key=lambda c: c.id)
        )
        items = [
            {
                "id": c.id,
                "day": c.day,
                "kind": KIND_LABELS.get(c.kind, "Inspección"),
                "name": c.task.name,
                "rating": c.rating,
                "comment": c.comment or "",
                "reviewer": c.reviewed_by.name if c.reviewed_by else "",
                "photo_url": photo_url(c.id, c.photo_path) if c.photo_path else None,
                "is_new": c.seen_at is None,
            }
            for c in checks
        ]
        # Shown now with a "Nuevo" badge; seen from the next visit on.
        mark_feedback_seen(db, [item["id"] for item in items if item["is_new"]])

    if count:
        with tour_target(ui.card().classes("w-full p-5 items-center gap-1"), "feedback-average"):
            ui.label(f"{avg:.1f}").classes("text-5xl font-bold")
            stars(avg, size="md")
            ui.label(f"Promedio de {count} evaluaciones en los últimos 30 días").classes(
                "text-xs text-muted text-center"
            )
    else:
        empty_state("star_outline", "Aún no tienes evaluaciones",
                    "Aquí verás las estrellas y comentarios sobre tu trabajo.")

    for item in items:
        _render_feedback_card(item)
    return fp


def _render_feedback_card(item: dict):
    highlight = "hogar-highlight" if item["is_new"] else ""
    with tour_target(ui.card().classes(f"w-full p-4 gap-2 {highlight}"), "feedback-card"):
        with ui.row().classes("w-full items-center gap-2 no-wrap"):
            ui.label(format_day(item["day"]).capitalize()).classes("text-xs text-muted flex-1")
            pill(item["kind"])
            if item["is_new"]:
                pill("Nuevo", "info")
        ui.label(item["name"]).classes("font-medium")
        with ui.row().classes("items-center gap-2"):
            stars(item["rating"])
            ui.label(f"por {item['reviewer']}").classes("text-xs text-muted")
        if item["comment"]:
            with ui.row().classes("w-full items-start gap-2 no-wrap bg-amber-50 rounded-xl p-3"):
                ui.icon("chat", size="18px").classes("text-amber-700 mt-0.5")
                ui.label(item["comment"]).classes("text-sm text-gray-800 whitespace-pre-line")
        if item["photo_url"]:
            photo_view(item["photo_url"], classes="w-full h-40 rounded-xl")
