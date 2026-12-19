"""
The guided tour: it lights up real elements page by page (app/tours.py,
app/static/tour/tour.js), starts by itself the first time, and can be
taken again, whole or by parts, from "Cómo usar la app" (/help).
"""
from playwright.sync_api import Page, expect

from actions import open_page


def bubble(page: Page):
    return page.locator(".hogar-tour__pop")


def wait_for_step(page: Page, title: str):
    expect(page.locator(".hogar-tour:not(.hogar-tour--busy) .hogar-tour__title")).to_have_text(title)


def tap_lit_element(page: Page):
    """
    Tap the middle of the lit element, like a person would: once it's in
    place. The light moves to it in 0.3 s (theme.css), and the bubble can
    show before it gets there, so wait until it stops moving.
    """
    hole = page.locator(".hogar-tour__hole")
    box, previous = None, None
    for _ in range(50):  # at most 5 s
        box = hole.bounding_box()
        if box and box["width"] > 0 and box == previous:
            break
        previous = box
        page.wait_for_timeout(100)
    page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)


def current_count(page: Page) -> str | None:
    """'3 de 23' while a step is shown; None while the tour is busy or gone (or the page loads)."""
    try:
        return page.evaluate("""() => {
            const tour = document.querySelector('.hogar-tour:not(.hogar-tour--busy)');
            return tour ? tour.querySelector('.hogar-tour__count').textContent : null;
        }""")
    except Exception:  # the page is changing
        return None


def walk(page: Page, max_steps: int = 40) -> list[str]:
    """Tap «Siguiente» to the end of the tour. Returns the titles of the steps."""
    titles, count = [], None
    for _ in range(max_steps):
        # wait for the next step (a different count), at most 15 s
        for _ in range(150):
            now = current_count(page)
            if now and now != count:
                break
            page.wait_for_timeout(100)
        else:
            raise AssertionError(f"the tour got stuck after {titles}")
        count = now
        titles.append(bubble(page).locator(".hogar-tour__title").inner_text())
        next_button = bubble(page).locator(".hogar-tour__next")
        label = next_button.inner_text()
        next_button.click()
        if label == "Terminar":
            expect(page.locator(".hogar-tour")).to_have_count(0)
            return titles
    raise AssertionError(f"the tour didn't end: {titles}")


def found(page: Page) -> dict[str, bool]:
    """Which elements the tour lit up ({data-tour key: found})."""
    return {entry["target"]: entry["found"] for entry in page.evaluate("window.hogarTour.log()")}


def start_from_help(page: Page, base_url: str, topic: str | None = None):
    open_page(page, base_url + "/help")
    if topic:
        page.locator(f"[data-topic='{topic}']").click()
    else:
        page.get_by_role("button", name="Empezar el recorrido").click()


def test_the_first_time_the_tour_starts_by_itself(open_app, set_news_seen, base_url):
    set_news_seen("Rosa")
    page = open_app("Rosa")
    wait_for_step(page, "¡Hola, Rosa!")
    bubble(page).get_by_role("button", name="Ahora no").click()
    expect(page.locator(".hogar-tour")).to_have_count(0)

    # Only the first time: not on the next page, nor on another phone
    open_page(page, base_url + "/groceries")
    page.wait_for_timeout(800)
    expect(page.locator(".hogar-tour")).to_have_count(0)
    other_phone = open_app("Rosa")
    other_phone.wait_for_timeout(800)
    expect(other_phone.locator(".hogar-tour")).to_have_count(0)


def test_the_housekeepers_tour_goes_through_her_pages(open_app, base_url):
    page = open_app("Rosa")
    start_from_help(page, base_url)
    titles = walk(page)

    assert titles[0] == "¡Hola, Rosa!" and titles[-1] == "¡Listo!"
    lit = found(page)
    for key in ["progress", "task-check", "photo-task", "flexible-tasks", "week-toggle",
                "grocery-add", "grocery-check", "grocery-share", "account-menu"]:
        assert lit.get(key), f"the tour didn't find {key!r}"
    assert page.url.endswith("/health")  # her last tab

    # Nothing changed on the way: the list still has its 4 items
    open_page(page, base_url + "/groceries")
    expect(page.get_by_text("4 artículos por comprar")).to_be_visible()


