"""
The guide ("Cómo usar la app") opens by itself the first time, and the news
("Novedades") when there's something new; both are in the avatar menu.
"""
from playwright.sync_api import Page, expect

from actions import open_page


def dialog(page: Page):
    return page.locator(".q-dialog")


def open_menu(page: Page):
    page.locator(".q-header .q-avatar").click()


def test_the_guide_opens_the_first_time_only(open_app, set_news_seen, base_url):
    set_news_seen("Rosa")
    page = open_app("Rosa")
    guide = dialog(page)
    expect(guide.get_by_text("¡Hola, Rosa!")).to_be_visible()

    # Step through the slides to the end
    next_button = guide.get_by_role("button", name="Siguiente")
    while next_button.is_visible():
        next_button.click()
        page.wait_for_timeout(400)  # the slide animation
    expect(guide.get_by_text("Tu menú")).to_be_visible()
    guide.get_by_role("button", name="Empezar").click()
    expect(guide).to_have_count(0)

    # Not again: on another page, or after logging in on another phone
    open_page(page, base_url + "/groceries")
    page.wait_for_timeout(500)
    expect(dialog(page)).to_have_count(0)
    other_phone = open_app("Rosa")
    other_phone.wait_for_timeout(500)
    expect(dialog(other_phone)).to_have_count(0)


def test_skipping_the_guide_also_counts(open_app, set_news_seen, base_url):
    set_news_seen("Marta")
    page = open_app("Marta")
    expect(dialog(page).get_by_text("¡Hola, Marta!")).to_be_visible()
    expect(dialog(page).get_by_text("Revisa las fotos")).to_be_hidden()  # a manager's slide, not yet
    dialog(page).get_by_role("button", name="Saltar").click()
    expect(dialog(page)).to_have_count(0)

    open_page(page, base_url + "/tasks")
    page.wait_for_timeout(500)
    expect(dialog(page)).to_have_count(0)


def test_the_guide_from_the_menu(open_app):
    page = open_app("Ana")
    expect(dialog(page)).to_have_count(0)
    open_menu(page)
    page.locator(".q-menu").get_by_text("Cómo usar la app").click()
    expect(dialog(page).get_by_text("¡Hola, Ana!")).to_be_visible()
    page.keyboard.press("Escape")
    expect(dialog(page)).to_have_count(0)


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
