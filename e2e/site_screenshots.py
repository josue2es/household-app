"""
Take the screenshots of the website (docs/index.html) again.

It starts the real app on a throwaway database with a made-up family and
saves each picture in docs/img/. Your data/ folder is never touched. Run it
when a page of the app changes its look, from the project root:

    uv run playwright install chromium   # once
    uv run python e2e/site_screenshots.py

If a Chromium is already installed elsewhere, point to it with
PLAYWRIGHT_CHROMIUM_EXECUTABLE, as in the browser tests.
"""
import io
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "img"
sys.path.insert(0, str(ROOT))

# Both must be set before anything of the app is imported.
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="household-site-")
os.environ["GEMINI_API_KEY"] = "not-used"  # only so that the camera button shows

# The pictures are always taken at about 10 in the morning of the made-up
# home, whatever the time here: we give the app the time zone where it's 10.
_now = datetime.now(timezone.utc)
_offset = 10 - _now.hour
TZ_HOURS = _offset if _offset >= -12 else _offset + 24

from app.services import task_service  # noqa: E402

task_service.LOCAL_TZ = timezone(timedelta(hours=TZ_HOURS))

from PIL import Image  # noqa: E402
from playwright.sync_api import Browser, Page, sync_playwright  # noqa: E402

import seed as demo  # noqa: E402
from actions import log_in, open_page, wait_until_connected  # noqa: E402
from app import changelog  # noqa: E402
from app.database import get_db  # noqa: E402
from app.models import (  # noqa: E402
    ROLE_ADMIN, ROLE_FAMILY, ROLE_HOUSEKEEPER, ROLE_MANAGER, CheckDraw, DoseLog, GroceryItem, Task,
    TaskCheck, TaskLog, User, WorkShift,
)
from app.services import health_service as hs, vitals_service as vs  # noqa: E402
from app.services.check_service import KIND_INSPECTION, KIND_PHOTO, local_today  # noqa: E402
from app.services.grocery_service import add_to_active_list, get_active_list, set_note  # noqa: E402
from app.services.photo_service import save_photo  # noqa: E402

USERS = [("Ana", ROLE_ADMIN, "indigo"), ("Marta", ROLE_MANAGER, "teal"), ("Rosa", ROLE_HOUSEKEEPER, "orange"),
         ("Elena", ROLE_FAMILY, "purple"), ("Leo", ROLE_FAMILY, "green")]

DAILY = [("Tender camas", ""), ("Lavar platos", ""), ("Regar plantas", "Las del balcón también"),
         ("Barrer y trapear la sala", "Incluye debajo del sofá"), ("Limpiar baños", "Inodoro, lavamanos y espejo"),
         ("Preparar el almuerzo", "")]
FLEXIBLE = [("Limpiar refrigerador", "Tirar lo vencido", "weekly_any", {}),
            ("Lavar cortinas", "", "monthly_any", {})]

CATALOG = [("Tortillas", "Panadería", 30), ("Leche", "Carnes y Lácteos", 20), ("Huevos", "Carnes y Lácteos", 18),
           ("Café", "Despensa", 15), ("Tomates", "Frescos", 12), ("Pan dulce", "Panadería", 9),
           ("Aguacates", "Frescos", 8), ("Arroz", "Despensa", 7), ("Detergente", "Limpieza del Hogar", 5)]
ON_THE_LIST = [("Leche", "2 L, sin lactosa"), ("Huevos", ""), ("Tomates", ""), ("Aguacates", "Maduros"), ("Café", "")]

