"""
Shared UI helpers.

Every page calls `mobile_layout()` to wrap itself in the standard
mobile shell (header on top, content in the middle, nav on bottom).
The look itself (colors, rounded cards, ...) is in theme.py and
static/theme.css.
"""
import logging
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Callable

from nicegui import app, context, ui
from app import auth, theme
from app.live import LiveView
from app.database import get_db
from app.household_scope import ALL_HOUSEHOLDS
from app.models import ROLE_ADMIN, ROLE_FAMILY, ROLE_MANAGER, ROLE_HOUSEKEEPER, ROLE_LABELS
from app.services.task_service import LOCAL_TZ, MONTH_SHORT as MONTH_NAMES, WEEKDAY_NAMES
from app.services.check_service import (
    local_today,
    pending_review_count,
    unseen_feedback_count,
)
from app.services.photo_service import PhotoError

log = logging.getLogger("household.photo")

# Maximum content width — keeps things readable on tablets/desktop too
MAX_WIDTH = "max-w-md"  # ~448px — typical phone width

# Bottom navigation: tab key → (icon, label, page)
NAV_ITEMS = {
    "tasks": ("checklist", "Tareas", "/tasks"),
    "groceries": ("shopping_cart", "Compras", "/groceries"),
    "review": ("fact_check", "Revisión", "/review"),
    "feedback": ("star_rate", "Evaluaciones", "/feedback"),
    "health": ("medical_services", "Salud", "/health"),
    "users": ("group", "Usuarios", "/users"),
}

# Which tabs each role sees, in order. Must match the page guards in main.py.
NAV_BY_ROLE = {
    ROLE_ADMIN: ["tasks", "review", "groceries", "health", "users"],
    ROLE_MANAGER: ["review", "tasks", "groceries", "health"],
    ROLE_HOUSEKEEPER: ["tasks", "groceries", "feedback", "health"],
    ROLE_FAMILY: ["tasks", "groceries", "health"],
}

# Largest photo the browser will upload (phone photos are usually 2-8 MB).
MAX_PHOTO_BYTES = 15_000_000


@contextmanager
def mobile_layout(
    title: str,
    active_tab: str = "tasks",
    subtitle: str = "",
    back: str | None = None,
    user: dict | None = None,
):
    """
    Context manager that renders the standard mobile shell.

    Usage:
        with mobile_layout("My Page", active_tab="tasks", user=user):
            ui.label("This goes in the body")

    active_tab: a key of NAV_ITEMS — highlights the corresponding nav item.
    The nav shows the tabs of the logged-in user's role (NAV_BY_ROLE).
    subtitle: optional small line under the title (e.g. today's date).
    back: optional page that a ← button before the title goes back to.
    user: already-loaded user dict from _page_user(), avoiding a duplicate DB lookup.
    """
    user = user if user is not None else (auth.current_user() or {})
    role = user.get("role", ROLE_HOUSEKEEPER)

    dark = theme.apply_theme()
    ui.query(".nicegui-content").classes("p-0 gap-0")

    # --- Top bar: page title, and the user's avatar with the account menu ---
    with ui.header().classes("hogar-header items-center justify-between px-4 no-wrap"):
        with ui.row().classes("items-center gap-1 no-wrap min-w-0"):
            if back:
                ui.button(icon="arrow_back", on_click=lambda: ui.navigate.to(back)).props(
                    "flat round dense color=subtle aria-label='Volver'"
                ).classes("-ml-2")
            with ui.column().classes("gap-0 min-w-0"):
                ui.label(title).classes("text-xl font-bold leading-tight truncate")
                if subtitle:
                    ui.label(subtitle).classes("text-xs text-muted")
        _account_menu(user, dark)

    # --- Body ---
    with ui.column().classes(f"w-full {MAX_WIDTH} mx-auto p-4 gap-3 pb-28"):
        yield  # caller's content goes here

    # --- Bottom navigation ---
    has_badges = role in (ROLE_HOUSEKEEPER, ROLE_MANAGER)
    last_badges: dict[str, int] = {}
    with ui.footer().classes("hogar-nav p-0"):
        @ui.refreshable
        def nav():
            nonlocal last_badges
            last_badges = _nav_badges(role)
            with ui.row().classes(f"w-full {MAX_WIDTH} mx-auto items-stretch gap-0 no-wrap"):
                for key in NAV_BY_ROLE.get(role, []):
                    icon, label, target = NAV_ITEMS[key]
                    _nav_button(icon, label, target, key == active_tab, last_badges.get(key, 0))

        nav()
        if has_badges:
            # The counters follow what others do (a new photo to review, a new rating)
            nav_live = LiveView(lambda: _nav_badges(role), nav.refresh, initial=last_badges)
            app.storage.client["refresh_nav"] = nav_live.refresh
        else:
            app.storage.client["refresh_nav"] = None

    # The guide the first time, then the news when there are new entries
    from app import onboarding  # here, not at the top: onboarding uses this module
    onboarding.show_on_arrival(user)


