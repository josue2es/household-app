"""
The households (families) this server has: each with its own people, tasks,
shopping list and health information (see app/household_scope.py).

Whoever runs the server adds and deletes them with the Admin CLI: there's no
open sign-up, because every new one means keeping other people's health
information. With more than one, the login page can't show everybody's name,
so each household has its own address, /casa/<its code>.
"""
import logging
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import delete

from app.database import Base, get_db
from app.household_scope import ALL_HOUSEHOLDS, INFO_KEY, household_scope
from app.models import DEFAULT_HOUSEHOLD_ID, Household, TaskCheck
from app.services.photo_service import delete_photo
from app.services.user_service import create_first_admin, next_user_id, remember_deleted_id

log = logging.getLogger("household.households")

MAX_NAME = 100  # the column's size in app/models.py


@dataclass(frozen=True)
class HouseholdInfo:
    id: int
    name: str
    code: str

    @property
    def login_path(self) -> str:
        """Its own login page: open to whoever has the link, and remembered by their phone."""
        return f"/casa/{self.code}"


def list_households() -> list[HouseholdInfo]:
    """All of them, the first one first."""
    with get_db(ALL_HOUSEHOLDS) as db:
        return [HouseholdInfo(h.id, h.name, h.invite_code) for h in db.query(Household).order_by(Household.id)]


def get_household(household_id: int) -> HouseholdInfo:
    return next(h for h in list_households() if h.id == household_id)


def find_by_code(code: str | None) -> HouseholdInfo | None:
    """The household of this code, or of a pasted link that ends in it."""
    code = (code or "").strip().rstrip("/").rsplit("/", 1)[-1]
    return next((h for h in list_households() if h.code == code), None)


def login_household(code: str | None) -> HouseholdInfo | None:
    """
    Whose login page a phone that remembers this code sees. None: it has to
    ask for the code. A server with a single household never asks.
    """
    households = list_households()
    return households[0] if len(households) == 1 else find_by_code(code)


def _clean_name(name: str) -> str:
    name = name.strip()
    if not name:
        raise ValueError("Escribe el nombre de la casa")
    if len(name) > MAX_NAME:
        raise ValueError(f"El nombre puede tener hasta {MAX_NAME} caracteres")
    return name


def create_household(name: str, admin_name: str, admin_password: str) -> HouseholdInfo:
    """A new household with its first admin: both or, if anything's wrong (ValueError), neither."""
    with get_db(ALL_HOUSEHOLDS) as db:
        first = db.get(Household, DEFAULT_HOUSEHOLD_ID)
        household = Household(name=_clean_name(name), timezone=first.timezone)
        db.add(household)
        db.flush()
        info = HouseholdInfo(household.id, household.name, household.invite_code)
        db.info[INFO_KEY] = info.id  # from here on, this session is the new household's
        with household_scope(info.id):
            create_first_admin(db, admin_name, admin_password)
    return info


def rename_household(household_id: int, name: str) -> None:
    with get_db(ALL_HOUSEHOLDS) as db:
        db.get(Household, household_id).name = _clean_name(name)


def delete_household(household_id: int) -> None:
    """
    Delete a household with everything it has, photos included. Not the first
    one: the server's shared key is its, and it remembers the deleted ids.
    """
    if household_id == DEFAULT_HOUSEHOLD_ID:
        raise ValueError("La primera casa no se puede borrar")
    with get_db(ALL_HOUSEHOLDS) as db:
        photos = [path for (path,) in db.query(TaskCheck.photo_path)
                  .filter(TaskCheck.household_id == household_id, TaskCheck.photo_path.isnot(None))]
        last_user_id = next_user_id(db) - 1
        for table in reversed(Base.metadata.sorted_tables):  # first the rows that point to others
            if "household_id" in table.c:
                db.execute(delete(table).where(table.c.household_id == household_id))
        db.execute(delete(Household).where(Household.id == household_id))
        db.info[INFO_KEY] = DEFAULT_HOUSEHOLD_ID
        with household_scope(DEFAULT_HOUSEHOLD_ID):
            remember_deleted_id(db, last_user_id)
            db.flush()
    # Only once the deletion is saved
    for path in photos:
        delete_photo(path)


def for_each_household(job: Callable, *args) -> None:
    """
    Run a background job (a reminder...) once per household, with its data.
    If it fails for one, the others still get theirs.
    """
    for household in list_households():
        try:
            with household_scope(household.id):
                job(*args)
        except Exception:
            log.exception("%s failed for household %d", job.__name__, household.id)
