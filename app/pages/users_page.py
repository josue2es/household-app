"""
Users page — the admin creates and manages manager, housekeeper and family accounts.

Admin accounts are listed but managed with the Admin CLI only
(see user_service.py).
"""
from datetime import timezone

from nicegui import ui

from app.database import get_db
from app.household_scope import household_id
from app.models import ROLE_ADMIN, ROLE_HOUSEKEEPER, ROLE_LABELS
from app.ui_helpers import (
    confirm_dialog, format_day, mobile_layout, require_role, show_error, show_success, tour_target,
)
from app.services.household_service import get_household, list_households
from app.services.invite_service import cancel_invite, create_invite, pending_invites
from app.services.task_service import LOCAL_TZ
from app.services.user_service import (
    MANAGED_ROLES,
    AVATAR_COLORS,
    MIN_PASSWORD_LENGTH,
    list_users,
    create_user,
    set_password,
    set_role,
    set_active,
)


def render(user: dict):
    with mobile_layout("Usuarios", active_tab="users", user=user):
        container = ui.column().classes("w-full gap-3")

        def refresh():
            container.clear()
            with container:
                _build_page(refresh)

        refresh()


def _build_page(refresh_fn):
    with get_db() as db:
        users = [
            (u.id, u.name, u.role, u.avatar_color, u.is_active, u.has_login)
            for u in list_users(db)
        ]
        invites = [(i.id, i.label, i.expires_at.replace(tzinfo=timezone.utc).astimezone(LOCAL_TZ))
                   for i in pending_invites(db)]

    tour_target(ui.button(
        "Nuevo usuario", icon="person_add", on_click=lambda: _new_user_dialog(refresh_fn)
    ).classes("w-full").props("color=primary"), "users-add")
    ui.button("Invitar con un enlace", icon="link", on_click=lambda: _invite_dialog(refresh_fn)).classes(
        "w-full").props("outline color=primary")
    if len(list_households()) > 1:
        ui.button("Enlace de la casa", icon="home", on_click=_household_link_dialog).classes("w-full").props(
            "outline color=primary")
    for invite_id, label, expires in invites:
        with ui.card().classes("w-full p-3").props("data-invite"):
            with ui.row().classes("w-full items-center gap-3 no-wrap"):
                ui.icon("link", size="24px").classes("text-muted")
                with ui.column().classes("gap-0 flex-1 min-w-0 hogar-wrap"):
                    ui.label(f"Invitación para {label}").classes("font-medium")
                    ui.label(f"Sin usar · vence el {format_day(expires.date())} a las {expires:%H:%M}").classes(
                        "text-xs text-muted")
                ui.button(icon="close", on_click=lambda i=invite_id: confirm_dialog(
                    "¿Anular esta invitación?", "El enlace deja de funcionar ahora mismo.", "Anular",
                    lambda: _apply(lambda db: cancel_invite(db, i), "Invitación anulada", refresh_fn),
                )).props("flat round dense color=subtle aria-label='Anular invitación'")

    for user_id, name, role, color, is_active, has_login in users:
        _render_user_card(user_id, name, role, color, is_active, has_login, refresh_fn)


