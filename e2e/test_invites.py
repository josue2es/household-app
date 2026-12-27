"""An admin invites someone with a link, and they create their own account."""
import re

from playwright.sync_api import expect

from actions import open_page


def make_link(ana, base_url) -> str:
    open_page(ana, base_url + "/users")
    ana.get_by_role("button", name="Invitar con un enlace").click()
    ana.get_by_label("¿Para quién es?").fill("Carmen, cuidadora")
    ana.get_by_role("button", name="Crear enlace").click()
    link = ana.locator("[data-invite-link]")
    expect(link).to_have_text(re.compile(re.escape(base_url) + r"/invite/\S{40,}$"))
    text = link.inner_text()
    ana.get_by_role("button", name="Listo").click()
    expect(ana.locator("[data-invite]", has_text="Carmen, cuidadora")).to_be_visible()
    return text


def test_someone_creates_their_account_with_the_link(open_app, base_url):
    ana = open_app("Ana")
    link = make_link(ana, base_url)
    open_page(ana, link)  # she's already in: it isn't used up
    expect(ana.get_by_text("Aquí ya entró Ana.")).to_be_visible()

    carmen = open_app()
    open_page(carmen, link)
    carmen.get_by_label("Tu nombre").fill("Carmen")
    carmen.get_by_label("Contraseña", exact=True).fill("clave-larga")
    carmen.get_by_label("Repetir contraseña").fill("otra")
    carmen.get_by_role("button", name="Crear mi cuenta").click()
    expect(carmen.get_by_text("Las contraseñas no coinciden")).to_be_visible()
    carmen.get_by_label("Repetir contraseña").fill("clave-larga")
    carmen.get_by_role("button", name="Crear mi cuenta").click()
    carmen.wait_for_url(re.compile(r"/tasks$"))

    other = open_app()
    open_page(other, link)
    expect(other.get_by_text("Este enlace ya no sirve")).to_be_visible()


def test_a_cancelled_link_stops_working(open_app, base_url):
    ana = open_app("Ana")
    link = make_link(ana, base_url)
    ana.get_by_role("button", name="Anular invitación").click()
    ana.get_by_role("button", name="Anular", exact=True).click()
    expect(ana.locator("[data-invite]")).to_have_count(0)
    page = open_app()
    open_page(page, link)
    expect(page.get_by_text("Este enlace ya no sirve")).to_be_visible()
    expect(page.get_by_label("Tu nombre")).to_have_count(0)
