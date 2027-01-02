"""The Salud tab: your own entries, what the others see, and your agent's key (data: e2e/seed.py)."""
import re

from playwright.sync_api import expect

from actions import open_page, wait_until_connected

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
    rosa.get_by_role("button", name="Suplementos").click()
    expect(rosa.get_by_text("Vitamina D")).to_be_visible()  # Marta shares hers
    rosa.get_by_role("button", name="Tratamientos").click()

    rosa.get_by_role("button", name="Agregar tratamiento").click()
    rosa.get_by_label("Medicina o tratamiento").fill("Metformina 850 mg")
    rosa.get_by_label("Dosis").fill("1 tableta")
    rosa.get_by_text("Solo para mí (la casa no lo ve)").click()
    rosa.get_by_role("button", name="Guardar").click()
    mine = rosa.locator(".hogar-row", has_text="Metformina 850 mg")
    expect(mine).to_be_visible()
    expect(mine.get_by_text("Privado")).to_be_visible()

    ana = open_app("Ana")
    open_page(ana, base_url + "/health")
    expect(ana.get_by_text("Dolencias activas")).to_be_visible()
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

    # Marta's agent, with her own key, notes an ailment through the MCP server's tools
    script = (
        "from app.database import get_db\n"
        "from app.models import User\n"
        "from app.services.agent_key_service import create_key\n"
        "from app import mcp_server as ms\n"
        "from types import SimpleNamespace\n"
        "with get_db(1) as db:\n"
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


def test_treatments_and_supplements_each_have_their_half(open_app, base_url):
    rosa = open_app("Rosa")
    open_page(rosa, base_url + "/health")
    treatments, supplements = (rosa.locator(".hogar-toggle").first.get_by_role("button", name=name)
                               for name in ("Tratamientos", "Suplementos"))
    doses = rosa.locator("[data-dose]")
    for half, button, label, name in [
        (treatments, "Agregar tratamiento", "Medicina o tratamiento", "Losartán 50 mg"),
        (supplements, "Agregar suplemento", "Suplemento", "Magnesio 400 mg"),
    ]:
        half.click()
        rosa.get_by_role("button", name=button).click()
        rosa.get_by_role("textbox", name=label).fill(name)
        rosa.get_by_label("Horas de las tomas").fill("0:00")
        rosa.get_by_role("button", name="Guardar").click()
        expect(doses).to_have_count(1)  # only this half's
        expect(doses).to_contain_text(name)
    expect(rosa.get_by_text("Dolencias activas")).to_have_count(0)

    # The switch says what's due in the half that isn't in sight, too
    expect(treatments).to_have_text("Tratamientos (1)")
    doses.get_by_role("button", name="Marcar como tomada").click()
    expect(supplements).to_have_text("Suplementos")

    # Moving one to the other kind takes it to the other half
    rosa.locator(".hogar-row--tappable", has_text="Magnesio").click()
    rosa.get_by_role("button", name="Tratamiento médico").click()
    rosa.get_by_role("button", name="Guardar").click()
    expect(doses).to_have_count(0)
    treatments.click()
    expect(doses).to_have_count(2)
    expect(rosa.get_by_text("Dolencias activas")).to_be_visible()

    # A notification about a supplement opens on them
    marta = open_app("Marta")
    open_page(marta, base_url + "/health?view=supplement")
    expect(marta.locator(".hogar-row--tappable", has_text="Vitamina D")).to_be_visible()


def test_an_ailment_keeps_what_was_taken_for_it(open_app, base_url):
    rosa = open_app("Rosa")
    open_page(rosa, base_url + "/health")
    rosa.get_by_role("button", name="Anotar una dolencia").click()
    rosa.get_by_label("¿Qué sientes o tienes?").fill("Gripe")
    rosa.get_by_label("Desde").fill("2025-02-03")
    rosa.get_by_role("button", name="Guardar").click()
    current, past = rosa.locator("[data-ailment=current]"), rosa.locator("[data-ailment=past]")
    expect(current.get_by_text("Activa")).to_be_visible()

    # It's over: it goes to the past ones
    current.click()
    rosa.get_by_label("Hasta (vacío: todavía sigue)").fill("2025-02-10")
    rosa.get_by_role("button", name="Guardar").click()
    expect(rosa.get_by_text("Dolencias pasadas")).to_be_visible()
    expect(past.get_by_text("Ya pasó")).to_be_visible()
    expect(current).to_have_count(0)

    # Its medicine, noted afterwards: with no treatments yet, a new one, on the ailment's dates
    past.get_by_role("button", name="Anexar tratamiento").click()
    expect(rosa.locator(".q-dialog")).to_have_count(1)  # not the ailment's form too
    expect(rosa.get_by_label("Desde")).to_have_value("2025-02-03")
    rosa.get_by_label("Medicina o tratamiento").fill("Oseltamivir 75 mg")
    rosa.get_by_label("Dosis").fill("1 cápsula")
    rosa.get_by_role("button", name="Guardar").click()
    taken = past.locator("[data-taken]")
    expect(taken).to_contain_text("Oseltamivir 75 mg")
    expect(taken).to_contain_text("1 cápsula · lunes 3 feb 2025 – lunes 10 feb 2025")
    expect(rosa.get_by_text("Tratamientos terminados (1)")).to_be_visible()

    # The same medicine for another ailment, chosen from the ones already noted
    rosa.get_by_role("button", name="Anotar una dolencia").click()
    rosa.get_by_label("¿Qué sientes o tienes?").fill("Fiebre")
    rosa.get_by_role("button", name="Guardar").click()
    current.get_by_role("button", name="Anexar tratamiento").click()
    rosa.get_by_label("Tratamientos ya anotados").click()
    rosa.get_by_role("option", name="Oseltamivir").click()
    rosa.keyboard.press("Escape")
    rosa.get_by_role("button", name="Guardar").click()
    expect(current.locator("[data-taken]")).to_contain_text("Oseltamivir 75 mg")
    expect(taken).to_have_count(1)

    # The others see it with the ailment
    ana = open_app("Ana")
    open_page(ana, base_url + "/health")
    expect(ana.locator("[data-ailment=current] [data-taken]")).to_contain_text("Oseltamivir 75 mg")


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
from app.services.health_service import add_ailment, add_treatment, own_health
words = "Amoxicilina con ácido clavulánico 875 mg / 125 mg en tabletas recubiertas"
one_word = "Paracetamol/Clorfenamina/Fenilefrina/Dextrometorfano"
with get_db(1) as db:
    users = {u.name: u for u in db.query(User)}
    for name in ("Rosa", "Marta"):
        for medicine in (words, one_word):
            add_treatment(db, users[name].id, name=medicine, dose=one_word, schedule="Cada 8 horas",
                          reason=one_word, dose_times="00:00")
        medicines, _ = own_health(db, users[name].id)
        add_ailment(db, users[name].id, treatment_ids=[t.id for t in medicines if t.kind == "medical"],
                    name="Otorrinolaringológicamente/inflamación/recurrente", severity=2,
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


def test_a_caregiver_follows_and_marks_the_doses(open_app, base_url):
    leo = open_app("Leo")
    open_page(leo, base_url + "/health")
    for name, private in [("Salbutamol", False), ("Diario secreto", True)]:
        leo.get_by_role("button", name="Agregar tratamiento").click()
        leo.get_by_label("Medicina o tratamiento").fill(name)
        leo.get_by_label("Horas de las tomas").fill("0:00")
        if private:
            leo.get_by_text("Solo para mí (la casa no lo ve)").click()
        leo.get_by_role("button", name="Guardar").click()
        expect(leo.locator("[data-dose]", has_text=name)).to_be_visible()

    ana = open_app("Ana")
    open_page(ana, base_url + "/health")
    expect(ana.get_by_text("Salbutamol")).to_be_visible()   # shared with the house
    expect(ana.get_by_text("A tu cuidado")).to_have_count(0)
    expect(ana.locator("[data-dose]")).to_have_count(0)     # but not his doses

    # Leo names Ana; her page follows by itself, though he hides his information
    leo.get_by_role("button", name="Elegir quién me cuida").click()
    leo.get_by_label("Persona").click()
    leo.get_by_role("option", name="Ana").click()
    leo.get_by_role("button", name="Guardar").click()
    expect(leo.locator("[data-caregiver]", has_text="Ana")).to_be_visible()
    leo.get_by_role("switch").click()
    expect(leo.get_by_text("Ahora solo la ven tú y quien te cuida.")).to_be_visible()

    expect(ana.get_by_text("Tomas de hoy de Leo")).to_be_visible(timeout=SOON)
    expect(ana.get_by_text("A tu cuidado")).to_be_visible()
    expect(ana.get_by_text("Diario secreto")).to_have_count(0)
    dose = ana.locator("[data-dose$='-00:00']")
    dose.get_by_role("button", name="Marcar como tomada").click()
    expect(dose.get_by_text("la marcó Ana")).to_be_visible()
    expect(leo.locator("[data-dose]", has_text="la marcó Ana")).to_be_visible(timeout=SOON)

    ana.get_by_role("button", name="Anotar una toma").click()
    ana.get_by_role("button", name="Anotar", exact=True).click()
    expect(ana.locator("[data-dose$='-extra']")).to_be_visible()

    # She can skip one too, and count what's left
    dose.get_by_role("button", name="Deshacer toma").click()
    dose.get_by_role("button", name="Omitir toma").click()
    expect(dose.get_by_text("Omitida · la marcó Ana")).to_be_visible()
    expect(ana.get_by_text("Últimos 7 días de Leo")).to_be_visible()
    ana.get_by_role("button", name="Anotar cuántas quedan").click()
    ana.get_by_label("Cuántas quedan", exact=True).last.fill("3")
    ana.get_by_role("button", name="Guardar").click()
    expect(ana.get_by_text("Se acaba · Quedan 3 (3 días)")).to_be_visible()

    # Leo changes his mind
    leo.get_by_role("button", name="Quitar cuidador").click()
    leo.get_by_role("button", name="Quitar", exact=True).click()
    expect(leo.locator("[data-caregiver]")).to_have_count(0)
    expect(ana.get_by_text("Tomas de hoy de Leo")).to_have_count(0, timeout=SOON)
    expect(ana.get_by_text("Salbutamol")).to_have_count(0)


A_WEEK_OF_DOSES = """
from datetime import datetime, timedelta
from app.database import get_db
from app.models import User
from app.services import health_service as hs
today = hs.local_today()
with get_db(1) as db:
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


def test_adding_a_person_who_does_not_use_the_app(open_app, base_url):
    rosa = open_app("Rosa")
    open_page(rosa, base_url + "/health")
    rosa.get_by_role("button", name="Agregar a una persona").click()
    rosa.get_by_label("Nombre").fill("Tomás")
    rosa.get_by_role("button", name="Guardar").click()
    expect(rosa.get_by_text("A tu cuidado", exact=True)).to_be_visible()

    # His treatment, from her account
    rosa.get_by_role("button", name="Tratamiento", exact=True).click()
    expect(rosa.get_by_text("Nuevo tratamiento de Tomás")).to_be_visible()
    expect(rosa.get_by_text("Solo para mí (la casa no lo ve)")).to_be_hidden()
    rosa.get_by_label("Medicina o tratamiento").fill("Salbutamol")
    rosa.get_by_label("Horas de las tomas").fill("0:00")
    rosa.get_by_role("button", name="Guardar").click()
    expect(rosa.get_by_text("Tomas de hoy de Tomás")).to_be_visible()
    dose = rosa.locator("[data-dose$='-00:00']")
    dose.get_by_role("button", name="Marcar como tomada").click()
    expect(dose.get_by_text("Tomada a las")).to_be_visible()

    # Changing it
    rosa.locator(".hogar-row--tappable", has_text="Salbutamol").click()
    rosa.get_by_label("Dosis").fill("2 inhalaciones")
    rosa.get_by_role("button", name="Guardar").click()
    expect(rosa.locator(".hogar-row--tappable", has_text="2 inhalaciones")).to_be_visible()

    # Nobody else sees him in Salud, until Rosa adds Marta
    marta = open_app("Marta")
    open_page(marta, base_url + "/health")
    expect(marta.get_by_text("Agregar a una persona")).to_be_visible()
    expect(marta.get_by_text("Salbutamol")).to_have_count(0)
    rosa.get_by_role("button", name="Editar perfil").click()
    rosa.get_by_label("Agregar a otro cuidador").click()
    rosa.get_by_role("option", name="Marta").click()
    expect(marta.get_by_text("Tomas de hoy de Tomás")).to_be_visible(timeout=SOON)

    # He isn't an account
    login = open_app()
    expect(login.get_by_text("Rosa")).to_be_visible()
    expect(login.get_by_text("Tomás")).to_have_count(0)
    ana = open_app("Ana")
    open_page(ana, base_url + "/users")
    expect(ana.get_by_text("A cuidado, sin cuenta")).to_be_visible()


SOME_READINGS = """
from datetime import datetime, timedelta
from app.database import get_db
from app.models import User
from app.services import health_service as hs, vitals_service as vs
from app.services.task_service import LOCAL_TZ
now = datetime.now(LOCAL_TZ)
with get_db(1) as db:
    ids = {u.name: u.id for u in db.query(User)}
    hs.add_caregiver(db, ids["Leo"], ids["Ana"])
    for days, high, low in ((20, 142, 91), (12, 138, 88), (5, 131, 85), (1, 128, 82)):
        vs.add_reading(db, ids["Leo"], "pressure", high, low, at=now - timedelta(days=days))
"""


def test_vital_signs_and_their_chart(open_app, base_url):
    import subprocess
    import sys

    from conftest import ENV, ROOT

    subprocess.run([sys.executable, "-c", SOME_READINGS], env=ENV, check=True, cwd=ROOT)
    ana = open_app("Ana")
    open_page(ana, base_url + "/health")
    pressure = ana.locator("[data-vital=pressure]")
    expect(pressure).to_contain_text("128/82 mmHg")
    leo = open_app("Leo")
    open_page(leo, base_url + "/health")

    # His caregiver measures it, and he sees it by himself
    ana.get_by_role("button", name="Medición", exact=True).click()
    expect(ana.get_by_text("Anotar una medición de Leo")).to_be_visible()
    ana.get_by_label("Alta (sistólica)").fill("80")
    ana.get_by_label("Baja (diastólica)").fill("125")
    ana.get_by_role("button", name="Guardar").click()
    expect(ana.get_by_text("tiene que ser mayor")).to_be_visible()
    ana.get_by_label("Alta (sistólica)").fill("125")
    ana.get_by_label("Baja (diastólica)").fill("80")
    ana.get_by_role("button", name="Guardar").click()
    expect(pressure).to_contain_text("125/80 mmHg")
    expect(leo.locator("[data-vital=pressure]")).to_contain_text("125/80 mmHg", timeout=SOON)

    # The chart, and the readings: she only changes the one she noted
    pressure.click()
    ana.wait_for_url("**/health/vitals?*")
    wait_until_connected(ana)
    expect(ana.locator(".nicegui-echart canvas")).to_be_visible()
    expect(ana.locator("[data-reading]")).to_have_count(5)
    expect(ana.locator("[data-reading].hogar-row--tappable")).to_have_count(1)
    ana.get_by_role("button", name="Peso").click()
    expect(ana.get_by_text("Aún no hay mediciones")).to_be_visible()

    # He notes a weight in pounds, and deletes hers
    leo.get_by_role("button", name="Anotar una medición").click()
    leo.get_by_label("Qué mides").click()
    leo.get_by_role("option", name="Peso").click()
    leo.get_by_label("Peso", exact=True).fill("150,5")
    leo.get_by_role("button", name="lb").click()
    leo.get_by_role("button", name="Guardar").click()
    expect(leo.locator("[data-vital=weight]")).to_contain_text("150,5 lb")
    expect(ana.locator("[data-reading]")).to_contain_text("150,5 lb", timeout=SOON)
    leo.locator("[data-vital=pressure]").click()
    leo.locator("[data-reading]", has_text="la anotó Ana").click()
    leo.get_by_role("button", name="Borrar").click()
    # By its text: the form behind it has a "Borrar" too, and is the last dialog until this one opens
    confirm = leo.locator(".q-dialog", has_text="¿Borrar esta medición?")
    confirm.get_by_role("button", name="Borrar").click()
    expect(leo.locator("[data-reading]")).to_have_count(4)

    # The rest of the house doesn't get there, even with the address
    rosa = open_app("Rosa")
    rosa.goto(ana.url)
    rosa.wait_for_url("**/health")
