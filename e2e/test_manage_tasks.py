"""Admins and managers edit, assign and delete tasks (data: e2e/seed.py)."""
import re
import subprocess
import sys

from playwright.sync_api import expect

from actions import open_page, wait_until_connected
from conftest import ENV, ROOT

SOON = 10_000


def test_admin_renames_and_assigns_a_task(open_app, base_url):
    rosa = open_app("Rosa")
    expect(rosa.locator(".hogar-row", has_text="Tender camas")).to_be_visible()

    ana = open_app("Ana")
    ana.get_by_role("button", name="Administrar tareas").click()
    ana.wait_for_url("**/tasks/all")
    ana.get_by_text("Tender camas", exact=True).click()
    ana.wait_for_url(re.compile(r"/tasks/\d+/edit$"))
    wait_until_connected(ana)

    ana.get_by_label("Nombre de la tarea").fill("Tender las camas")
    ana.locator(".q-select", has_text="Cualquiera").click()
    ana.get_by_role("option", name="Ana · Administrador").click()
    ana.get_by_role("button", name="Guardar").click()
    ana.wait_for_url("**/tasks/all")
    row = ana.locator(".hogar-row", has_text="Tender las camas")
    expect(row.locator(".pill", has_text="Ana")).to_be_visible()

    # Ana's task: off Rosa's list (live), on Ana's with "Para ti"
    expect(rosa.locator(".hogar-row", has_text="Tender")).to_have_count(0, timeout=SOON)
    ana.goto(base_url + "/tasks")
    expect(ana.locator(".hogar-row", has_text="Tender las camas").get_by_text("Para ti")).to_be_visible()


def test_admin_deletes_a_task_with_a_pending_photo(open_app, base_url):
    rosa = open_app("Rosa")
    expect(rosa.get_by_text("Regar plantas")).to_be_visible()

    marta = open_app("Marta")  # managers can do it too
    open_page(marta, base_url + "/tasks/all")
    marta.locator(".hogar-row", has_text="Regar plantas").get_by_role("button", name="Opciones").click()
    marta.get_by_text("Eliminar", exact=True).click()
    dialog = marta.locator(".q-dialog")
    expect(dialog).to_contain_text("¿Eliminar «Regar plantas»?")
    dialog.get_by_role("button", name="Eliminar").click()
    expect(marta.locator(".hogar-row", has_text="Regar plantas")).to_have_count(0)

    expect(rosa.get_by_text("Regar plantas")).to_have_count(0, timeout=SOON)
    expect(rosa.get_by_text("Requiere foto")).to_have_count(1)  # only "Sacar la basura" left


def test_new_task_from_the_list_comes_back_to_it(open_app, base_url):
    ana = open_app("Ana")
    open_page(ana, base_url + "/tasks/all")
    ana.get_by_role("button", name="Nueva tarea").click()
    ana.wait_for_url("**/tasks/new?back=/tasks/all")
    wait_until_connected(ana)
    ana.get_by_label("Nombre de la tarea").fill("Limpiar horno")
    ana.locator(".q-select", has_text="Diario").click()
    ana.get_by_role("option", name="Días específicos de la semana").click()
    ana.get_by_text("Lunes", exact=True).click()
    ana.get_by_text("Jueves", exact=True).click()
    ana.get_by_role("button", name="Guardar").click()
    ana.wait_for_url("**/tasks/all")
    expect(ana.locator(".hogar-row", has_text="Limpiar horno").get_by_text("Lun · Jue")).to_be_visible()


def test_housekeeper_cannot_manage_tasks(open_app, base_url):
    rosa = open_app("Rosa")
    expect(rosa.get_by_role("button", name="Administrar tareas")).to_have_count(0)
    rosa.goto(base_url + "/tasks/all")
    rosa.wait_for_url("**/tasks")
    rosa.goto(base_url + "/tasks/1/edit")
    rosa.wait_for_url("**/tasks")


def test_manager_marks_today_as_a_day_off(open_app, base_url):
    rosa = open_app("Rosa")
    expect(rosa.get_by_text("Hoy es tu día libre")).to_have_count(0)

    marta = open_app("Marta")
    marta.locator(".q-header .q-avatar").click()
    marta.get_by_text("Días libres").click()
    marta.wait_for_url("**/days-off")
    wait_until_connected(marta)
    marta.locator(".q-date__today").click()  # today's square in the calendar
    expect(marta.get_by_text("Día libre agregado")).to_be_visible()
    expect(marta.locator(".q-chip", has_text="Hoy")).to_be_visible()

    expect(rosa.get_by_text("Hoy es tu día libre")).to_be_visible(timeout=SOON)  # live

    marta.locator(".q-date__today").click()  # and back
    expect(marta.get_by_text("Día libre quitado")).to_be_visible()
    expect(rosa.get_by_text("Hoy es tu día libre")).to_have_count(0, timeout=SOON)


def test_stats_page(open_app, base_url):
    subprocess.run([sys.executable, str(ROOT / "e2e" / "history.py")], env=ENV, check=True, cwd=ROOT)
    ana = open_app("Ana")
    ana.locator(".q-header .q-avatar").click()
    ana.get_by_text("Estadísticas").click()
    ana.wait_for_url("**/stats")
    expect(ana.get_by_text("Hechas a tiempo")).to_be_visible()
    expect(ana.get_by_text("Tareas hechas por semana")).to_be_visible()
    expect(ana.locator(".nicegui-echart")).to_have_count(2)
    skipped = ana.locator(".q-card", has_text="Las que más se quedan sin hacer")
    expect(skipped).to_contain_text("Limpiar baños")
    expect(skipped).to_contain_text("7 de 14 días")
    ana.get_by_text("Ver los datos").first.click()
    expect(ana.locator(".hogar-data-table").first).to_contain_text("Hechas")

    rosa = open_app("Rosa")
    rosa.goto(base_url + "/stats")
    rosa.wait_for_url("**/tasks")
