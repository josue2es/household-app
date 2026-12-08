"""Shopping list extras: notes, usual items, sharing (data: e2e/seed.py)."""
from urllib.parse import unquote

from playwright.sync_api import expect

from actions import open_page

SOON = 10_000


def test_note_on_an_item(open_app, base_url):
    rosa = open_app("Rosa")
    open_page(rosa, base_url + "/groceries")
    ana = open_app("Ana")
    open_page(ana, base_url + "/groceries")

    rosa.locator(".hogar-row", has_text="Leche").get_by_role("button", name="Opciones").click()
    rosa.get_by_text("Agregar nota").click()
    field = rosa.get_by_placeholder("Ej.: 2 L, sin lactosa")
    field.fill("2 L, sin lactosa")
    field.press("Enter")
    expect(rosa.locator(".hogar-row", has_text="Leche")).to_contain_text("2 L, sin lactosa")
    expect(ana.locator(".hogar-row", has_text="Leche")).to_contain_text("2 L, sin lactosa", timeout=SOON)


def test_usual_items_are_one_tap_away(open_app, base_url):
    page = open_app("Rosa")
    open_page(page, base_url + "/groceries")
    usual = page.locator(".hogar-chip-scroll")
    expect(usual.get_by_text("Tortillas")).to_be_visible()  # bought most, not on the list
    expect(usual.get_by_text("Leche")).to_have_count(0)     # already on the list
    usual.get_by_text("Tortillas").click()
    expect(page.locator(".hogar-row", has_text="Tortillas")).to_be_visible()
    expect(usual.get_by_text("Tortillas")).to_have_count(0)


def test_share_the_list(open_app, base_url):
    page = open_app("Rosa")
    open_page(page, base_url + "/groceries")
    if page.evaluate("typeof navigator.share") == "function":
        return  # this browser has a share sheet, which a test can't drive

    # Catch the WhatsApp link instead of going out to the internet
    opened = []
    page.context.route("https://wa.me/**", lambda route: (opened.append(route.request.url),
                                                          route.fulfill(body="ok")))
    with page.expect_popup():
        page.get_by_role("button", name="Compartir").click()
    text = unquote(opened[0].split("text=", 1)[1])
    assert text.splitlines() == [
        "🛒 Lista de compras",
        "• Despensa: Café",
        "• Frescos: Tomates",
        "• Carnes y Lácteos: Huevos, Leche",
    ]


FAKE_SPEECH = """
window.SpeechRecognition = class {
  start() {
    setTimeout(() => {
      this.onresult({results: [[{transcript: 'leche, mantequilla y pan dulce'}]]});
      this.onend();
    }, 100);
  }
};
"""


def test_dictate_several_items(open_app, base_url):
    page = open_app("Rosa")
    page.context.add_init_script(FAKE_SPEECH)  # a test can't speak to the microphone
    open_page(page, base_url + "/groceries")
    page.get_by_role("button", name="Dictar artículos").click()

    bar = page.locator(".hogar-snackbar")
    expect(bar).to_contain_text("Agregado: Mantequilla y Pan dulce")  # Leche was already there
    expect(bar).to_contain_text("lo nuevo quedó en Otros")            # no Gemini in the tests
    expect(page.locator(".q-card", has_text="Otros")).to_contain_text("Mantequilla")
    expect(page.locator(".q-card", has_text="Panadería")).to_contain_text("Pan dulce")

    page.locator(".hogar-row", has_text="Mantequilla").get_by_role("button", name="Opciones").click()
    page.get_by_text("Cambiar categoría").click()
    page.locator(".q-dialog").get_by_role("button", name="Carnes y Lácteos").click()
    expect(page.locator(".q-dialog")).to_have_count(0)
    expect(page.locator(".q-card", has_text="Carnes y Lácteos")).to_contain_text("Mantequilla")
    expect(page.locator(".q-card", has_text="Otros")).to_have_count(0)

