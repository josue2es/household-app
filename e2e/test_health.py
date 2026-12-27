"""The Salud tab: your own entries, what the others see, and your agent's key (data: e2e/seed.py)."""
import os
import re

from playwright.sync_api import expect

from actions import open_page

SOON = 10_000  # ms: live updates come within a few seconds


def test_family_members_see_their_tabs_and_only_their_tasks(open_app):
    leo = open_app("Leo")
    expect(leo).to_have_url(re.compile(r"/tasks$"))
    tabs = leo.locator(".hogar-nav__item")
    expect(tabs).to_have_count(3)
    for label in ["Tareas", "Compras", "Salud"]:
        expect(tabs.filter(has_text=label)).to_have_count(1)
    expect(leo.get_by_text("Ordenar tu cuarto")).to_be_visible()
    expect(leo.get_by_text("Barrer y trapear la sala")).to_have_count(0)  # the housekeeper's
    expect(leo.get_by_text("Con foto de comprobación")).to_have_count(0)
    expect(leo.get_by_role("button", name="Administrar tareas")).to_have_count(0)


def test_a_private_treatment_stays_private_and_shared_ones_show(open_app, base_url):
    rosa = open_app("Rosa")
    open_page(rosa, base_url + "/health")
    expect(rosa.get_by_text("Vitamina D")).to_be_visible()  # Marta shares hers

    rosa.get_by_role("button", name="Agregar tratamiento").click()
    rosa.get_by_label("Medicina o tratamiento").fill("Metformina 850 mg")
    rosa.get_by_label("Dosis").fill("1 tableta")
    rosa.get_by_text("Solo para mí").click()
    rosa.get_by_role("button", name="Guardar").click()
    mine = rosa.locator(".hogar-row", has_text="Metformina 850 mg")
    expect(mine).to_be_visible()
    expect(mine.get_by_text("Privado")).to_be_visible()

    ana = open_app("Ana")
    open_page(ana, base_url + "/health")
    expect(ana.get_by_text("Vitamina D")).to_be_visible()
    expect(ana.get_by_text("Metformina 850 mg")).to_have_count(0)

    # Ending it moves it to her history
    mine.click()
    rosa.get_by_role("button", name="Terminar hoy").click()
    expect(rosa.get_by_text("Tratamiento terminado")).to_be_visible()


def test_what_the_agent_writes_shows_up_by_itself(open_app, base_url):
    import subprocess
    import sys

    from conftest import ENV, ROOT

    marta = open_app("Marta")
    open_page(marta, base_url + "/health")
    expect(marta.get_by_text("Vitamina D")).to_be_visible()

    # Marta's agent, with her own key, notes an ailment through the MCP server's tools
    script = (
        "from app.database import get_db\n"
        "from app.models import User\n"
        "from app.services.agent_key_service import create_key\n"
        "from app import mcp_server as ms\n"
        "from types import SimpleNamespace\n"
        "with get_db() as db:\n"
        "    uid = db.query(User).filter(User.name == 'Marta').one().id\n"
        "    key = create_key(db, uid, 'Agente de prueba')[1]\n"
        "ctx = SimpleNamespace(headers={'authorization': 'Bearer ' + key})\n"
        "print(ms.log_ailment('Dolor de espalda', severity=2, ctx=ctx))\n"
    )
    out = subprocess.run([sys.executable, "-c", script], env=ENV, cwd=ROOT, capture_output=True,
                         text=True, check=True).stdout
    assert "noted" in out

    row = marta.locator(".hogar-row", has_text="Dolor de espalda")
    expect(row).to_be_visible(timeout=SOON)
    expect(row.get_by_text("Agente")).to_be_visible()
    expect(row.get_by_text("Moderada")).to_be_visible()
    expect(marta.get_by_text("Agente de prueba")).to_be_visible(timeout=SOON)  # her key's list


