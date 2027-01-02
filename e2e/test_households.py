"""Two families on one server: each has its own login page and sees only its own things."""
import subprocess
import sys

import pytest

from actions import open_page, select_user, wait_until_connected
from conftest import ENV, ROOT


@pytest.fixture
def perez() -> str:
    """A second family, with its own Ana. Returns the path of its login page."""
    code = ("from app import changelog; from app.database import get_db; from app.models import User\n"
            "from app.services.household_service import create_household\n"
            "home = create_household('Familia Pérez', 'Ana', 'perez-password')\n"
            "with get_db(home.id) as db: db.query(User).one().news_seen = changelog.latest_id()\n"
            "print(home.login_path)")
    return subprocess.run([sys.executable, "-c", code], env=ENV, check=True, cwd=ROOT, capture_output=True,
                          text=True).stdout.strip()


def log_in_as_ana(page):
    select_user(page, "Ana")
    page.locator("input[type=password]").fill("perez-password")
    page.locator("input[type=password]").press("Enter")
    page.wait_for_url("**/tasks")
    wait_until_connected(page)


def test_each_family_has_its_own_login_and_data(open_app, base_url, perez):
    page = open_app()  # a phone nobody has used: it must not show anyone's name
    page.get_by_text("¿Cuál es tu casa?").wait_for()
    assert page.locator("[data-user]").count() == 0
    page.get_by_label("Enlace o código de la casa").fill("no-existe")
    page.get_by_role("button", name="Continuar").click()
    page.get_by_text("No encontramos esa casa").wait_for()
    page.get_by_label("Enlace o código de la casa").fill(base_url + perez)
    page.get_by_role("button", name="Continuar").click()
    page.get_by_text("¿Quién eres?").wait_for()
    wait_until_connected(page)
    assert page.locator("[data-user]").all_inner_texts() == ["A\nAna"]

    log_in_as_ana(page)
    assert page.get_by_text("Lavar platos").count() == 0  # the first family's
    open_page(page, base_url + "/groceries")
    page.get_by_placeholder("Agregar artículo…").fill("Queso Pérez")
    page.get_by_placeholder("Agregar artículo…").press("Enter")
    page.locator(".q-page, body").get_by_text("Queso Pérez").first.wait_for()
    assert page.get_by_text("Tomates").count() == 0
    open_page(page, base_url + "/users")
    assert page.get_by_text("Marta").count() == 0
    page.get_by_role("button", name="Enlace de la casa").click()
    assert page.locator("[data-household-link]").inner_text() == base_url + perez


def test_logging_out_goes_back_to_the_familys_own_login(open_app, base_url, perez):
    page = open_app()
    open_page(page, base_url + perez)
    page.wait_for_url("**/login")
    wait_until_connected(page)
    log_in_as_ana(page)
    page.locator("[data-tour=account], header .q-avatar").first.click()
    page.get_by_text("Cerrar sesión").click()
    page.wait_for_url("**/login")
    page.locator("[data-user='Ana']").wait_for()
    assert page.locator("[data-user]").count() == 1
