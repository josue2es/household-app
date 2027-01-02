"""The housekeeper's entries and exits (data: e2e/seed.py)."""
import re
import subprocess
import sys
from datetime import datetime, timedelta

from playwright.sync_api import Page, expect

from actions import open_page
from app.services.task_service import LOCAL_TZ
from conftest import ENV, ROOT

SOON = 10_000


def shift_of_rosa(start: datetime, end: datetime | None):
    """Rosa worked from start to end (local times)."""
    code = ("import sys; from datetime import datetime; from app.database import get_db\n"
            "from app.models import User, WorkShift; from app.services.shift_service import _utc\n"
            "start, end = (datetime.fromisoformat(a) if a else None for a in sys.argv[1:])\n"
            "with get_db(1) as db:\n"
            "    rosa = db.query(User).filter(User.name == 'Rosa').one()\n"
            "    db.add(WorkShift(user_id=rosa.id, started_at=_utc(start), ended_at=_utc(end) if end else None))")
    subprocess.run([sys.executable, "-c", code, start.isoformat(), end.isoformat() if end else ""],
                   env=ENV, check=True, cwd=ROOT)


def days_ago(days: int, hour: int, minute: int = 0) -> datetime:
    day = datetime.now(LOCAL_TZ).date() - timedelta(days=days)
    return datetime(day.year, day.month, day.day, hour, minute)


def row(page: Page, text: str):
    return page.locator(".hogar-row", has_text=text)


def test_rosa_clocks_in_and_out_and_marta_sees_it(open_app):
    marta = open_app("Marta")
    marta.locator(".hogar-nav__item", has_text="Tareas").click()
    marta.wait_for_url("**/tasks")
    expect(row(marta, "Sin entrada hoy")).to_contain_text("Rosa")

    rosa = open_app("Rosa")
    rosa.get_by_role("button", name="Registrar entrada").click()
    expect(rosa.locator(".hogar-snackbar")).to_contain_text("Entrada registrada")
    expect(rosa.get_by_text("Trabajando desde las")).to_be_visible()
    expect(row(marta, "Trabajando desde las")).to_contain_text("Rosa", timeout=SOON)  # live

    rosa.get_by_role("button", name="Deshacer").click()  # tapped by mistake
    expect(rosa.get_by_text("Aún no registras tu entrada")).to_be_visible()

    rosa.get_by_role("button", name="Registrar entrada").click()
    rosa.get_by_role("button", name="Registrar salida").click()
    expect(rosa.locator(".hogar-snackbar")).to_contain_text("Salida registrada")
    expect(rosa.get_by_text(re.compile(r"Hoy: \d\d:\d\d – \d\d:\d\d"))).to_be_visible()
    expect(row(marta, "Salió a las")).to_be_visible(timeout=SOON)

    row(marta, "Salió a las").click()
    marta.wait_for_url("**/shifts")
    expect(marta.get_by_text("Esta semana")).to_be_visible()


def test_marta_notes_a_forgotten_exit(open_app, base_url):
    shift_of_rosa(days_ago(3, 8), None)
    rosa = open_app("Rosa")
    expect(rosa.get_by_text("Falta tu salida del")).to_be_visible()
    expect(rosa.get_by_role("button", name="Registrar entrada")).to_be_visible()  # it doesn't stop today's

    marta = open_app("Marta")
    open_page(marta, base_url + "/shifts")
    marta.locator(".q-chip").first.click()  # the day without an exit
    marta.wait_for_url("**/shifts?week=*")
    row(marta, "Falta la salida").click()
    dialog = marta.locator(".q-dialog")
    dialog.get_by_role("button", name="Guardar").click()
    expect(marta.get_by_text("Falta la hora de salida")).to_be_visible()
    dialog.get_by_label("Salida", exact=True).fill("16:30")
    dialog.get_by_role("button", name="Guardar").click()
    expect(row(marta, "08:00 – 16:30")).to_contain_text("Corregido por Marta")
    expect(row(marta, "08:00 – 16:30")).to_contain_text("8 h 30 min")
    expect(marta.get_by_text("Salidas sin registrar")).to_have_count(0)

    expect(rosa.get_by_text("Falta tu salida del")).to_have_count(0, timeout=SOON)
    rosa.get_by_role("button", name="Ver mis horas").click()
    rosa.wait_for_url("**/shifts")
    open_page(rosa, base_url + f"/shifts?week={days_ago(3, 8).date()}")
    row(rosa, "Corregido por Marta").click()  # nothing opens: only admins and managers correct
    rosa.wait_for_timeout(500)
    expect(rosa.locator(".q-dialog")).to_have_count(0)


def test_ana_adds_and_deletes_a_shift(open_app, base_url):
    ana = open_app("Ana")
    ana.locator(".q-header .q-avatar").click()
    ana.get_by_text("Entradas y salidas").click()
    ana.wait_for_url("**/shifts")
    open_page(ana, base_url + f"/shifts?week={days_ago(7, 8).date()}")
    ana.get_by_role("button", name="Agregar un turno").click()
    dialog = ana.locator(".q-dialog")
    dialog.get_by_label("Entrada", exact=True).fill("07:00")
    dialog.get_by_label("Salida", exact=True).fill("12:15")
    dialog.get_by_role("button", name="Guardar").click()
    expect(row(ana, "07:00 – 12:15")).to_contain_text("5 h 15 min")

    row(ana, "07:00 – 12:15").click()
    ana.locator(".q-dialog").get_by_role("button", name="Borrar").click()
    ana.locator(".q-dialog", has_text="¿Borrar este turno?").get_by_role("button", name="Borrar").click()
    expect(ana.get_by_text("Sin turnos esta semana")).to_be_visible()


def test_family_members_dont_see_the_hours(open_app, base_url):
    leo = open_app("Leo")
    expect(leo.get_by_text("Sin entrada hoy")).to_have_count(0)
    expect(leo.get_by_role("button", name="Registrar entrada")).to_have_count(0)
    leo.goto(base_url + "/shifts")
    leo.wait_for_url("**/tasks")
