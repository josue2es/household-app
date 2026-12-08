"""The main flows of each role, in a phone-sized browser (data: e2e/seed.py)."""
import io
import re

from PIL import Image
from playwright.sync_api import expect

from actions import assert_not_reloaded, log_in, no_reload_marker, open_page, select_user

TRASH = "button[aria-label='Eliminar revisión']"


def photo_file(tmp_path):
    path = tmp_path / "photo.jpg"
    buf = io.BytesIO()
    Image.new("RGB", (800, 600), (180, 200, 220)).save(buf, "JPEG")
    path.write_bytes(buf.getvalue())
    return str(path)


def snackbar(page):
    return page.locator(".hogar-snackbar")


# ---------- Login ----------

def test_login_by_tile_and_the_phone_remembers(open_app):
    page = open_app()
    page.locator("[data-user='Rosa']").click()
    expect(page.locator("input[type=password]")).to_be_focused()
    log_in(page, "Rosa")
    expect(page).to_have_url(re.compile(r"/tasks$"))

    page.locator(".q-header .q-avatar").click()
    page.get_by_text("Cerrar sesión").click()
    page.wait_for_url("**/login")
    expect(page.get_by_text("Hola, Rosa")).to_be_visible()  # selected already
    expect(page.locator("input[type=password]")).to_be_focused()


def test_wrong_password(open_app):
    page = open_app()
    select_user(page, "Marta")
    page.locator("input[type=password]").fill("nope")
    page.locator("input[type=password]").press("Enter")
    expect(page.get_by_text("Contraseña incorrecta")).to_be_visible()


def test_each_role_lands_on_its_page_and_cant_open_others(open_app, base_url):
    rosa = open_app("Rosa")
    expect(rosa).to_have_url(re.compile(r"/tasks$"))
    rosa.goto(base_url + "/users")
    rosa.wait_for_url("**/tasks")

    marta = open_app("Marta")
    expect(marta).to_have_url(re.compile(r"/review$"))


# ---------- Tasks ----------

def test_complete_a_task_and_undo(open_app):
    page = open_app("Rosa")
    progress = page.locator(".q-circular-progress")
    expect(progress).to_have_text("1/6")
    no_reload_marker(page)

    row = page.locator(".hogar-row", has_text="Tender camas")
    row.get_by_role("button", name="Marcar como hecha").click()
    expect(snackbar(page)).to_contain_text("«Tender camas» completada")
    expect(progress).to_have_text("2/6")

    snackbar(page).get_by_role("button", name="Deshacer").click()
    expect(progress).to_have_text("1/6")
    expect(snackbar(page)).to_have_count(0)
    assert_not_reloaded(page)


def test_photo_task_is_completed_with_a_photo(open_app, tmp_path):
    page = open_app("Rosa")
    no_reload_marker(page)
    page.locator(".q-uploader input[type=file]").first.set_input_files(photo_file(tmp_path))
    expect(page.get_by_text("Esperando revisión")).to_be_visible(timeout=10000)
    expect(page.locator(".q-circular-progress")).to_have_text("2/6")
    assert_not_reloaded(page)


# ---------- Groceries ----------

def test_shopping_list_add_buy_remove_with_undo(open_app, base_url):
    page = open_app("Rosa")
    open_page(page, base_url + "/groceries")
    no_reload_marker(page)
    field = page.get_by_placeholder("Agregar artículo…")
    count = page.get_by_text("por comprar")
    expect(count).to_have_text("4 artículos por comprar")

    field.fill("Pan dulce")  # in the catalog: added straight away
    field.press("Enter")
    expect(count).to_have_text("5 artículos por comprar")
    expect(field).to_have_value("")

    field.fill("leche")  # already on the list
    field.press("Enter")
    expect(page.get_by_text("«leche» ya está en la lista")).to_be_visible()

    field.fill("Mantequilla")  # new: pick its category
    field.press("Enter")
    page.get_by_role("button", name="Carnes y Lácteos").click()
    expect(count).to_have_text("6 artículos por comprar")

    page.get_by_text("Café", exact=True).click()
    expect(snackbar(page)).to_contain_text("«Café» comprado")
    expect(count).to_have_text("5 artículos por comprar")
    snackbar(page).get_by_role("button", name="Deshacer").click()
    expect(count).to_have_text("6 artículos por comprar")

    page.locator(".hogar-row", has_text="Tomates").locator("button").last.click()
    page.get_by_text("Quitar de la lista").click()
    expect(count).to_have_text("5 artículos por comprar")
    snackbar(page).get_by_role("button", name="Deshacer").click()
    expect(count).to_have_text("6 artículos por comprar")
    assert_not_reloaded(page)