def _render_user_card(user_id, name, role, color, is_active, has_login, refresh_fn):
    """has_login: False for a profile, someone who doesn't use the app (see health_service)."""
    card_cls = "w-full p-3" if is_active else "w-full p-3 bg-gray-100"
    with ui.card().classes(card_cls):
        with ui.row().classes("w-full items-center gap-3 no-wrap"):
            with ui.avatar(color=color if is_active else "grey", size="md"):
                ui.label(name[:1].upper()).classes("text-white")
            with ui.column().classes("gap-0 flex-1"):
                ui.label(name).classes(
                    "font-medium " + ("text-gray-800" if is_active else "text-gray-500 line-through")
                )
                with ui.row().classes("gap-1 items-center"):
                    ui.label(ROLE_LABELS.get(role, role) if has_login else "A cuidado, sin cuenta").classes(
                        "text-xs text-gray-500")
                    if not is_active:
                        ui.badge("Desactivado", color="grey-6").classes("text-xs")

            if role not in MANAGED_ROLES:
                ui.label("Desde el CLI").classes("text-xs text-gray-400")
                return

            other_roles = [r for r in MANAGED_ROLES if r != role] if has_login else []
            with tour_target(ui.button(icon="more_vert").props("flat round dense color=grey"), "users-options"):
                with ui.menu():
                    ui.menu_item(
                        "Cambiar contraseña" if has_login else "Darle una cuenta (crear contraseña)",
                        on_click=lambda: _password_dialog(user_id, name, refresh_fn),
                    ).props("dense")
                    for other_role in other_roles:
                        ui.menu_item(
                            f"Cambiar a {ROLE_LABELS[other_role]}",
                            on_click=lambda r=other_role: _apply(
                                lambda db: set_role(db, user_id, r),
                                f"{name} ahora es {ROLE_LABELS[r]}",
                                refresh_fn,
                            ),
                        ).props("dense")
                    if is_active:
                        ui.menu_item(
                            "Desactivar (no podrá entrar)",
                            on_click=lambda: _apply(
                                lambda db: set_active(db, user_id, False),
                                f"{name} desactivado",
                                refresh_fn,
                            ),
                        ).props("dense")
                    else:
                        ui.menu_item(
                            "Activar",
                            on_click=lambda: _apply(
                                lambda db: set_active(db, user_id, True),
                                f"{name} activado",
                                refresh_fn,
                            ),
                        ).props("dense")


def _apply(change, message: str, refresh_fn):
    """Run `change(db)`, then report and refresh."""
    if require_role(ROLE_ADMIN) is None:
        return
    try:
        with get_db() as db:
            change(db)
    except ValueError as e:
        show_error(str(e))
        return
    show_success(message)
    refresh_fn()


def _password_inputs():
    """A password field and its confirmation."""
    hint = f"Mínimo {MIN_PASSWORD_LENGTH} caracteres"
    first = (
        ui.input("Contraseña", password=True, password_toggle_button=True)
        .classes("w-full")
        .props(f'outlined hint="{hint}"')
    )
    second = (
        ui.input("Repetir contraseña", password=True, password_toggle_button=True)
        .classes("w-full")
        .props("outlined")
    )
    return first, second


def _color_picker(initial: str) -> dict:
    """
    A row of colored circles for the avatar color; the chosen one has a
    check mark. Returns a dict whose "value" is the chosen color.
    """
    chosen = {"value": initial}
    ui.label("Color").classes("text-sm text-muted -mb-1")

    @ui.refreshable
    def swatches():
        with ui.row().classes("gap-2"):
            for color in AVATAR_COLORS:
                ui.button(
                    icon="check" if color == chosen["value"] else None,
                    on_click=lambda c=color: (chosen.update(value=c), swatches.refresh()),
                ).props(f"round size=sm color={color} aria-label={color}")

    swatches()
    return chosen


def _invite_dialog(refresh_fn):
    """Make a link for someone to create their own account, and show it once."""
    made = {"yes": False}
    with ui.dialog() as dialog, ui.card().classes("w-full max-w-sm p-5 gap-3"):
        ui.label("Invitar con un enlace").classes("text-base font-semibold")
        body = ui.column().classes("w-full gap-3")

        async def create():
            admin = require_role(ROLE_ADMIN)
            if admin is None:
                return
            # The address the admin is using: the server doesn't know its public one
            origin = await ui.run_javascript("window.location.origin", timeout=5)
            try:
                with get_db() as db:
                    _, token = create_invite(db, admin["id"], label.value or "")
            except ValueError as e:
                show_error(str(e))
                return
            made["yes"] = True
            body.clear()
            with body:
                _show_link(f"{origin}/invite/{token}", dialog)

        with body:
            label = ui.input("¿Para quién es?", placeholder="Carmen, cuidadora").classes("w-full").props(
                "outlined dense maxlength=50")
            ui.label("Elegirá su nombre y contraseña. Entra como Familiar: ve las compras, sus propias tareas y "
                     "lo que la casa comparte en Salud.").classes("text-xs text-muted")
            with ui.row().classes("w-full gap-2 mt-1"):
                ui.button("Cancelar", on_click=dialog.close).classes("flex-1").props("outline color=subtle")
                ui.button("Crear enlace", on_click=create).classes("flex-1").props("color=primary")

    def on_hide():
        # Redrawing the list earlier would close the dialog before the link is copied
        dialog.delete()
        if made["yes"]:
            refresh_fn()

    dialog.on("hide", on_hide)
    dialog.open()