def refresh_nav():
    """Update the counters on the bottom nav, e.g. after a review is saved."""
    refresh = app.storage.client.get("refresh_nav")
    if refresh is not None:
        refresh()


def _account_menu(user: dict, dark: ui.dark_mode):
    """
    The user's avatar; tapping it opens a menu with their name, role and
    "Cerrar sesión". Logging out takes two taps, so it can't happen by accident.
    """
    name = user.get("name") or "?"
    with tour_target(ui.button().props("flat round dense aria-label='Cuenta'"), "avatar"):
        with ui.avatar(color=user.get("avatar_color") or "blue", size="36px"):
            ui.label(name[:1].upper()).classes("text-white text-base font-semibold")
        menu = ui.menu().props("anchor='bottom right' self='top right'").classes("rounded-xl")
        with tour_target(menu, "account-menu"):
            with ui.column().classes("gap-0 px-4 pt-3 pb-2"):
                ui.label(name).classes("font-semibold")
                ui.label(ROLE_LABELS.get(user.get("role"), "")).classes("text-xs text-muted")
            ui.separator()
            if user.get("id"):
                _notifications_item(user["id"])
                _theme_item(dark)
                ui.separator()
                _help_items(user)
                ui.separator()
            if user.get("role") in (ROLE_ADMIN, ROLE_MANAGER):
                _menu_link("insights", "Estadísticas", "/stats")
                _menu_link("checklist", "Todas las tareas", "/tasks/all")
                _menu_link("beach_access", "Días libres", "/days-off")
                _menu_link("schedule", "Entradas y salidas", "/shifts")
                ui.separator()
            elif user.get("role") == ROLE_HOUSEKEEPER:
                _menu_link("schedule", "Mis horas", "/shifts")
                ui.separator()
            with ui.menu_item(on_click=_handle_logout).classes("gap-3 text-negative"):
                ui.icon("logout", size="20px")
                ui.label("Cerrar sesión")


# Runs in the phone at the moment of the tap (iPhones only ask for permission
# then): asks permission, subscribes this phone (or unsubscribes it, if it was
# on) and sends the result to _handle_notifications.
PUSH_TOGGLE_JS = """
async () => {
  const fail = (error) => emit({error});
  const ios = /iphone|ipad|ipod/i.test(navigator.userAgent) ||
              (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  if (!('serviceWorker' in navigator) || !('PushManager' in window) || !('Notification' in window)) {
    return fail(ios ? 'ios-not-installed' : 'unsupported');
  }
  try {
    if (window.__hogarPushOn) {  // it's on: turn it off
      const registration = await navigator.serviceWorker.ready;
      const subscription = await registration.pushManager.getSubscription();
      if (subscription) {
        await subscription.unsubscribe();
        return emit({off: subscription.endpoint});
      }
    }
    // Asking must be the first thing after the tap: Safari refuses it later
    if ((await Notification.requestPermission()) !== 'granted') return fail('denied');
    const registration = await navigator.serviceWorker.ready;
    let subscription = await registration.pushManager.getSubscription();
    if (!subscription) {
      const key = window.__hogarPushKey;
      const raw = atob(key.replace(/-/g, '+').replace(/_/g, '/') + '='.repeat((4 - key.length % 4) % 4));
      subscription = await registration.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: Uint8Array.from(raw, (c) => c.charCodeAt(0)),
      });
    }
    emit({subscription: subscription.toJSON(), userAgent: navigator.userAgent});
  } catch (e) {
    fail(String((e && e.message) || e));
  }
}
"""

