"""
Live updates: an open page shows changes made elsewhere (another phone, the
MCP server, the nightly clean-up) within a few seconds, without reloading.

Each page gives a *fingerprint*: a cheap query whose result changes
whenever something the page shows changes (e.g. the ids of the items on the
shopping list). A timer compares it every POLL_SECONDS and redraws the page
when it changed. Reading the database, rather than passing messages inside
the web app, is what lets it see changes from the MCP server, which runs as
a separate process.

Usage, in a page's render():

    @ui.refreshable
    def content():
        build_the_page(live.refresh)      # call live.refresh() after your own changes

    content()
    live = LiveView(fingerprint, content.refresh)
"""
from collections.abc import Callable
from datetime import datetime

from nicegui import context, ui

from app.database import db_epoch
from app.household_scope import NoHousehold
from app.services.task_service import LOCAL_TZ

POLL_SECONDS = 4
_UNSET = object()


def default_epoch() -> tuple:
    """Changes whenever the database is written (by any process) or the local date rolls over."""
    return (db_epoch(), datetime.now(LOCAL_TZ).date())


class LiveView:
    """
    Keeps one part of a page in step with the database.

    ask_first=False redraws on its own. ask_first=True shows a small
    "Actualizar" button instead, for pages where a redraw could throw away
    something being typed (a review's comment).
    """

    def __init__(self, fingerprint: Callable[[], object], redraw: Callable[[], None], *,
                 ask_first: bool = False, seconds: float = POLL_SECONDS,
                 initial: object = _UNSET, epoch: Callable[[], object] | None = default_epoch):
        self._fingerprint = fingerprint
        self._redraw = redraw
        self._ask_first = ask_first
        self._epoch = epoch
        self._last_epoch = epoch() if epoch is not None else None
        self._last = fingerprint() if initial is _UNSET else initial
        self._prompt: ui.element | None = None
        self._client = context.client
        ui.timer(seconds, self._check)

    def refresh(self) -> None:
        """Redraw now, after a change made on this page (and don't redraw again for it)."""
        self._hide_prompt()
        self._redraw()
        self._last_epoch = self._epoch() if self._epoch is not None else None
        self._last = self._fingerprint()

    def _check(self) -> None:
        if self._epoch is not None:
            current_epoch = self._epoch()
            if current_epoch == self._last_epoch:
                return
        else:
            current_epoch = None
        try:
            current = self._fingerprint()
        except NoHousehold:  # logged out in another tab
            ui.navigate.to("/login")
            return
        if current == self._last:
            self._last_epoch = current_epoch
            return
        if self._popup_open():
            return  # redrawing would close it; try again on the next tick
        if self._ask_first:
            self._last_epoch = current_epoch
            self._show_prompt()
            return
        self._last = current
        self._last_epoch = current_epoch
        self._redraw()

    def _popup_open(self) -> bool:
        """Whether a dialog or a menu (e.g. an item's ⋮ menu) is open on this page."""
        return any(isinstance(element, (ui.dialog, ui.menu)) and element.value
                   for element in list(self._client.elements.values()))

    def _show_prompt(self) -> None:
        if self._prompt is not None and not self._prompt.is_deleted:
            return
        with self._client.layout:
            with ui.element("div").classes("hogar-live-prompt") as self._prompt:
                ui.button("Hay novedades · Actualizar", icon="refresh",
                          on_click=self.refresh).props("rounded color=primary size=sm")

    def _hide_prompt(self) -> None:
        if self._prompt is not None and not self._prompt.is_deleted:
            self._prompt.delete()
        self._prompt = None