def test_making_and_removing_a_key_for_your_agent(open_app, base_url):
    leo = open_app("Leo")
    open_page(leo, base_url + "/health")
    leo.get_by_role("button", name="Crear una clave").click()
    leo.get_by_label("¿Para qué agente es?").fill("Claude de Leo")
    leo.get_by_role("button", name="Crear", exact=True).click()

    key = leo.locator("[data-agent-key]")
    expect(key).to_have_text(re.compile(r"^hogar_\S{30,}$"))
    leo.get_by_role("button", name="Listo").click()

    entry = leo.get_by_text("Claude de Leo")
    expect(entry).to_be_visible()
    expect(leo.locator("[data-agent-key]")).to_have_count(0)  # shown once only

    leo.get_by_role("button", name="Quitar clave").click()
    leo.get_by_role("button", name="Quitar", exact=True).click()
    expect(entry).to_have_count(0)


def test_ticking_off_todays_doses(open_app, base_url):
    rosa = open_app("Rosa")
    open_page(rosa, base_url + "/health")
    rosa.get_by_role("button", name="Agregar tratamiento").click()
    rosa.get_by_label("Medicina o tratamiento").fill("Amoxicilina 500 mg")
    rosa.get_by_label("Horas de las tomas").fill("0:00, 23:59")
    rosa.get_by_role("button", name="Guardar").click()

    first = rosa.locator("[data-dose$='-00:00']")
    expect(first).to_be_visible()
    expect(first.get_by_text("Pendiente")).to_be_visible()  # midnight has always passed
    expect(rosa.locator("[data-dose$='-23:59']")).to_be_visible()
    expect(rosa.get_by_text("00:00 · 23:59")).to_be_visible()  # on the treatment too

    first.get_by_role("button", name="Marcar como tomada").click()
    expect(first.get_by_text(re.compile(r"^Tomada a las \d\d:\d\d$"))).to_be_visible()
    first.get_by_role("button", name="Deshacer toma").click()
    expect(first.get_by_text("Pendiente")).to_be_visible()

    # An extra dose, from the treatment
    rosa.locator(".hogar-row", has_text="Amoxicilina 500 mg").filter(has=rosa.locator(".q-icon", has_text="chevron_right")).click()
    rosa.get_by_role("button", name="Anotar una toma").click()
    expect(rosa.locator("[data-dose$='-extra']")).to_be_visible()


def test_supplements_are_listed_after_the_medical_treatments(open_app, base_url):
    rosa = open_app("Rosa")
    open_page(rosa, base_url + "/health")
    for button, label, name in [("Agregar suplemento", "Suplemento", "Magnesio 400 mg"),
                                ("Agregar tratamiento", "Medicina o tratamiento", "Losartán 50 mg")]:
        rosa.get_by_role("button", name=button).click()
        rosa.get_by_role("textbox", name=label).fill(name)
        rosa.get_by_label("Horas de las tomas").fill("0:00")
        rosa.get_by_role("button", name="Guardar").click()
        expect(rosa.locator("[data-dose]", has_text=name)).to_be_visible()

    medical, supplements = "Tomas de hoy: tratamiento médico", "Tomas de hoy: suplementos"
    # Each group's title, then its doses; the medical ones first, though added last
    order = rosa.locator(".hogar-section", has_text="Tomas de hoy").or_(rosa.locator("[data-dose]"))
    expect(order).to_contain_text([medical, "Losartán", supplements, "Magnesio"])

    # Moving one to the other kind: only the medical group is left
    rosa.locator(".hogar-row--tappable", has_text="Magnesio").click()
    rosa.get_by_role("button", name="Tratamiento médico").click()
    rosa.get_by_role("button", name="Guardar").click()
    expect(rosa.get_by_text(supplements)).to_have_count(0)
    expect(order).to_have_count(3)


# Texts cut short, or reaching past the column they are in (over a button, or off the card)
CUT_OFF_TEXTS = """() => [...document.querySelectorAll('.q-page .q-card .min-w-0')].flatMap(column => {
  const edge = column.getBoundingClientRect().right + 1;
  return [column, ...column.querySelectorAll('*')].filter(e =>
    e.innerText && (e.getBoundingClientRect().right > edge || e.scrollWidth > e.clientWidth + 1)
  ).map(e => e.innerText);
})"""