# This phone's subscription address, or null (asked on every page load).
PUSH_ENDPOINT_JS = """
return await (async () => {
  if (!('serviceWorker' in navigator) || !('PushManager' in window)) return null;
  const registration = await navigator.serviceWorker.getRegistration();
  const subscription = registration && await registration.pushManager.getSubscription();
  return subscription ? subscription.endpoint : null;
})();
"""

PUSH_ERRORS = {
    "ios-not-installed": "En iPhone, primero instala la app: Compartir → «Agregar a inicio», y ábrela desde ahí",
    "unsupported": "Este navegador no puede recibir notificaciones",
    "denied": "Las notificaciones están bloqueadas. Permítelas en los ajustes del navegador para este sitio",
}


def _notifications_item(user_id: int):
    """'Activar notificaciones' / 'Notificaciones: activadas' for this phone (see push_service)."""
    from app.services import push_service

    item = ui.menu_item().classes("gap-3")
    with item:
        icon = ui.icon("notifications_none", size="20px").classes("text-muted")
        label = ui.label("Activar notificaciones")

    def show(on: bool):
        icon.set_name("notifications_active" if on else "notifications_none")
        label.set_text("Notificaciones: activadas" if on else "Activar notificaciones")
        ui.run_javascript(f"window.__hogarPushOn = {'true' if on else 'false'}")

    def handle(e):
        result = e.args if isinstance(e.args, dict) else {}
        if result.get("error"):
            error = result["error"]
            show_error(PUSH_ERRORS.get(error, f"No se pudieron activar las notificaciones ({error})"))
            return
        with get_db() as db:
            if result.get("off"):
                push_service.remove_subscription(db, result["off"])
            elif result.get("subscription"):
                try:
                    push_service.save_subscription(db, user_id, result["subscription"],
                                                   result.get("userAgent", ""))
                except ValueError as err:
                    show_error(str(err))
                    return
        if result.get("off"):
            show(False)
            ui.notify("Notificaciones desactivadas en este teléfono", type="info", position="top")
        else:
            show(True)
            ui.notify("Notificaciones activadas", type="positive", position="top")
            push_service.notify([user_id], "Notificaciones activadas", "Así te avisará Hogar.", "/")

    item.on("click", handle, js_handler=PUSH_TOGGLE_JS)

    async def check():
        ui.run_javascript(f"window.__hogarPushKey = '{push_service.public_key()}'")
        try:
            endpoint = await ui.run_javascript(PUSH_ENDPOINT_JS, timeout=5)
        except TimeoutError:
            return
        if endpoint:
            with get_db() as db:
                show(push_service.is_subscribed(db, user_id, endpoint))

    ui.timer(0, check, once=True)


def _theme_item(dark: ui.dark_mode):
    """Automático → Claro → Oscuro, one tap at a time; remembered by this browser."""
    item = ui.menu_item(auto_close=False).classes("gap-3")
    with item:
        icon = ui.icon("", size="20px").classes("text-muted")
        label = ui.label()

    def show():
        text, icon_name, _ = theme.THEMES[theme.saved_theme()]
        label.set_text(text)
        icon.set_name(icon_name)

    def cycle():
        keys = list(theme.THEMES)
        choice = keys[(keys.index(theme.saved_theme()) + 1) % len(keys)]
        app.storage.user["theme"] = choice
        dark.set_value(theme.THEMES[choice][2])
        show()

    item.on("click", cycle)
    show()