# Drawings that stand in for the photos taken with the phone.
PLANTS = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 600">
<rect width="800" height="600" fill="#f3dfc1"/><rect x="90" y="50" width="620" height="330" rx="8" fill="#fff"/>
<rect x="110" y="70" width="280" height="290" fill="#a9d8ee"/><rect x="410" y="70" width="280" height="290" fill="#a9d8ee"/>
<path d="M110 300q90-80 180-20t100-30V360H110zM410 280q120-60 280 10V360H410z" fill="#7fb98a"/>
<rect y="430" width="800" height="170" fill="#b9814f"/><rect y="430" width="800" height="16" fill="#d29b66"/>
<g stroke="#2f7d4a" stroke-width="9" fill="none"><path d="M200 400V200M200 330Q150 290 130 220M200 310Q250 270 275 210"/>
<path d="M600 400V230M600 340Q650 300 670 240M600 330Q550 290 535 240"/></g>
<g fill="#3d9a5c"><ellipse cx="200" cy="180" rx="30" ry="56"/><ellipse cx="122" cy="200" rx="26" ry="50" transform="rotate(-28 122 200)"/>
<ellipse cx="283" cy="192" rx="26" ry="50" transform="rotate(28 283 192)"/><ellipse cx="600" cy="205" rx="28" ry="50"/>
<ellipse cx="680" cy="222" rx="24" ry="44" transform="rotate(26 680 222)"/><ellipse cx="526" cy="222" rx="24" ry="44" transform="rotate(-26 526 222)"/></g>
<g fill="#57b877"><circle cx="370" cy="340" r="42"/><circle cx="420" cy="318" r="48"/><circle cx="462" cy="346" r="38"/></g>
<g fill="#f4f0ff"><circle cx="385" cy="322" r="11"/><circle cx="430" cy="300" r="11"/><circle cx="452" cy="342" r="11"/></g>
<path d="M145 390h110l-16 100h-78z" fill="#d9683f"/><path d="M215 390h40l-16 100h-24z" fill="#b94f2b"/>
<path d="M550 390h100l-14 100h-72z" fill="#e9e4da"/><path d="M615 390h35l-14 100h-21z" fill="#cfc7b8"/>
<path d="M360 380h115l-14 110h-87z" fill="#4c7fb5"/><path d="M440 380h35l-14 110h-21z" fill="#39669a"/></svg>"""
LIVING_ROOM = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 600">
<rect width="800" height="600" fill="#dfe7df"/><rect y="420" width="800" height="180" fill="#c99a6b"/>
<g stroke="#b78757" stroke-width="3"><path d="M0 470H800M0 530H800M150 420l-60 180M330 420l-20 180M500 420l20 180M670 420l60 180"/></g>
<path d="M480 420L620 600H760L600 420z" fill="#fff" opacity=".28"/>
<rect x="90" y="70" width="190" height="200" fill="#fff"/><rect x="104" y="84" width="162" height="172" fill="#b9e0f2"/><path d="M185 84v172M104 170h162" stroke="#fff" stroke-width="10"/>
<rect x="420" y="90" width="130" height="100" fill="#fff"/><rect x="434" y="104" width="102" height="72" fill="#f0b35a"/><circle cx="485" cy="146" r="20" fill="#d9683f"/>
<ellipse cx="400" cy="520" rx="270" ry="48" fill="#e9dcc6"/><rect x="170" y="290" width="440" height="110" rx="26" fill="#3f6f8f"/>
<rect x="140" y="340" width="500" height="110" rx="26" fill="#4f86a8"/><rect x="205" y="345" width="180" height="60" rx="14" fill="#6aa3c4"/><rect x="395" y="345" width="180" height="60" rx="14" fill="#6aa3c4"/>
<rect x="215" y="300" width="80" height="66" rx="12" fill="#f3c969" transform="rotate(-8 255 333)"/><rect x="500" y="300" width="80" height="66" rx="12" fill="#f1ebe0" transform="rotate(8 540 333)"/>
<rect x="172" y="450" width="18" height="26" fill="#6b4a2f"/><rect x="590" y="450" width="18" height="26" fill="#6b4a2f"/>
<path d="M700 460V230" stroke="#6b4a2f" stroke-width="8"/><path d="M655 235h90l-20-75h-50z" fill="#fbe7b2"/><rect x="670" y="455" width="60" height="10" rx="5" fill="#6b4a2f"/></svg>"""
BATHROOM = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 600">
<rect width="800" height="600" fill="#cfe6e6"/><g stroke="#fff" stroke-width="4"><path d="M0 90H800M0 180H800M0 270H800M0 360H800M100 0V440M200 0V440M300 0V440M400 0V440M500 0V440M600 0V440M700 0V440"/></g>
<rect y="440" width="800" height="160" fill="#8aa6ab"/><rect x="100" y="70" width="230" height="190" rx="14" fill="#fff"/><rect x="114" y="84" width="202" height="162" rx="8" fill="#e9f6fb"/><path d="M140 220L250 90h36L176 238z" fill="#fff"/>
<path d="M70 320h290q0 90-90 100H160Q70 410 70 320z" fill="#fff"/><path d="M270 420q90-10 90-100h-50q0 80-70 100z" fill="#e1e8ea"/><rect x="185" y="418" width="60" height="110" fill="#f3f6f7"/><path d="M205 320v-40h45v14" stroke="#8d9aa0" stroke-width="12" fill="none"/>
<rect x="505" y="230" width="190" height="130" rx="12" fill="#fff"/><rect x="495" y="222" width="210" height="22" rx="10" fill="#eef2f3"/><path d="M480 370h240q0 90-70 110v60H550v-60q-70-20-70-110z" fill="#fff"/><path d="M650 480q70-20 70-110h-46q0 80-54 110v60h30z" fill="#e1e8ea"/><rect x="470" y="356" width="260" height="22" rx="11" fill="#f5f8f9"/>
<rect x="400" y="250" width="60" height="120" rx="6" fill="#f0a35a"/><rect x="392" y="244" width="76" height="10" rx="5" fill="#8d9aa0"/></svg>"""


def local(day, hour: int, minute: int = 0) -> datetime:
    """That hour of the made-up home, as the database stores it (UTC, no time zone)."""
    at = datetime(day.year, day.month, day.day, hour, minute, tzinfo=task_service.LOCAL_TZ)
    return at.astimezone(timezone.utc).replace(tzinfo=None)


def seed_family(photos: dict[str, bytes]) -> None:
    """A made-up family: chores with eight weeks of history, checks, shopping list and health."""
    demo.empty_database()
    password_hash = demo.bcrypt.hashpw(demo.PASSWORD.encode(), demo.bcrypt.gensalt(rounds=4)).decode()
    today = local_today()
    with get_db(1) as db:
        users = {}
        for name, role, color in USERS:
            users[name] = User(name=name, role=role, avatar_color=color, is_active=True,
                               password_hash=password_hash, news_seen=changelog.latest_id())
            db.add(users[name])
        db.flush()
        ana, rosa, marta, elena, leo = (users[n] for n in ("Ana", "Rosa", "Marta", "Elena", "Leo"))

        # --- Chores, done almost every day for eight weeks ---
        start = local(today - timedelta(days=56), 7)
        tasks = {}
        for name, description, kind, config in [(n, d, "daily", {}) for n, d in DAILY] + FLEXIBLE:
            tasks[name] = Task(name=name, description=description, frequency_type=kind, frequency_config=config,
                               is_active=True, created_at=start)
            db.add(tasks[name])
        db.add(Task(name="Ordenar tu cuarto", description="", frequency_type="daily", frequency_config={},
                    is_active=True, assigned_to_user_id=leo.id))
        db.flush()
        for ago in range(1, 57):
            for i, (name, _) in enumerate(DAILY):
                # Skipped now and then, more often in the older weeks
                skipped = (ago * 7 + i * 3) % (29 if ago < 28 else 11) == 0 or (name == "Limpiar baños" and ago % 9 == 0)
                if not skipped:
                    db.add(TaskLog(task_id=tasks[name].id, user_id=rosa.id,
                                   completed_at=local(today - timedelta(days=ago), 9 + i)))
        for name, minute in [("Tender camas", 5), ("Lavar platos", 40), ("Regar plantas", 52)]:
            db.add(TaskLog(task_id=tasks[name].id, user_id=rosa.id, completed_at=local(today, 8, minute)))

        # The flexible ones were done last week and last month, so they aren't late
        for name, day in [("Limpiar refrigerador", today - timedelta(days=today.weekday() + 2)),
                          ("Lavar cortinas", today.replace(day=1) - timedelta(days=3))]:
            db.add(TaskLog(task_id=tasks[name].id, user_id=rosa.id, completed_at=local(day, 15)))

        # --- Hours: two weeks (Thursdays off), and today's entry ---
        for ago in range(1, 15):
            day = today - timedelta(days=ago)
            if day.weekday() != 3:
                db.add(WorkShift(user_id=rosa.id, started_at=local(day, 7, 52 + ago % 7),
                                 ended_at=local(day, 15 + ago % 2, 5 + ago % 11)))
        db.add(WorkShift(user_id=rosa.id, started_at=local(today, 7, 58)))

        # --- Photo checks: the past ones rated, today's half done ---
        def check(ago, kind, slot, task, photo=None, rating=None, comment=""):
            day = today - timedelta(days=ago)
            row = TaskCheck(day=day, kind=kind, slot=slot, task_id=tasks[task].id, comment=comment, rating=rating)
            db.add(row)
            db.flush()
            if photo:
                row.photo_path = save_photo(photos[photo], day, row.id)
                row.photo_by_user_id = (rosa if kind == KIND_PHOTO else marta).id
                row.photo_at = local(day, 8, 52)
            if rating:
                row.reviewed_by_user_id, row.reviewed_at = marta.id, local(day, 18)
                row.seen_at = None if ago == 1 else local(day, 19)

        for ago in range(0, 57):
            db.add(CheckDraw(day=today - timedelta(days=ago)))
        check(0, KIND_PHOTO, 1, "Regar plantas", "plants")
        check(0, KIND_PHOTO, 2, "Barrer y trapear la sala")
        check(0, KIND_INSPECTION, 1, "Limpiar baños")
        check(1, KIND_PHOTO, 1, "Barrer y trapear la sala", "living", 5, "Quedó impecable, gracias.")
        check(1, KIND_INSPECTION, 1, "Limpiar baños", "bathroom", 4, "Muy bien. Falta repasar el espejo.")
        for ago in range(3, 57, 3):
            check(ago, KIND_PHOTO, 1, "Regar plantas", None, 4 if ago > 30 or ago % 4 == 0 else 5)
            if ago > 35:
                check(ago, KIND_PHOTO, 2, "Limpiar baños", None, 3)

        # --- Shopping ---
        db.add_all(GroceryItem(name=n, category=c, purchase_count=count) for n, c, count in CATALOG)
        db.flush()
        for name, _ in ON_THE_LIST:
            add_to_active_list(db, name, rosa.id)
        db.flush()
        notes = dict(ON_THE_LIST)
        for entry in get_active_list(db):
            if notes.get(entry.item.name):
                set_note(db, entry.id, notes[entry.item.name])

        # --- Health: a grandmother and a child, both in Ana's care ---
        for person in (elena, leo):
            hs.add_caregiver(db, person.id, ana.id)
        month_ago = today - timedelta(days=30)
        pressure = hs.add_treatment(db, elena.id, name="Losartán 50 mg", dose="1 tableta", reason="Presión alta",
                                    schedule="Mañana y noche", dose_times="08:00, 20:00", reminders=True, stock=11,
                                    start_date=month_ago)
        sugar = hs.add_treatment(db, elena.id, name="Metformina 850 mg", dose="1 tableta", reason="Diabetes",
                                 schedule="Con el almuerzo", dose_times="12:30", reminders=True, start_date=month_ago)
        calcium = hs.add_treatment(db, elena.id, name="Calcio con vitamina D", dose="1 cápsula", kind="supplement",
                                   schedule="Con el desayuno", dose_times="08:00", start_date=month_ago)
        # Their last week: all taken, except one dose missed and one skipped
        for treatment in (pressure, sugar, calcium):
            treatment.dose_times_since = local(month_ago, 7)
            for ago in range(1, 7):
                for at in treatment.dose_times:
                    if (treatment, ago, at) == (pressure, 4, "20:00"):
                        continue
                    day, hour = today - timedelta(days=ago), int(at[:2])
                    db.add(DoseLog(treatment_id=treatment.id, user_id=elena.id, day=day, slot=at,
                                   taken_at=local(day, hour, 40), skipped=(treatment, ago) == (sugar, 2)))
        for treatment in (pressure, calcium):
            hs.take_dose(db, elena.id, treatment.id, "08:00").taken_at = local(today, 8, 4)
        hs.add_ailment(db, elena.id, name="Dolor de rodilla", severity=1, started_on=today - timedelta(days=3))
        # A past ailment, with what the doctor prescribed for it
        cough = hs.add_ailment(db, elena.id, name="Bronquitis", severity=2, notes="Con el jarabe durmió mejor.",
                               started_on=today - timedelta(days=80), ended_on=today - timedelta(days=68))
        for name, dose, schedule, days in [("Azitromicina 500 mg", "1 tableta", "Una al día", 3),
                                           ("Ambroxol jarabe", "10 ml", "Cada 8 horas", 7)]:
            hs.add_treatment(db, elena.id, name=name, dose=dose, schedule=schedule, ailment_ids=[cough.id],
                             start_date=today - timedelta(days=78), end_date=today - timedelta(days=78 - days))
        antibiotic = hs.add_treatment(db, leo.id, name="Amoxicilina 250 mg", dose="5 ml", reason="Infección de garganta",
                         schedule="Cada 8 horas, por 7 días", start_date=today - timedelta(days=2),
                         end_date=today + timedelta(days=4), dose_times="06:00, 14:00, 22:00")
        hs.take_dose(db, leo.id, antibiotic.id, "06:00", by=ana.id).taken_at = local(today, 6, 10)
        # Elena's blood pressure, noted by Ana every other day
        for i, (high, low) in enumerate([(148, 92), (145, 90), (146, 91), (141, 88), (143, 89), (138, 86), (139, 87),
                                         (135, 85), (137, 84), (133, 84), (134, 83), (130, 82), (132, 83), (128, 81)]):
            vs.add_reading(db, elena.id, vs.VITAL_PRESSURE, high, low, by=ana.id,
                           at=datetime.combine(today - timedelta(days=27 - 2 * i), datetime.min.time()).replace(hour=8, minute=15))
        hs.add_ailment(db, leo.id, name="Dolor de garganta", severity=2, started_on=today - timedelta(days=3),
                       treatment_ids=[antibiotic.id])


def start_app() -> tuple[subprocess.Popen, str]:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    code = ("import runpy; from datetime import timedelta, timezone; from app.services import task_service; "
            f"task_service.LOCAL_TZ = timezone(timedelta(hours={TZ_HOURS})); "
            "runpy.run_module('app.main', run_name='__main__')")
    app = subprocess.Popen([sys.executable, "-c", code], cwd=tempfile.mkdtemp(prefix="household-site-run-"),
                           env={**os.environ, "PYTHONPATH": str(ROOT), "APP_HOST": "127.0.0.1",
                                "APP_PORT": str(port), "STORAGE_SECRET": "screenshots"},
                           stdout=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 60
    while True:
        try:
            urllib.request.urlopen(url + "/login", timeout=2)
            return app, url
        except OSError:
            if app.poll() is not None or time.time() > deadline:
                app.kill()
                raise SystemExit("The app didn't start") from None
            time.sleep(0.3)


def draw(browser: Browser, svg: str) -> bytes:
    page = browser.new_page(viewport={"width": 800, "height": 600})
    page.set_content(f"<style>body{{margin:0}}svg{{display:block}}</style>{svg}")
    image = page.screenshot(type="jpeg", quality=90)
    page.close()
    return image


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE"))
        seed_family({"plants": draw(browser, PLANTS), "living": draw(browser, LIVING_ROOM),
                     "bathroom": draw(browser, BATHROOM)})
        app, url = start_app()

        def phone(name: str) -> Page:
            context = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2,
                                          is_mobile=True, has_touch=True, locale="es-MX")
            # The banner that offers to install the app would cover the pages
            context.add_init_script("document.addEventListener('DOMContentLoaded', () => {"
                                    "const s = document.createElement('style');"
                                    "s.textContent = '[class*=pwa]{display:none!important}';"
                                    "document.head.append(s)})")
            page = context.new_page()
            page.goto(url + "/login")
            wait_until_connected(page)
            log_in(page, name)
            return page

        def shot(page: Page, file: str, path: str | None = None, scroll_to: str | None = None) -> None:
            if path:
                open_page(page, url + path)
            page.wait_for_timeout(900)
            if scroll_to:
                page.get_by_text(scroll_to, exact=True).first.evaluate(
                    "e => window.scrollTo(0, e.getBoundingClientRect().top + scrollY - 100)")
                page.wait_for_timeout(500)
            image = Image.open(io.BytesIO(page.screenshot())).convert("RGB")
            image.save(OUT / f"{file}.webp", quality=86, method=6)
            print("docs/img/" + file + ".webp")

        try:
            rosa = phone("Rosa")
            shot(rosa, "tareas", "/tasks")
            shot(rosa, "tareas-pendientes", scroll_to="Barrer y trapear la sala")
            shot(rosa, "evaluaciones", "/feedback")
            shot(phone("Marta"), "revision", "/review")
            ana = phone("Ana")
            shot(ana, "estadisticas", "/stats")
            today = local_today()  # early in the week there's little to see: show the last one
            week = today if today.weekday() > 2 else today - timedelta(days=7)
            shot(ana, "horas", f"/shifts?week={week - timedelta(days=week.weekday())}")
            shot(ana, "compras", "/groceries")
            shot(ana, "salud-cuidado", "/health", scroll_to="Últimos 7 días de Elena")
            elena = phone("Elena")
            shot(elena, "salud", "/health")
            shot(elena, "signos", "/health/vitals?kind=pressure")
            shot(elena, "salud-semana", "/health", scroll_to="Últimos 7 días")
        finally:
            app.terminate()
            app.wait(timeout=10)
        browser.close()


if __name__ == "__main__":
    main()