LONG_NAMES = """
from app.database import get_db
from app.models import User
from app.services.agent_key_service import create_key
from app.services.health_service import add_ailment, add_treatment
words = "Amoxicilina con ácido clavulánico 875 mg / 125 mg en tabletas recubiertas"
one_word = "Paracetamol/Clorfenamina/Fenilefrina/Dextrometorfano"
with get_db() as db:
    users = {u.name: u for u in db.query(User)}
    for name in ("Rosa", "Marta"):
        for medicine in (words, one_word):
            add_treatment(db, users[name].id, name=medicine, dose=one_word, schedule="Cada 8 horas",
                          reason=one_word, dose_times="00:00")
        add_ailment(db, users[name].id, name="Otorrinolaringológicamente/inflamación/recurrente", severity=2,
                    notes=one_word)
    create_key(db, users["Rosa"].id, "Asistente-de-inteligencia-artificial-del-teléfono")
    users["Marta"].name = "María Fernanda de los Ángeles Hernández-Villavicencio"
"""


def test_long_names_are_shown_whole(open_app, base_url):
    import subprocess
    import sys

    from conftest import ENV, ROOT

    subprocess.run([sys.executable, "-c", LONG_NAMES], env=ENV, check=True, cwd=ROOT)
    rosa = open_app("Rosa")
    open_page(rosa, base_url + "/health")
    expect(rosa.locator("[data-dose]")).to_have_count(2)
    rosa.set_viewport_size({"width": 320, "height": 700})  # a small phone
    expect(rosa.locator(".q-page .q-card .min-w-0").first).to_be_visible()
    assert rosa.evaluate(CUT_OFF_TEXTS) == []
    # Nothing makes the page itself scroll sideways
    assert rosa.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


A_WEEK_OF_DOSES = """
from datetime import datetime, timedelta
from app.database import get_db
from app.models import User
from app.services import health_service as hs
today = hs.local_today()
with get_db() as db:
    rosa = db.query(User).filter(User.name == "Rosa").one().id
    t = hs.add_treatment(db, rosa, name="Losartán 50 mg", dose="1 tableta", dose_times="00:00", stock=8)
    t.start_date = today - timedelta(days=30)
    t.dose_times_since = datetime.utcnow() - timedelta(days=30)
    for ago in (6, 5, 4, 2):
        hs.take_dose(db, rosa, t.id, "00:00", day=today - timedelta(days=ago))
    hs.skip_dose(db, rosa, t.id, "00:00", day=today - timedelta(days=3))
    hs.update_treatment(db, rosa, t.id, stock=7)
"""


def test_skipping_a_dose_the_week_and_running_out(open_app, base_url):
    import subprocess
    import sys

    from conftest import ENV, ROOT

    subprocess.run([sys.executable, "-c", A_WEEK_OF_DOSES], env=ENV, check=True, cwd=ROOT)
    rosa = open_app("Rosa")
    open_page(rosa, base_url + "/health")
    week = rosa.locator("[data-week]")
    dose = rosa.locator("[data-dose$='-00:00']")
    expect(week.get_by_text("4 de 7 tomas · 1 omitida")).to_be_visible()
    expect(week.get_by_role("img", name="todo tomado")).to_have_count(4)
    expect(week.get_by_role("img", name="sin tomar")).to_have_count(2)  # yesterday and today

    dose.get_by_role("button", name="Omitir toma").click()
    expect(dose.get_by_text("Omitida")).to_be_visible()
    expect(week.get_by_text("4 de 7 tomas · 2 omitidas")).to_be_visible()
    dose.get_by_role("button", name="Deshacer toma").click()

    # Taking it lowers the count, and with under a week left it says so
    treatment = rosa.locator(".hogar-row--tappable", has_text="Losartán 50 mg")
    expect(treatment.get_by_text("Quedan 7 (7 días)", exact=True)).to_be_visible()
    dose.get_by_role("button", name="Marcar como tomada").click()
    expect(treatment.get_by_text("Se acaba · Quedan 6 (6 días)")).to_be_visible()
    expect(week.get_by_text("5 de 7 tomas · 1 omitida")).to_be_visible()

    # A new box: the warning goes away
    treatment.click()
    rosa.get_by_label("Cuántas quedan").fill("36")
    rosa.get_by_role("button", name="Guardar").click()
    expect(treatment.get_by_text("Quedan 36 (36 días)", exact=True)).to_be_visible()
    if path := os.environ.get("HEALTH_SHOT"):
        rosa.screenshot(path=path, full_page=True)
