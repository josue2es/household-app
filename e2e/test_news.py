"""
The news ("Novedades", app/changelog.py) opens by itself when there's
something new, and is always in the avatar menu.
"""
from playwright.sync_api import Page, expect

from actions import open_page


def dialog(page: Page):
    return page.locator(".q-dialog")


def open_menu(page: Page):
    page.locator(".q-header .q-avatar").click()


def test_new_entries_show_once(open_app, set_news_seen, base_url):
    set_news_seen("Rosa", behind=1)
    page = open_app("Rosa")
    news = dialog(page)
    expect(news.get_by_text("Novedades", exact=True)).to_be_visible()
    # Only the newest entry (at the top) is marked: she had seen the others
    expect(news.get_by_text("Nuevo")).to_have_count(1)
    newest = news.locator(".hogar-news__entry").first
    expect(newest.get_by_text("Nuevo")).to_be_visible()
    title = newest.locator(".font-semibold").inner_text()
    news.get_by_role("button", name="Entendido").click()
    expect(news).to_have_count(0)

    open_page(page, base_url + "/tasks")
    page.wait_for_timeout(500)
    expect(dialog(page)).to_have_count(0)

    # Still in the menu, no longer marked new
    open_menu(page)
    page.locator(".q-menu").get_by_text("Novedades", exact=True).click()
    expect(dialog(page).get_by_text(title, exact=True)).to_be_visible()
    expect(dialog(page).get_by_text("Nuevo")).to_have_count(0)


def test_an_entry_can_take_you_to_try_it(open_app, set_news_seen):
    # The newest entry announces the guided tour, with a button that starts it
    set_news_seen("Marta", behind=1)
    page = open_app("Marta")
    dialog(page).get_by_role("button", name="Hacer el recorrido").click()
    expect(page.locator(".hogar-tour__title")).to_have_text("¡Hola, Marta!")
    page.locator(".hogar-tour__close").click()
    page.reload()
    page.wait_for_timeout(800)
    expect(dialog(page)).to_have_count(0)  # the news counts as seen
