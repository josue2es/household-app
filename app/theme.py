"""
The app's look: colors, font, and the default style of buttons and cards.

Everything visual that is shared by all pages lives here and in
static/theme.css, so changing the look means editing one place.
Call `setup()` once before ui.run().
"""
from pathlib import Path

from nicegui import app, ui

CSS_FILE = Path(__file__).parent / "static" / "theme.css"

# Brand color: buttons, links, the current tab. Indigo keeps white text
# readable (contrast 6.3:1) and stands apart from the green/amber/red used
# for "done", "needs a photo" and "overdue".
PRIMARY = "#4f46e5"

# Page background; the header and the phone's status bar use it too.
BACKGROUND = "#f5f6fa"
BACKGROUND_DARK = "#0f1117"  # the same in dark mode (= --hogar-bg in theme.css)


def setup() -> None:
    """Apply the theme to every page."""
    app.colors(
        primary=PRIMARY,
        secondary="#0d9488",
        accent="#7c3aed",
        positive="#16a34a",
        negative="#dc2626",
        info="#0284c7",
        warning="#d97706",
        dark="#1b1e2a",       # Quasar's dark cards, menus and dialogs (= --hogar-surface)
        dark_page="#0f1117",  # (= --hogar-bg)
        # Our own, so dark mode can change them (theme.css): Quasar's fixed
        # colors (grey-7, white...) can't be overridden.
        subtle="#5b6075",     # secondary buttons and icons ("Cancelar", ⋮)
        surface="#ffffff",    # backgrounds that must follow the cards (Hoy | Semana)
    )
    ui.add_css(CSS_FILE, shared=True)

    # Sentence-case labels instead of ALL CAPS, and flat buttons
    # (the rounded corners are in theme.css).
    ui.button.default_props("no-caps unelevated")


# --- Light or dark ---

# The choices in the avatar menu, in the order a tap cycles through them:
# key -> (label, icon, value for ui.dark_mode: None follows the phone).
THEMES = {
    "auto": ("Tema: automático", "brightness_auto", None),
    "light": ("Tema: claro", "light_mode", False),
    "dark": ("Tema: oscuro", "dark_mode", True),
}


def saved_theme() -> str:
    """This browser's choice (kept in its session storage, even across logins)."""
    theme = app.storage.user.get("theme", "auto")
    return theme if theme in THEMES else "auto"


def apply_theme() -> ui.dark_mode:
    """Put this page in the browser's chosen mode. Returns the element that switches it."""
    return ui.dark_mode(THEMES[saved_theme()][2])