def _help_items(user: dict):
    """'Cómo usar la app' (the guided tours, /help) and 'Novedades' (app/onboarding.py)."""
    from app import onboarding

    _menu_link("help_outline", "Cómo usar la app", "/help")
    # Read again on tap: what they've seen may have changed since the page opened
    with ui.menu_item(on_click=lambda: onboarding.open_news(auth.current_user() or user)).classes("gap-3"):
        ui.icon("campaign", size="20px").classes("text-muted")
        ui.label("Novedades")


def _menu_link(icon: str, label: str, target: str):
    """An item of the account menu that opens a page."""
    with ui.menu_item(on_click=lambda: ui.navigate.to(target)).classes("gap-3"):
        ui.icon(icon, size="20px").classes("text-muted")
        ui.label(label)


def _nav_badges(role: str) -> dict[str, int]:
    """Counters on the nav: what waits on this user."""
    if role == ROLE_HOUSEKEEPER:
        with get_db() as db:
            return {"feedback": unseen_feedback_count(db)}
    if role == ROLE_MANAGER:
        with get_db() as db:
            return {"review": pending_review_count(db, local_today())}
    return {}


def _nav_button(icon: str, label: str, target: str, is_active: bool, badge: int = 0):
    """
    One bottom-nav item: a plain link, so the browser starts loading the
    page on tap. The current tab gets a tinted pill behind its icon.
    """
    link = ui.element("a").props(f'href="{target}" data-tour="nav-{target.strip("/")}"').classes(
        "hogar-nav__item" + (" hogar-nav__item--active" if is_active else "")
    )
    if is_active:
        link.props('aria-current="page"')
    with link:
        with ui.element("div").classes("hogar-nav__icon"):
            ui.icon(icon, size="24px")
            if badge:
                # A sibling of the icon, not a child: inside the icon the
                # number would be drawn with the icon font and not show.
                ui.label(str(badge)).classes("hogar-nav__badge")
        ui.label(label)


async def _handle_logout():
    """
    Log out, and stop this phone's notifications: they'd keep showing the
    person's medicines to whoever has it. (They can turn them on again after
    logging in.)
    """
    from app.services import push_service

    auth.logout()
    try:
        endpoint = await ui.run_javascript(PUSH_ENDPOINT_JS, timeout=3)
    except TimeoutError:
        endpoint = None  # the phone didn't answer: don't keep the person waiting
    if endpoint:
        with get_db(ALL_HOUSEHOLDS) as db:  # nobody is logged in any more
            push_service.remove_subscription(db, endpoint)
    ui.navigate.to("/login")


def show_error(msg: str):
    ui.notify(msg, type="negative", position="top")


def show_success(msg: str):
    ui.notify(msg, type="positive", position="top")


def undo_snackbar(message: str, on_undo: Callable[[], None], seconds: float = 6,
                  action: str = "Deshacer") -> None:
    """
    A dark bar above the bottom nav with a "Deshacer" button, shown for a few
    seconds after an action that's easy to do by mistake (completing a task,
    marking an item as bought). A new one replaces the previous one.
    `action` changes the button's label (e.g. "Cambiar").

    It's added to the page layout, not to the current container, so it
    survives the page content being refreshed.
    """
    previous = app.storage.client.get("snackbar")
    if previous is not None and not previous.is_deleted:
        previous.delete()

    with context.client.layout:
        with ui.element("div").classes("hogar-snackbar").props('role="status"') as bar:
            ui.label(message).classes("flex-1 min-w-0")

            def undo():
                bar.delete()
                on_undo()

            ui.button(action, on_click=undo).props("flat dense color=amber-4 padding='6px 12px'")

        def hide():
            if not bar.is_deleted:
                bar.delete()

        ui.timer(seconds, hide, once=True)
    app.storage.client["snackbar"] = bar


# ---------- Building blocks ----------

