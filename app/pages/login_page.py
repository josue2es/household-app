"""
Login page — tap your name, then type your password.

With several households on the server, each has its own link (/casa/<code>),
and the phone remembers which one it opened: nobody sees the names of another
family. Without one, the page asks for the code.

The phone remembers who logged in last (in the browser's localStorage)
and selects them the next time, so usually only the password is needed.
"""
import json
import math

from nicegui import ui
from app import auth, theme
from app.services.household_service import find_by_code, login_household
from app.ui_helpers import show_error

LAST_USER_KEY = "hogar-last-user"

TILE_CLASSES = "w-24 p-3 items-center gap-2 cursor-pointer select-none transition-all"
SELECTED_CLASSES = "hogar-highlight"  # see theme.css


def render():
    """Render the login page."""
    theme.apply_theme()
    household = login_household(auth.remembered_household())
    with ui.column().classes("w-full max-w-sm mx-auto px-4 pb-6 pt-14 gap-6"):
        # Branding
        with ui.column().classes("items-center w-full gap-1"):
            ui.image("/pwa/icon-192.png").classes("w-20 h-20 rounded-2xl shadow-md")
            ui.label("Hogar").classes("text-3xl font-bold mt-3")
            ui.label("¿Quién eres?" if household else "¿Cuál es tu casa?").classes("text-muted")

        if household is None:
            _ask_household()
            return
        users = auth.list_users(household.id)
        if not users:
            with ui.card().classes("w-full p-5"):
                ui.label("No se encontraron usuarios. Crea uno desde el CLI de administración.").classes(
                    "text-negative"
                )
            return

        selected = {"name": None}
        tiles: dict[str, ui.card] = {}
        address = auth.client_address(ui.context.client.request)  # for the wrong-password limit

        # --- One tile per person ---
        with ui.row().classes("w-full justify-center gap-3"):
            for _, name, color in users:
                with ui.card().classes(TILE_CLASSES).on("click", lambda n=name: select(n)) as tile:
                    with ui.avatar(color=color or "blue", size="56px"):
                        ui.label(name[:1].upper()).classes("text-white text-2xl font-semibold")
                    ui.label(name).classes("text-sm font-medium text-center w-full truncate")
                tile.props["data-user"] = name  # lets the script below find the tile
                tiles[name] = tile

        # --- Password, shown once someone is selected ---
        with ui.card().classes("w-full p-5 gap-3") as password_card:
            greeting = ui.label().classes("font-semibold")
            password_input = (
                ui.input(label="Contraseña", password=True, password_toggle_button=True)
                .classes("w-full")
                .props("outlined")
            )

            def attempt_login():
                name = selected["name"] or ""
                wait = auth.login_wait(name, address, household=household.id)
                if wait:
                    _show_locked(wait.total_seconds())
                    return
                user = auth.authenticate(name, password_input.value or "", household.id)
                if user:
                    auth.clear_failed_logins(name, address, household=household.id)
                    auth.login(user)
                    ui.navigate.to(auth.home_page(user["role"]))
                    return
                attempts_left = auth.record_failed_login(name, address, household=household.id)
                if attempts_left == 0:
                    _show_locked(auth.LOCKOUT.total_seconds())
                elif attempts_left <= 2:
                    show_error(f"Contraseña incorrecta. Te queda{'n' if attempts_left > 1 else ''} "
                               f"{attempts_left} intento{'s' if attempts_left > 1 else ''}.")
                else:
                    show_error("Contraseña incorrecta")
                password_input.value = ""
                password_input.run_method("focus")

            # Pressing Enter in password field also logs in
            password_input.on("keydown.enter", attempt_login)

            ui.button("Iniciar sesión", on_click=attempt_login).classes("w-full").props(
                "size=lg color=primary"
            )
        password_card.set_visibility(False)

        def select(name: str):
            switching = selected["name"] not in (None, name)
            selected["name"] = name
            for tile_name, tile in tiles.items():
                if tile_name == name:
                    tile.classes(add=SELECTED_CLASSES)
                else:
                    tile.classes(remove=SELECTED_CLASSES)
            greeting.set_text(f"Hola, {name}")
            password_card.set_visibility(True)
            if switching:
                # Only then: on the first tap the person may already be typing.
                password_input.value = ""
            password_input.run_method("focus")
            ui.run_javascript(
                f"try {{ localStorage.setItem('{LAST_USER_KEY}', {json.dumps(name)}) }} catch (e) {{}}"
            )

        if len(users) == 1:
            select(users[0][1])
        else:
            # Select whoever logged in last on this phone (runs once the page is connected).
            ui.timer(0, lambda: ui.run_javascript(f"""
                try {{
                    const name = localStorage.getItem('{LAST_USER_KEY}');
                    const tile = name && document.querySelector('[data-user="' + CSS.escape(name) + '"]');
                    if (tile) tile.click();
                }} catch (e) {{}}
            """), once=True)


def _ask_household():
    """A phone that hasn't opened its household's link yet."""
    def enter():
        household = find_by_code(code.value)
        if household is None:
            show_error("No encontramos esa casa. Revisa el código.")
            return
        ui.navigate.to(household.login_path)

    with ui.card().classes("w-full p-5 gap-3"):
        ui.label("Abre el enlace de tu casa, o pégalo aquí. Lo tiene quien la administra, en Usuarios.").classes(
            "text-sm text-muted")
        code = ui.input("Enlace o código de la casa").classes("w-full").props("outlined autocapitalize=off")
        code.on("keydown.enter", enter)
        ui.button("Continuar", on_click=enter).classes("w-full").props("size=lg color=primary")


def _show_locked(seconds: float):
    minutes = max(1, math.ceil(seconds / 60))
    show_error(f"Demasiados intentos. Espera {minutes} minuto{'s' if minutes > 1 else ''} "
               "e intenta de nuevo.")
