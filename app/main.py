"""
Application entry point.

Run with:
    uv run python -m app.main

Then visit http://localhost:8080 in a browser (or the port set by
APP_PORT in .env).
"""
import logging
import os
from datetime import datetime

from fastapi.responses import FileResponse, Response
from nicegui import ui, run, app as nicegui_app

from app.database import get_db, init_db
from app import auth, pwa, theme, tours
from app.backup import nightly_backup
from app.services import push_service
from app.services.task_service import LOCAL_TZ
from app.models import ROLE_ADMIN, ROLE_MANAGER, ROLE_HOUSEKEEPER, TaskCheck
from app.services.check_service import KIND_PHOTO, purge_stale_checks
from app.services.photo_service import photo_file
from app.pages import (
    login_page, tasks_page, add_task_page, groceries_page,
    review_page, feedback_page, users_page, manage_tasks_page, days_off_page, stats_page, help_page,
    health_page, vitals_page, shifts_page, invite_page,
)


def _page_user(*roles: str) -> dict | None:
    """
    The logged-in user, if their role may open this page (any role when
    `roles` is empty). Otherwise redirect — to /login, or to the user's
    own home page — and return None.

    Every page checks this, and the bottom nav (NAV_BY_ROLE in
    ui_helpers.py) only links to pages the role may open.
    """
    user = auth.current_user()
    if user is None:
        auth.logout()  # forget a deleted or deactivated account
        ui.navigate.to("/login")
        return None
    if roles and user["role"] not in roles:
        ui.navigate.to(auth.home_page(user["role"]))
        return None
    return user


# ---------- Routes ----------

@ui.page("/")
def index():
    """Root — redirect to the user's home page (or /login if not signed in)."""
    user = auth.current_user()
    if user:
        ui.navigate.to(auth.home_page(user["role"]))
    else:
        ui.navigate.to("/login")


@ui.page("/login")
def login():
    user = auth.current_user()
    if user:
        ui.navigate.to(auth.home_page(user["role"]))
        return
    login_page.render()


@ui.page("/invite/{token}")
def invite(token: str):
    """Create your own account with a link an admin sent: the only page besides /login open to anyone."""
    invite_page.render(token)


@ui.page("/tasks")
def tasks():
    user = _page_user()
    if user:
        tasks_page.render(user)


@ui.page("/tasks/new")
def new_task(back: str | None = None):
    user = _page_user(ROLE_ADMIN, ROLE_MANAGER)
    if user:
        add_task_page.render(back=back, user=user)


@ui.page("/tasks/all")
def all_tasks():
    user = _page_user(ROLE_ADMIN, ROLE_MANAGER)
    if user:
        manage_tasks_page.render(user)


@ui.page("/tasks/{task_id}/edit")
def edit_task(task_id: int):
    user = _page_user(ROLE_ADMIN, ROLE_MANAGER)
    if user:
        add_task_page.render(task_id=task_id, user=user)


@ui.page("/stats")
def stats():
    user = _page_user(ROLE_ADMIN, ROLE_MANAGER)
    if user:
        stats_page.render(user)


@ui.page("/days-off")
def days_off():
    user = _page_user(ROLE_ADMIN, ROLE_MANAGER)
    if user:
        days_off_page.render(user)


@ui.page("/shifts")
def shifts(week: str | None = None):
    """The housekeeper's entries and exits: their own, or everyone's for admins and managers."""
    user = _page_user(ROLE_ADMIN, ROLE_MANAGER, ROLE_HOUSEKEEPER)
    if user:
        shifts_page.render(user, week)


@ui.page("/groceries")
def groceries():
    user = _page_user()
    if user:
        groceries_page.render(user)


@ui.page("/review")
def review(day: str | None = None):
    user = _page_user(ROLE_ADMIN, ROLE_MANAGER)
    if user:
        review_page.render(user, day)


@ui.page("/feedback")
def feedback():
    user = _page_user(ROLE_HOUSEKEEPER)
    if user:
        feedback_page.render(user)


@ui.page("/health")
def health(view: str | None = None):
    """view: which half opens first, "medical" (the default) or "supplement"."""
    user = _page_user()  # everyone: each person's own, and what the others share
    if user:
        health_page.render(user, view)


@ui.page("/health/vitals")
def vitals(person: int | None = None, kind: str | None = None):
    """One person's vital signs with their chart: your own, or (?person=<id>) of someone in your care."""
    user = _page_user()
    if user:
        vitals_page.render(user, person, kind)


@ui.page("/users")
def users():
    user = _page_user(ROLE_ADMIN)
    if user:
        users_page.render(user)


@ui.page("/help")
def how_to_use(tour: str | None = None):
    """'Cómo usar la app': the guided tours. ?tour=<key> starts one (links from the news)."""
    user = _page_user()
    if user:
        help_page.render(user, start=tour)


