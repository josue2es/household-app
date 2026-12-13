"""Changes made on one phone show up on the others without reloading."""
import io

from PIL import Image
from playwright.sync_api import expect

from actions import assert_not_reloaded, no_reload_marker, open_page

SOON = 10_000  # ms: pages check for changes every few seconds


def test_shopping_list_follows_other_phones(open_app, base_url):
    rosa = open_app("Rosa")
    open_page(rosa, base_url + "/groceries")
    ana = open_app("Ana")
    open_page(ana, base_url + "/groceries")
    no_reload_marker(rosa)

    field = ana.get_by_placeholder("Agregar artículo…")
    field.fill("Pan dulce")
    field.press("Enter")
    expect(rosa.locator(".hogar-row", has_text="Pan dulce")).to_be_visible(timeout=SOON)

    ana.get_by_text("Leche", exact=True).click()  # bought
    expect(rosa.locator(".hogar-row", has_text="Leche")).to_have_count(0, timeout=SOON)
    assert_not_reloaded(rosa)


def test_an_open_menu_is_not_closed_by_a_redraw(open_app, base_url):
    rosa = open_app("Rosa")
    open_page(rosa, base_url + "/groceries")
    rosa.locator(".hogar-row", has_text="Café").locator("button").last.click()
    menu_item = rosa.get_by_text("Quitar de la lista")
    expect(menu_item).to_be_visible()

    ana = open_app("Ana")
    open_page(ana, base_url + "/groceries")
    ana.get_by_text("Huevos", exact=True).click()
    rosa.wait_for_timeout(6000)  # more than one check
    expect(menu_item).to_be_visible()  # still open...
    rosa.keyboard.press("Escape")
    expect(rosa.locator(".hogar-row", has_text="Huevos")).to_have_count(0, timeout=SOON)  # ...then it catches up


def test_tasks_follow_other_phones(open_app):
    rosa = open_app("Rosa")
    progress = rosa.locator(".q-circular-progress")
    expect(progress).to_have_text("1/6")
    ana = open_app("Ana")
    ana.locator(".hogar-row", has_text="Tender camas").get_by_role("button", name="Marcar como hecha").click()
    expect(progress).to_have_text("2/6", timeout=SOON)


def test_review_offers_new_photos_and_the_counter_follows(open_app, tmp_path):
    marta = open_app("Marta")
    badge = marta.locator(".hogar-nav__badge")
    expect(badge).to_have_text("2")
    no_reload_marker(marta)

    rosa = open_app("Rosa")
    photo = tmp_path / "photo.jpg"
    buf = io.BytesIO()
    Image.new("RGB", (640, 480), (90, 140, 200)).save(buf, "JPEG")
    photo.write_bytes(buf.getvalue())
    rosa.locator(".q-uploader input[type=file]").first.set_input_files(str(photo))
    expect(rosa.get_by_text("Esperando revisión")).to_be_visible(timeout=SOON)

    expect(badge).to_have_text("3", timeout=SOON)  # the counter updates on its own
    update = marta.get_by_role("button", name="Hay novedades · Actualizar")
    expect(update).to_be_visible(timeout=SOON)      # the page asks first
    expect(marta.get_by_text("Foto de Rosa")).to_have_count(0)
    update.click()
    expect(marta.get_by_text("Foto de Rosa")).to_be_visible()
    expect(update).to_have_count(0)
    assert_not_reloaded(marta)
