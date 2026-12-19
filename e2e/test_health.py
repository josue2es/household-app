"""The Salud tab: your own entries, what the others see, and your agent's key (data: e2e/seed.py)."""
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