def _show_link(link: str, dialog):
    ui.label("Envíaselo solo a esa persona. No se vuelve a mostrar.").classes("text-sm font-medium")
    _copyable(link, "data-invite-link")
    ui.label("Sirve una sola vez y vence en 3 días. Puedes anularlo en esta página.").classes("text-xs text-muted")
    ui.button("Listo", on_click=dialog.close).classes("w-full").props("color=primary")


async def _household_link_dialog():
    """The household's own login page, for the phones that haven't opened it yet (see login_page)."""
    if require_role(ROLE_ADMIN) is None:
        return
    origin = await ui.run_javascript("window.location.origin", timeout=5)
    household = get_household(household_id())
    link = origin + household.login_path
    with ui.dialog(value=True) as dialog, ui.card().classes("w-full max-w-sm p-5 gap-3"):
        ui.label(f"Enlace de {household.name}").classes("text-base font-semibold hogar-wrap")
        ui.label("En un teléfono nuevo, cada persona de la casa lo abre una vez para encontrar su nombre y "
                 "entrar con su contraseña.").classes("text-sm")
        _copyable(link, "data-household-link")
        ui.button("Listo", on_click=dialog.close).classes("w-full").props("color=primary")
    dialog.on("hide", dialog.delete)


def _copyable(link: str, mark: str):
    ui.label(link).classes("w-full p-3 rounded-lg bg-gray-100 font-mono text-xs break-all").props(mark)
    ui.button("Copiar", icon="content_copy", on_click=lambda: (
        ui.clipboard.write(link), ui.notify("Enlace copiado", type="positive", position="top")
    )).props("flat no-caps color=primary").classes("self-start -ml-2")


def _new_user_dialog(refresh_fn):
    with ui.dialog() as dialog, ui.card().classes("w-80 p-5 gap-3"):
        ui.label("Nuevo usuario").classes("text-base font-semibold")
        name_input = ui.input("Nombre").classes("w-full").props("outlined")
        role_select = (
            ui.select({r: ROLE_LABELS[r] for r in MANAGED_ROLES}, value=ROLE_HOUSEKEEPER, label="Rol")
            .classes("w-full")
            .props("outlined")
        )
        color = _color_picker("teal")
        password_input, repeat_input = _password_inputs()

        with ui.row().classes("w-full gap-2 mt-1"):
            ui.button("Cancelar", on_click=dialog.close).classes("flex-1").props(
                "outline color=grey"
            )

            def confirm():
                if require_role(ROLE_ADMIN) is None:
                    return
                if password_input.value != repeat_input.value:
                    show_error("Las contraseñas no coinciden")
                    return
                try:
                    with get_db() as db:
                        create_user(db, name_input.value or "", role_select.value,
                                    color["value"], password_input.value or "")
                except ValueError as e:
                    show_error(str(e))
                    return
                dialog.close()
                show_success(f"Usuario '{name_input.value.strip()}' creado")
                refresh_fn()

            ui.button("Crear", on_click=confirm).classes("flex-1").props("color=primary")

    dialog.open()


def _password_dialog(user_id: int, name: str, refresh_fn):
    with ui.dialog() as dialog, ui.card().classes("w-80 p-5 gap-3"):
        ui.label(f"Nueva contraseña para {name}").classes("text-base font-semibold")
        password_input, repeat_input = _password_inputs()

        with ui.row().classes("w-full gap-2 mt-1"):
            ui.button("Cancelar", on_click=dialog.close).classes("flex-1").props(
                "outline color=grey"
            )

            def confirm():
                if require_role(ROLE_ADMIN) is None:
                    return
                if password_input.value != repeat_input.value:
                    show_error("Las contraseñas no coinciden")
                    return
                try:
                    with get_db() as db:
                        set_password(db, user_id, password_input.value or "")
                except ValueError as e:
                    show_error(str(e))
                    return
                dialog.close()
                show_success(f"Contraseña de {name} cambiada")
                refresh_fn()

            ui.button("Guardar", on_click=confirm).classes("flex-1").props("color=primary")

    dialog.open()
