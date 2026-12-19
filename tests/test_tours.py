"""
The guided tours (app/tours.py): every step lights up an element some page
really marks, and no tour sends a person to a page their role can't open.
(The browser tests in e2e/test_tours.py walk them for real.)
"""
import json
from dataclasses import asdict
from pathlib import Path

import pytest

from app import tours
from app.auth import home_page
from app.models import ROLE_ADMIN, ROLE_FAMILY, ROLE_HOUSEKEEPER, ROLE_MANAGER, ROLES
from app.ui_helpers import NAV_ITEMS

APP = Path(__file__).resolve().parent.parent / "app"
SOURCES = "\n".join(p.read_text() for p in [APP / "ui_helpers.py", *(APP / "pages").glob("*.py")])

# The pages each role may open (the guards in app/main.py)
PAGES = {
    ROLE_HOUSEKEEPER: {"/tasks", "/groceries", "/feedback", "/help", "/health"},
    ROLE_MANAGER: {"/tasks", "/tasks/new", "/tasks/all", "/groceries", "/review", "/stats",
                   "/days-off", "/help", "/health"},
    ROLE_ADMIN: {"/tasks", "/tasks/new", "/tasks/all", "/groceries", "/review", "/stats",
                 "/days-off", "/users", "/help", "/health"},
    ROLE_FAMILY: {"/tasks", "/groceries", "/help", "/health"},
}


def user(role):
    return {"id": 1, "name": "Rosa", "role": role}


def all_steps(role):
    return tours.full_tour(user(role)).steps


@pytest.mark.parametrize("role", ROLES)
def test_every_lit_element_is_marked_on_a_page(role):
    for step in all_steps(role):
        if step.target is None:
            continue
        if step.target.startswith("nav-"):
            # The bottom tabs are marked from their page: /groceries → nav-groceries
            assert f"/{step.target[4:]}" in [page for _, _, page in NAV_ITEMS.values()], step.target
        else:
            assert f'"{step.target}"' in SOURCES, f"no page marks {step.target!r} (tour_target)"


@pytest.mark.parametrize("role", ROLES)
def test_tours_only_go_to_pages_the_role_can_open(role):
    for step in all_steps(role):
        if step.page:
            assert step.page in PAGES[role], (role, step.title, step.page)


@pytest.mark.parametrize("role", ROLES)
def test_tabs_in_a_tour_are_the_roles_own(role):
    from app.ui_helpers import NAV_BY_ROLE
    tabs = {f"nav-{NAV_ITEMS[key][2].strip('/')}" for key in NAV_BY_ROLE[role]}
    for step in all_steps(role):
        if step.target and step.target.startswith("nav-"):
            assert step.target in tabs, (role, step.target)


@pytest.mark.parametrize("role", ROLES)
def test_the_full_tour_starts_at_home_with_a_greeting(role):
    tour = tours.full_tour(user(role))
    first, last = tour.steps[0], tour.steps[-1]
    assert first.page == home_page(role) and first.target is None
    assert "Rosa" in first.title and first.back_label == "Ahora no"
    assert last.target is None and last.next_label == "Terminar"
    # The welcome says how long it takes; keep it honest
    assert len(tour.steps) <= 30


@pytest.mark.parametrize("role", ROLES)
def test_topics_have_their_own_keys_and_can_be_found(role):
    keys = [t.key for t in tours.topics(role)]
    assert len(keys) == len(set(keys)) and tours.FULL not in keys
    for key in keys:
        assert tours.find(user(role), key).key == key
    assert tours.find(user(role), tours.FULL).key == tours.FULL
    assert tours.find(user(role), "no-such-tour") is None


def test_steps_are_well_formed():
    for role in ROLES:
        for topic in tours.topics(role):
            assert topic.steps and topic.title and topic.description and topic.icon
            for step in topic.steps:
                assert step.title.strip() and step.text.strip()
                if step.tap or step.menu or step.part:
                    assert step.target, step.title  # there must be something to tap or light up
                if step.menu:
                    assert step.target == "account-menu"
                assert step.place in (None, "bottom")
                json.dumps(asdict(step))  # sent to the browser as JSON


def test_a_topic_opened_from_any_page_finds_its_first_page():
    # A topic starts from /help, so its first step must name its page,
    # or light something that is on every page (a tab, the avatar).
    for role in ROLES:
        for topic in tours.topics(role):
            first = topic.steps[0]
            assert first.page or first.target == "avatar" or first.target.startswith("nav-"), topic.key


# ---------- The housekeeper and family members only learn about what they can do ----------

# Things only admins and managers can do or see. None of them may appear in
# the tours or news of the housekeeper or of a family member. (Lowercase "días libres" is fine: she sees
# them in the week view, she just can't mark them.)
NOT_FOR_THE_HOUSEKEEPER = [
    "Revisión", "Estadísticas", "Usuarios", "Días libres", "Todas las tareas",
    "Administrar", "asígna", "foto nueva", "fotos nuevas", "contraseña", "rol",
]


def _texts_for(role):
    from app import changelog
    for step in all_steps(role):
        yield f"tour «{step.title}»", f"{step.title} {step.text} {step.missing or ''}"
    for topic in tours.topics(role):
        yield f"tema «{topic.title}»", f"{topic.title} {topic.description}"
    for entry in changelog.entries_for(role):
        yield f"novedad «{entry.title}»", f"{entry.title} {entry.text_for(role)}"


@pytest.mark.parametrize("role", [ROLE_HOUSEKEEPER, ROLE_FAMILY])
def test_they_are_not_shown_admin_features(role):
    import re
    for where, text in _texts_for(role):
        for word in NOT_FOR_THE_HOUSEKEEPER:
            assert not re.search(rf"\b{word}", text), f"{where} menciona «{word}»"
