"""
Demo data for the browser tests. It empties the database (in DATA_DIR) and
fills it with the same data every time:

  - Ana (admin), Marta (manager), Rosa (housekeeper), Leo (family); password "secret123";
    they've seen the guide and the news, so no dialog opens over the pages
  - daily and flexible tasks; "Lavar platos" already done today by Rosa
  - today's checks, drawn already (so tests don't depend on the random draw):
    photo tasks "Sacar la basura", "Regar plantas"; inspections
    "Barrer y trapear la sala", "Limpiar baños"
  - a grocery catalog, with Leche, Huevos, Tomates and Café on the list
  - Leo's own task, "Ordenar tu cuarto"; Marta's supplement "Vitamina D", shared

Run from the project root:  DATA_DIR=/some/tmp python e2e/seed.py
"""
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import bcrypt  # noqa: E402

from app import changelog, database  # noqa: E402
from app.database import Base, get_db, init_db  # noqa: E402
from app.household_scope import ALL_HOUSEHOLDS  # noqa: E402
from app.models import (  # noqa: E402
    ROLE_ADMIN, ROLE_FAMILY, ROLE_HOUSEKEEPER, ROLE_MANAGER, CheckDraw, GroceryItem, Task, TaskCheck,
    User,
)
from app.services.health_service import add_treatment  # noqa: E402
from app.services.check_service import KIND_INSPECTION, KIND_PHOTO, local_today  # noqa: E402
from app.services.grocery_service import add_to_active_list  # noqa: E402
from app.services.task_service import complete_task  # noqa: E402

PASSWORD = "secret123"

USERS = [("Ana", ROLE_ADMIN, "indigo"), ("Marta", ROLE_MANAGER, "teal"), ("Rosa", ROLE_HOUSEKEEPER, "orange"),
         ("Leo", ROLE_FAMILY, "green")]

TASKS = [
    ("Barrer y trapear la sala", "Incluye debajo del sofá", "daily", {}),
    ("Lavar platos", "", "daily", {}),
    ("Tender camas", "", "daily", {}),
    ("Limpiar baños", "Inodoro, lavamanos y espejo", "daily", {}),
    ("Sacar la basura", "", "daily", {}),
    ("Regar plantas", "", "daily", {}),
    ("Limpiar refrigerador", "Tirar lo vencido", "weekly_any", {}),
    ("Lavar cortinas", "", "monthly_any", {}),
    ("Limpiar ventanas", "", "every_x_days", {"days": 10}),
]

CATALOG = [("Tortillas", "Despensa", 30), ("Leche", "Carnes y Lácteos", 20),
           ("Huevos", "Carnes y Lácteos", 18), ("Café", "Despensa", 15), ("Tomates", "Frescos", 12),
           ("Pan dulce", "Panadería", 9), ("Aguacates", "Frescos", 8), ("Detergente", "Limpieza del Hogar", 5)]
ON_THE_LIST = ["Leche", "Huevos", "Tomates", "Café"]

TODAYS_CHECKS = [(KIND_PHOTO, "Sacar la basura"), (KIND_PHOTO, "Regar plantas"),
                 (KIND_INSPECTION, "Barrer y trapear la sala"), (KIND_INSPECTION, "Limpiar baños")]


def empty_database():
    init_db()
    with get_db(ALL_HOUSEHOLDS) as db:
        for table in reversed(Base.metadata.sorted_tables):
            # household 1 comes with every database (migration 0009)
            db.execute(table.delete() if table.name != "households" else table.delete().where(table.c.id != 1))
    shutil.rmtree(database.PHOTOS_DIR, ignore_errors=True)


def seed():
    empty_database()
    password_hash = bcrypt.hashpw(PASSWORD.encode(), bcrypt.gensalt(rounds=4)).decode()
    today = local_today()
    with get_db(1) as db:
        users = {}
        for name, role, color in USERS:
            users[name] = User(name=name, role=role, avatar_color=color, is_active=True,
                               password_hash=password_hash, news_seen=changelog.latest_id())
            db.add(users[name])
        tasks = {}
        for name, description, frequency_type, config in TASKS:
            tasks[name] = Task(name=name, description=description, frequency_type=frequency_type,
                               frequency_config=config, is_active=True)
            db.add(tasks[name])
        db.add_all(GroceryItem(name=n, category=c, purchase_count=count) for n, c, count in CATALOG)
        db.flush()

        complete_task(db, tasks["Lavar platos"].id, users["Rosa"].id)
        db.add(CheckDraw(day=today))
        slots = {KIND_PHOTO: 0, KIND_INSPECTION: 0}
        for kind, task_name in TODAYS_CHECKS:
            slots[kind] += 1
            db.add(TaskCheck(day=today, kind=kind, slot=slots[kind], task_id=tasks[task_name].id))
        for item in ON_THE_LIST:
            add_to_active_list(db, item, users["Rosa"].id)

        db.add(Task(name="Ordenar tu cuarto", description="", frequency_type="daily", frequency_config={},
                    is_active=True, assigned_to_user_id=users["Leo"].id))
        add_treatment(db, users["Marta"].id, name="Vitamina D", dose="1 cápsula", schedule="Diario",
                      kind="supplement")


if __name__ == "__main__":
    seed()
