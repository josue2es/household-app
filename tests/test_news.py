"""
The news ("Novedades") and what each person has seen:
app/changelog.py, app/onboarding.py and users.news_seen.
(The guided tour is tested in test_tours.py.)
"""
from datetime import date

from app import auth, changelog
from app.changelog import CHANGELOG, Entry
from app.database import get_db
from app.models import ROLE_ADMIN, ROLE_HOUSEKEEPER, ROLE_MANAGER, ROLES, User
from app.services.user_service import mark_news_seen


# ---------- The changelog is well formed (fails when an entry is added wrongly) ----------

def test_ids_go_up_by_one_from_the_bottom():
    # Newest first: the top entry has the highest id, and none is repeated or skipped.
    ids = [entry.id for entry in CHANGELOG]
    assert ids == list(range(len(CHANGELOG), 0, -1))


def test_dates_are_newest_first_and_not_in_the_future():
    days = [entry.day for entry in CHANGELOG]
    assert days == sorted(days, reverse=True)
    assert all(isinstance(day, date) for day in days)
    assert max(days) <= date(2100, 1, 1)


def test_every_entry_has_text_and_known_roles():
    for entry in CHANGELOG:
        assert entry.title.strip() and entry.icon.strip()
        assert entry.roles and set(entry.roles) <= set(ROLES), entry.title
        for role in entry.roles:
            assert entry.text_for(role).strip(), (entry.title, role)


def test_a_text_per_role_covers_exactly_the_roles_that_see_it():
    for entry in CHANGELOG:
        if isinstance(entry.text, dict):
            assert set(entry.text) == set(entry.roles), entry.title


def test_links_go_to_a_page_of_the_app():
    for entry in CHANGELOG:
        if entry.link:
            label, url = entry.link
            assert label.strip() and url.startswith("/"), entry.title


# ---------- Who sees what ----------

def test_entries_are_filtered_by_role(monkeypatch):
    monkeypatch.setattr(changelog, "CHANGELOG", [
        Entry(3, date(2026, 12, 3), "Para todos", "…"),
        Entry(2, date(2026, 12, 2), "Solo admins", "…", roles=(ROLE_ADMIN,)),
        Entry(1, date(2026, 12, 1), "Viejo", "…"),
    ])
    assert [e.id for e in changelog.entries_for(ROLE_ADMIN)] == [3, 2, 1]
    assert [e.id for e in changelog.entries_for(ROLE_HOUSEKEEPER)] == [3, 1]
    assert changelog.latest_id() == 3

    assert [e.id for e in changelog.unseen(ROLE_ADMIN, 1)] == [3, 2]
    assert [e.id for e in changelog.unseen(ROLE_HOUSEKEEPER, 2)] == [3]
    assert changelog.unseen(ROLE_MANAGER, 3) == []
    assert [e.id for e in changelog.unseen(ROLE_MANAGER, None)] == [3, 1]


def test_each_role_reads_its_own_text():
    entry = Entry(1, date(2026, 12, 1), "Doble", {ROLE_ADMIN: "Asígnala", ROLE_HOUSEKEEPER: "Es tuya"},
                  roles=(ROLE_ADMIN, ROLE_HOUSEKEEPER))
    assert entry.text_for(ROLE_ADMIN) == "Asígnala"
    assert entry.text_for(ROLE_HOUSEKEEPER) == "Es tuya"
    assert Entry(2, date(2026, 12, 1), "Simple", "Igual").text_for(ROLE_MANAGER) == "Igual"


def test_an_empty_changelog_has_nothing_new(monkeypatch):
    monkeypatch.setattr(changelog, "CHANGELOG", [])
    assert changelog.latest_id() == 0
    assert changelog.unseen(ROLE_ADMIN, None) == []


# ---------- What each person has seen ----------

def news_seen(user_id: int):
    with get_db() as db:
        return db.get(User, user_id).news_seen


def test_new_people_havent_seen_the_guide(users):
    assert news_seen(users[ROLE_HOUSEKEEPER]) is None


def test_marking_it_seen_never_goes_back(users):
    rosa = users[ROLE_HOUSEKEEPER]
    with get_db() as db:
        mark_news_seen(db, rosa, 5)
    assert news_seen(rosa) == 5
    with get_db() as db:
        mark_news_seen(db, rosa, 3)  # an older page, still open on another phone
    assert news_seen(rosa) == 5
    with get_db() as db:
        mark_news_seen(db, rosa, 0)
        mark_news_seen(db, 9999, 5)  # someone deleted meanwhile: nothing happens
    assert news_seen(rosa) == 5


def test_seeing_it_with_no_news_still_counts_as_seen(users):
    # With an empty changelog the guide must not open on every page.
    rosa = users[ROLE_HOUSEKEEPER]
    with get_db() as db:
        mark_news_seen(db, rosa, 0)
    assert news_seen(rosa) == 0


def test_the_logged_in_user_carries_what_they_have_seen(users):
    rosa = users[ROLE_HOUSEKEEPER]
    with get_db() as db:
        mark_news_seen(db, rosa, 2)
        user = db.get(User, rosa)
        assert auth._user_dict(user)["news_seen"] == 2