@nicegui_app.get("/photos/{check_id}", include_in_schema=False)
async def task_photo(check_id: int):
    """
    A check's photo. Photos of the house are private: only admins, managers
    and the housekeeper get them (family members have no photo checks), and
    the housekeeper can't see an inspection before it's rated.
    """
    user = auth.current_user()
    if user is None:
        return Response(status_code=401)
    with get_db() as db:
        check = db.get(TaskCheck, check_id)
        visible = check is not None and check.photo_path and (
            user["role"] in (ROLE_ADMIN, ROLE_MANAGER)
            or (user["role"] == ROLE_HOUSEKEEPER
                and (check.kind == KIND_PHOTO or check.rating is not None))
        )
        path = photo_file(check.photo_path) if visible else None
    if path is None:
        return Response(status_code=404)
    # The URL changes with every new photo (see ui_helpers.photo_url),
    # so the browser can keep it for a week.
    return FileResponse(path, media_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=604800"})


# ---------- Bootstrap ----------
# (.env is already loaded when app.database is imported above.)

# Print the app's own log messages (e.g. one line per photo identification,
# with its reference code) to the console, journalctl or `docker compose logs`.
# Libraries keep the default level (warnings and errors only).
logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("household").setLevel(logging.INFO)
# One line per database migration applied at startup ("Running upgrade 0001 -> 0002"),
# without Alembic's other start-up chatter.
migration_log = logging.getLogger("alembic.runtime.migration")
migration_log.setLevel(logging.INFO)
migration_log.addFilter(lambda record: record.getMessage().startswith("Running upgrade"))

init_db()  # Create the tables, or apply new migrations (app/migrations/)
pwa.setup()  # Installable app: manifest, service worker, install banner
theme.setup()  # Colors, font, rounded cards and buttons (app/theme.py)
tours.setup()  # The guided tour's script on every page (app/tours.py)

# Delete the checks nobody rated in time, with their photos: once at start-up,
# then every hour (see PENDING_KEEP_DAYS in app/services/check_service.py).
nicegui_app.timer(3600, lambda: run.io_bound(purge_stale_checks))

# Nightly backup of the database and photos (see app/backup.py): checked every
# hour, so a server that was off at BACKUP_HOUR catches up when it starts.
nicegui_app.timer(3600, lambda: run.io_bound(nightly_backup))


def morning_reminder() -> None:
    """The housekeepers' morning notification (see app/services/push_service.py)."""
    try:
        push_service.morning_reminder(datetime.now(LOCAL_TZ))
    except Exception:
        logging.getLogger("household.push").exception("Morning reminder failed")


# Checked every 5 minutes; it goes out once a day after PUSH_REMINDER_HOUR.
nicegui_app.timer(300, lambda: run.io_bound(morning_reminder))


def dose_reminders() -> None:
    """Remind each person of their medicine at each dose time (see push_service.dose_reminders)."""
    try:
        push_service.dose_reminders(datetime.now(LOCAL_TZ))
    except Exception:
        logging.getLogger("household.push").exception("Dose reminders failed")


nicegui_app.timer(60, lambda: run.io_bound(dose_reminders))


def missed_dose_alerts() -> None:
    """Tell caregivers about doses not marked in time (see push_service.missed_dose_alerts)."""
    try:
        push_service.missed_dose_alerts(datetime.now(LOCAL_TZ))
    except Exception:
        logging.getLogger("household.push").exception("Missed dose alerts failed")


nicegui_app.timer(60, lambda: run.io_bound(missed_dose_alerts))


def low_stock_reminders() -> None:
    """Tell each person which medicines are running out (see push_service.low_stock_reminders)."""
    try:
        push_service.low_stock_reminders(datetime.now(LOCAL_TZ))
    except Exception:
        logging.getLogger("household.push").exception("Low stock reminders failed")


nicegui_app.timer(300, lambda: run.io_bound(low_stock_reminders))

# `storage_secret` is required for app.storage.user. In production set via env var.
STORAGE_SECRET = os.environ.get("STORAGE_SECRET", "dev-secret-change-me")

# Address and port the web app listens on. Set them in .env to change them
# outside Docker: APP_HOST=127.0.0.1 accepts only connections from this machine
# (e.g. a reverse proxy like Caddy). Docker always uses 0.0.0.0:8080 inside the
# container; its host port is in docker-compose.yml.
APP_HOST = os.environ.get("APP_HOST") or "0.0.0.0"
APP_PORT = int(os.environ.get("APP_PORT") or 8080)

ui.run(
    host=APP_HOST,
    port=APP_PORT,
    title="Household",
    favicon="🏠",
    language="es",  # Quasar's own texts (calendar months, ...) and <html lang>
    dark=None,  # follow the phone's light/dark setting (each page applies the saved choice)
    storage_secret=STORAGE_SECRET,
    show=False,  # don't auto-open browser; mobile testing wants a URL
    reload=False,  # set True for dev auto-reload (slower in containers)
)