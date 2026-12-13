"""
Dark mode: the app follows the phone's light/dark setting, and each person
can pin it to light or dark from the avatar menu.
"""
import re

from playwright.sync_api import Page, expect

from actions import log_in, open_page

DARK_BACKGROUND = "rgb(15, 17, 23)"  # theme.BACKGROUND_DARK


def is_dark(page: Page) -> bool:
    return page.evaluate("document.body.classList.contains('body--dark')")


def background(page: Page) -> str:
    return page.evaluate("getComputedStyle(document.body).backgroundColor")


def open_menu(page: Page):
    page.locator(".q-header .q-avatar").click()


def test_follows_the_phone_setting(open_app):
    page = open_app(color_scheme="dark")
    assert is_dark(page)  # already on the login screen
    log_in(page, "Rosa")
    assert is_dark(page)
    expect(page.locator("body")).to_have_css("background-color", DARK_BACKGROUND)

    light = open_app("Rosa")  # a phone set to light
    assert not is_dark(light)
    assert background(light) != DARK_BACKGROUND


def test_menu_pins_the_theme(open_app, base_url):
    page = open_app("Rosa", color_scheme="dark")
    open_menu(page)
    item = page.locator(".q-menu").get_by_text(re.compile("^Tema:"))
    expect(item).to_have_text("Tema: automático")

    item.click()  # → light, even though the phone is dark
    expect(item).to_have_text("Tema: claro")
    page.wait_for_function("!document.body.classList.contains('body--dark')")

    item.click()  # → dark
    expect(item).to_have_text("Tema: oscuro")
    page.wait_for_function("document.body.classList.contains('body--dark')")

    item.click()  # → back to automático (the phone says dark)
    expect(item).to_have_text("Tema: automático")
    item.click()
    expect(item).to_have_text("Tema: claro")

    # remembered on this phone: after a reload and after logging out
    open_page(page, base_url + "/groceries")
    assert not is_dark(page)
    open_menu(page)
    page.locator(".q-menu .q-item", has_text="Cerrar sesión").click()
    page.wait_for_url("**/login")
    assert not is_dark(page)