# ---------- Review ----------

def test_manager_rates_a_photo_and_the_counter_drops(open_app, tmp_path):
    rosa = open_app("Rosa")
    rosa.locator(".q-uploader input[type=file]").first.set_input_files(photo_file(tmp_path))
    expect(rosa.get_by_text("Esperando revisión")).to_be_visible(timeout=10000)

    marta = open_app("Marta")
    badge = marta.locator(".hogar-nav__badge")
    expect(badge).to_have_text("3")  # 2 inspections to do + 1 photo to rate
    no_reload_marker(marta)
    marta.locator(".q-rating").first.locator("i").nth(3).click()
    marta.get_by_role("button", name="Guardar evaluación").first.click()
    expect(marta.get_by_text("Evaluada")).to_be_visible()
    expect(badge).to_have_text("2")
    assert_not_reloaded(marta)


def test_admin_deletes_a_pending_review_the_manager_cannot(open_app, base_url):
    marta = open_app("Marta")
    expect(marta.get_by_text("Inspecciones")).to_be_visible()
    expect(marta.locator(TRASH)).to_have_count(0)

    ana = open_app("Ana")
    open_page(ana, base_url + "/review")
    expect(ana.locator(TRASH)).to_have_count(4)
    ana.locator(".q-card", has_text="Regar plantas").locator(TRASH).click()
    dialog = ana.locator(".q-dialog")
    expect(dialog).to_contain_text("¿Eliminar esta revisión?")
    dialog.get_by_role("button", name="Eliminar").click()
    expect(ana.get_by_text("Revisión eliminada")).to_be_visible()
    expect(ana.locator(TRASH)).to_have_count(3)

    # Rosa's photo task became a normal one
    rosa = open_app("Rosa")
    expect(rosa.get_by_text("Requiere foto")).to_have_count(1)
    expect(rosa.locator(".hogar-row", has_text="Regar plantas")).to_be_visible()


def test_too_many_wrong_passwords_lock_the_login(open_app):
    # Its own address (through the proxy header), so the lock doesn't affect other tests
    page = open_app(from_address="198.51.100.77")
    select_user(page, "Rosa")
    password = page.locator("input[type=password]")
    for _ in range(3):
        password.fill("nope")
        password.press("Enter")
    expect(page.get_by_text("Te quedan 2 intentos")).to_be_visible()
    for _ in range(2):
        password.fill("nope")
        password.press("Enter")
    expect(page.get_by_text("Demasiados intentos. Espera 15 minutos").first).to_be_visible()

    password.fill("secret123")  # even the right one, while locked
    password.press("Enter")
    expect(page).to_have_url(re.compile(r"/login$"))

    # Someone else can still log in from the same phone
    select_user(page, "Marta")
    page.locator("input[type=password]").fill("secret123")
    page.locator("input[type=password]").press("Enter")
    page.wait_for_url("**/review")


def test_week_view(open_app):
    page = open_app("Rosa")
    page.get_by_role("button", name="Semana").click()
    expect(page.get_by_text("Lo que viene en los próximos 7 días")).to_be_visible()
    everyday = page.locator(".q-card", has_text="Todos los días")
    expect(everyday).to_contain_text("Barrer y trapear la sala")
    expect(page.locator(".q-card", has_text="Mañana")).to_contain_text("Solo las tareas diarias")
    expect(page.locator(".hogar-row", has_text="Limpiar refrigerador").get_by_text("Vence")).to_be_visible()

    page.get_by_role("button", name="Hoy", exact=True).click()
    expect(page.locator(".q-circular-progress")).to_be_visible()