def test_the_managers_tour_goes_through_hers(open_app, base_url):
    page = open_app("Marta")
    start_from_help(page, base_url)
    titles = walk(page)
    assert "Califica las fotos" in titles and "Días libres" in titles
    lit = found(page)
    for key in ["review-day", "review-photo", "review-inspection", "add-task", "task-frequency",
                "task-row", "grocery-add", "account-menu", "days-off-calendar"]:
        assert lit.get(key), f"the tour didn't find {key!r}"


def test_the_admins_tour_includes_the_accounts(open_app, base_url):
    page = open_app("Ana")
    start_from_help(page, base_url)
    titles = walk(page)
    assert "Crea una cuenta" in titles and "Borrar una revisión" in titles
    assert found(page).get("users-options")


def test_a_family_members_tour_goes_through_their_pages(open_app, base_url):
    page = open_app("Leo")
    start_from_help(page, base_url)
    titles = walk(page)
    assert titles[0] == "¡Hola, Leo!" and titles[-1] == "¡Listo!"
    assert "Tu agente" in titles and "Califica las fotos" not in titles
    lit = found(page)
    for key in ["progress", "task-check", "grocery-add", "health-mine", "health-hide", "health-agent"]:
        assert lit.get(key), f"the tour didn't find {key!r}"


def test_tapping_the_lit_element_goes_on(open_app, base_url):
    page = open_app("Rosa")
    start_from_help(page, base_url, "semana")
    wait_for_step(page, "Mira la semana")
    expect(bubble(page).locator(".hogar-tour__hint span")).to_have_text("Toca «Semana»")
    tap_lit_element(page)  # the «Semana» button
    wait_for_step(page, "Los próximos 7 días")
    expect(page.get_by_text("Lo que viene en los próximos 7 días")).to_be_visible()
    tap_lit_element(page)  # «Hoy»: the last step, so the tour ends
    expect(page.locator(".hogar-tour")).to_have_count(0)
    expect(page.get_by_text("Pendientes (Hoy)")).to_be_visible()


def test_a_tab_takes_the_tour_to_the_next_page(open_app, base_url):
    page = open_app("Rosa")
    start_from_help(page, base_url, "compras")
    wait_for_step(page, "La lista de compras")
    tap_lit_element(page)  # the «Compras» tab
    page.wait_for_url("**/groceries")
    wait_for_step(page, "Agrega lo que falta")


def test_the_rest_of_the_page_is_covered(open_app, base_url):
    page = open_app("Rosa")
    start_from_help(page, base_url, "tareas")
    wait_for_step(page, "Tu día de un vistazo")
    # A tap on a task's circle, outside the lit element, does nothing
    circle = page.locator("[data-tour='task-check']").first.bounding_box()
    page.mouse.click(circle["x"] + circle["width"] / 2, circle["y"] + circle["height"] / 2)
    page.wait_for_timeout(500)
    expect(page.get_by_text("Deshacer")).to_have_count(0)
    wait_for_step(page, "Tu día de un vistazo")


def test_leaving_the_tour(open_app, base_url):
    page = open_app("Rosa")
    start_from_help(page, base_url, "compras")
    wait_for_step(page, "La lista de compras")
    bubble(page).get_by_role("button", name="Siguiente").click()  # goes to /groceries
    wait_for_step(page, "Agrega lo que falta")
    page.locator(".hogar-tour__close").click()
    expect(page.locator(".hogar-tour")).to_have_count(0)
    page.reload()
    page.wait_for_timeout(800)
    expect(page.locator(".hogar-tour")).to_have_count(0)  # it doesn't come back


def test_the_menu_opens_the_help_page(open_app):
    page = open_app("Ana")
    page.locator(".q-header .q-avatar").click()
    page.locator(".q-menu").get_by_text("Cómo usar la app").click()
    page.wait_for_url("**/help")
    expect(page.get_by_text("Recorrido completo")).to_be_visible()
    expect(page.locator("[data-topic='usuarios']")).to_be_visible()  # admins' own topic