def tour_target(element, key: str):
    """
    Mark an element for the guided tour (app/tours.py names it by `key`).
    Where several elements share a key, the tour lights up the first one.
    """
    return element.props(f'data-tour="{key}"')


def section_title(text: str, count: int | None = None):
    """An uppercase title above a group of cards, with an optional count. Returns it."""
    if count is None:
        return ui.label(text).classes("hogar-section")
    with ui.element("div").classes("hogar-section") as title:
        ui.label(text)
        ui.label(str(count)).classes("font-medium normal-case")
    return title


def pill(text: str, tone: str = "neutral", icon: str | None = None):
    """
    A small rounded label. tone: neutral, info, success, warning or danger
    (colors in theme.css).
    """
    if not icon:
        ui.label(text).classes(f"pill pill-{tone}")
        return
    with ui.element("span").classes(f"pill pill-{tone}"):
        ui.icon(icon, size="14px")
        ui.label(text)


def empty_state(icon: str, title: str, subtitle: str = "", color: str = "text-gray-300"):
    """A friendly placeholder card for a list with nothing in it."""
    with ui.card().classes("w-full p-6 items-center gap-1"):
        ui.icon(icon, size="48px").classes(f"{color} mb-1")
        ui.label(title).classes("font-medium text-center")
        if subtitle:
            ui.label(subtitle).classes("text-sm text-muted text-center")


def check_circle_button(on_click: Callable[[], None], *, label: str = "Marcar como hecha"):
    """The empty circle you tap to tick something off."""
    return (
        ui.button(icon="radio_button_unchecked", on_click=on_click)
        .props("flat round color=primary size=lg padding='6px'")
        .props(f'aria-label="{label}"')
    )


# ---------- Dates and times ----------

def format_day(d: date) -> str:
    """'lunes 12 oct' — a short Spanish date label."""
    return f"{WEEKDAY_NAMES[d.weekday()]} {d.day} {MONTH_NAMES[d.month - 1]}"


def local_time(utc_naive: datetime) -> str:
    """'14:05' — a DB timestamp (UTC-naive) as local time."""
    return utc_naive.replace(tzinfo=timezone.utc).astimezone(LOCAL_TZ).strftime("%H:%M")


# ---------- Photos ----------

def photo_url(check_id: int, photo_path: str) -> str:
    """
    URL of a check's photo (served by the /photos route in main.py).
    The file name changes with every new photo, so `?v=` stops the browser
    from showing an old cached one.
    """
    return f"/photos/{check_id}?v={Path(photo_path).stem}"


def photo_view(url: str, classes: str = "w-full h-48 rounded-xl"):
    """A photo that opens full screen when tapped."""
    def open_fullscreen():
        with ui.dialog(value=True).props("maximized") as dialog:
            with ui.element("div").classes("w-full h-full bg-black flex items-center justify-center").on(
                "click", dialog.close
            ):
                ui.image(url).props("fit=contain").classes("w-full h-full")
        dialog.on("hide", dialog.delete)

    ui.image(url).props("fit=cover").classes(f"{classes} cursor-pointer").on("click", open_fullscreen)


def stars(rating: float, size: str = "sm"):
    """Read-only star rating; averages are shown to the nearest half star."""
    star_rating(value=round(rating * 2) / 2, size=size).props("readonly")


def star_rating(value: float = 0, size: str = "sm") -> ui.rating:
    """1-5 stars; empty stars are outlined so it's clear which ones are selected."""
    return ui.rating(value=value, max=5, icon="star_border", icon_selected="star",
                     icon_half="star_half", color="amber", size=size)


def require_role(*roles: str) -> dict | None:
    """
    Re-check that the acting user is still logged in (and has one of `roles`,
    if given) before a mutating action; otherwise redirect to /login and return None.
    """
    user = auth.current_user()
    if user is None or (roles and user["role"] not in roles):
        ui.navigate.to("/login")
        return None
    return user


