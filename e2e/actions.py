"""Things the browser tests do often (imported by the test modules)."""
from playwright.sync_api import Page

PASSWORD = "secret123"  # every demo user's (e2e/seed.py)


def wait_until_connected(page: Page):
    """
    Wait until the page has its live connection to the server. Typing before
    that is lost (a person is never that fast; a test is), so call it after
    opening a page and before typing.
    """
    page.wait_for_function("window.did_handshake === true")


def open_page(page: Page, url: str):
    page.goto(url)
    wait_until_connected(page)


def select_user(page: Page, name: str):
    """Tap the person's tile and wait until the app has selected them."""
    page.locator(f"[data-user='{name}']").click()
    page.get_by_text(f"Hola, {name}").wait_for()


def log_in(page: Page, name: str):
    select_user(page, name)
    page.locator("input[type=password]").fill(PASSWORD)
    page.locator("input[type=password]").press("Enter")
    page.wait_for_url(lambda url: "/login" not in url)
    wait_until_connected(page)


def no_reload_marker(page: Page):
    """Call before an action; `assert_not_reloaded(page)` after it fails if the page reloaded."""
    page.evaluate("window.__e2eNoReload = true")


def assert_not_reloaded(page: Page):
    assert page.evaluate("window.__e2eNoReload === true"), "the page reloaded"
