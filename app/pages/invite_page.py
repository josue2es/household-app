"""
The page an invite link opens (/invite/<token>): choose a name and a
password, and you're in. See app/services/invite_service.py.
"""
from nicegui import ui

from app import auth, theme
from app.database import get_db
from app.services.invite_service import NOT_VALID, accept_invite, household_of_invite
from app.services.user_service import MAX_NAME, MIN_PASSWORD_LENGTH
from app.ui_helpers import show_error


def render(token: str):
    theme.apply_theme()
    household = household_of_invite(token)
    current = auth.current_user()
    with ui.column().classes("w-full max-w-sm mx-auto px-4 pb-6 pt-14 gap-6"):
        with ui.column().classes("items-center w-full gap-1"):
            ui.image("/pwa/icon-192.png").classes("w-20 h-20 rounded-2xl shadow-md")
            ui.label("Hogar").classes("text-3xl font-bold mt-3")
        with ui.card().classes("w-full p-5 gap-3"):
            if household is None:
                ui.label(NOT_VALID)
                ui.button("Ir a la app", on_click=lambda: ui.navigate.to("/")).classes("w-full").props(
                    "outline color=primary")
            elif current:
                ui.label(f"Aquí ya entró {current['name']}.").classes("font-semibold hogar-wrap")
                ui.label("Este enlace crea la cuenta de otra persona. Ábrelo en su teléfono, o cierra esta "
                         "sesión primero.").classes("text-sm text-muted")
                ui.button("Ir a la app", on_click=lambda: ui.navigate.to("/")).classes("w-full").props(
                    "outline color=primary")
            else:
                _form(token, household)


def _form(token: str, household: int):
    ui.label("Crea tu cuenta").classes("text-lg font-semibold")
    name = ui.input("Tu nombre").classes("w-full").props(f"outlined maxlength={MAX_NAME} autocomplete=username")
    first = ui.input("Contraseña", password=True, password_toggle_button=True).classes("w-full").props(
        f'outlined autocomplete=new-password hint="Mínimo {MIN_PASSWORD_LENGTH} caracteres"')
    second = ui.input("Repetir contraseña", password=True, password_toggle_button=True).classes("w-full").props(
        "outlined autocomplete=new-password")

    def create():
        if first.value != second.value:
            show_error("Las contraseñas no coinciden")
            return
        try:
            with get_db(household) as db:
                accept_invite(db, token, name.value or "", first.value or "")
        except ValueError as e:
            show_error(str(e))
            return
        user = auth.authenticate(name.value.strip(), first.value, household)
        auth.login(user)
        ui.navigate.to(auth.home_page(user["role"]))

    second.on("keydown.enter", create)
    ui.button("Crear mi cuenta", on_click=create).classes("w-full").props("size=lg color=primary")