def save_change(change, message: str, dialog, refresh) -> None:
    """Run `change(db, user_id)` for the logged-in person, then close the dialog (if any) and refresh; show what went wrong."""
    current = require_role()
    if current is None:
        return
    try:
        with get_db() as db:
            change(db, current["id"])
    except ValueError as e:
        show_error(str(e))
        return
    if dialog is not None:
        dialog.close()
    show_success(message)
    refresh()


def confirm_dialog(
    title: str,
    body: str,
    confirm_label: str,
    on_confirm: Callable[[], None],
    *,
    confirm_color: str = "negative",
) -> None:
    """Open a two-button confirmation dialog ('Cancelar' + action) and run `on_confirm` on accept."""
    with ui.dialog() as dialog, ui.card().classes("w-80 p-5 gap-3"):
        ui.label(title).classes("text-base font-semibold")
        ui.label(body).classes("text-sm text-muted")
        with ui.row().classes("w-full gap-2 mt-1"):
            ui.button("Cancelar", on_click=dialog.close).classes("flex-1").props("outline color=subtle")

            def confirm():
                dialog.close()
                on_confirm()

            ui.button(confirm_label, on_click=confirm).classes("flex-1").props(f"color={confirm_color}")
    dialog.on("hide", dialog.delete)
    dialog.open()


def camera_trigger_js(upload_id: int) -> str:
    """Browser JS handler that opens the phone's rear camera via a hidden ui.upload."""
    return f"""() => {{
        const up = document.getElementById('c{upload_id}');
        const input = up && up.querySelector('input[type=file]');
        if (input) {{
            input.setAttribute('accept', 'image/*');
            input.setAttribute('capture', 'environment');
            input.click();
        }}
    }}"""


def camera_button(label: str, on_photo, *, icon: str = "photo_camera",
                  props: str = "color=primary") -> ui.button:
    """
    A button that opens the phone's rear camera. The photo is uploaded and
    passed to `await on_photo(image_bytes)`.

    Same technique as "Identificar con foto" on the groceries page: a hidden
    ui.upload whose file input gets capture="environment", clicked from the
    browser directly (a file dialog only opens from a real tap). Desktop
    browsers ignore `capture` and show a file picker instead.

    `on_photo` may raise ValueError (or PhotoError) with a message for the
    user; any other error is logged and shown as an unexpected error.
    """
    progress = {"notification": None}

    def hide_progress():
        if progress["notification"] is not None:
            progress["notification"].dismiss()
            progress["notification"] = None

    def show_progress(message: str):
        hide_progress()
        progress["notification"] = ui.notification(message, spinner=True, timeout=None)

    async def handle_upload(e):
        show_progress("Guardando foto…")
        try:
            image_bytes = await e.file.read()
            upload.reset()
            await on_photo(image_bytes)
        except (ValueError, PhotoError) as err:
            if isinstance(err, PhotoError):
                log.warning("Unreadable task photo: %s", err.detail)
            show_error(str(err))
        except Exception as err:
            log.exception("Unexpected error while saving a task photo")
            show_error(f"Error inesperado al guardar la foto ({type(err).__name__})")
        finally:
            hide_progress()

    def handle_rejected():
        show_error(f"La foto no se pudo subir: debe ser una imagen de menos de "
                   f"{MAX_PHOTO_BYTES / 1e6:.0f} MB")
        upload.reset()

    def handle_failed():
        hide_progress()
        show_error("La foto no se pudo subir: revisa tu conexión e intenta de nuevo")
        upload.reset()

    upload = (
        ui.upload(
            auto_upload=True,
            max_files=1,
            max_file_size=MAX_PHOTO_BYTES,
            on_begin_upload=lambda: show_progress("Subiendo foto…"),
            on_upload=handle_upload,
            on_rejected=handle_rejected,
        )
        .props('accept="image/*"')
        .classes("hidden")
    )
    upload.on("failed", handle_failed)

    button = ui.button(label, icon=icon).props(props)
    button.on("click", js_handler=camera_trigger_js(upload.id))
    return button
