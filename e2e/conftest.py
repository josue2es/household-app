"""
Browser tests: they start the real app on a throwaway database and use it
with Chromium at phone size, like a person would.

Run them with:
    uv run playwright install chromium   # once, to download the browser
    uv run pytest e2e

If a Chromium is already installed elsewhere, point to it instead:
    PLAYWRIGHT_CHROMIUM_EXECUTABLE=/path/to/chrome uv run pytest e2e

Screenshots of failed tests are saved in e2e-artifacts/.
"""
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import pytest
from playwright.sync_api import Page, sync_playwright

from actions import log_in, wait_until_connected

ROOT = Path(__file__).resolve().parent.parent
ARTIFACTS = ROOT / "e2e-artifacts"
DATA_DIR = Path(tempfile.mkdtemp(prefix="household-e2e-"))

# The app and the seed script both use this environment. Values set here win
# over the developer's .env (python-dotenv never overrides them).
ENV = {
    **os.environ,
    "DATA_DIR": str(DATA_DIR),
    "PYTHONPATH": str(ROOT),
    "STORAGE_SECRET": "e2e-tests",
    "APP_HOST": "127.0.0.1",
    "GEMINI_API_KEY": "",  # no calls to Gemini from the tests
    "PUSH_ALLOW_LOCAL": "1",  # notifications may go to the fake push service in e2e/test_push.py
}


def seed():
    """Reset the database to the demo data in e2e/seed.py."""
    subprocess.run([sys.executable, str(ROOT / "e2e" / "seed.py")], env=ENV, check=True,
                   cwd=ROOT, stdout=subprocess.DEVNULL)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def base_url():
    """The app, running in the background for the whole test session."""
    seed()
    port = _free_port()
    workdir = tempfile.mkdtemp(prefix="household-e2e-run-")  # NiceGUI's .nicegui/ goes here
    log_path = Path(workdir) / "app.log"
    with open(log_path, "w") as log:
        app = subprocess.Popen([sys.executable, "-m", "app.main"], cwd=workdir,
                               env={**ENV, "APP_PORT": str(port)}, stdout=log, stderr=subprocess.STDOUT)
    url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 60
    while True:
        try:
            urllib.request.urlopen(url + "/login", timeout=2)
            break
        except OSError:
            if app.poll() is not None or time.time() > deadline:
                app.kill()
                pytest.fail("The app didn't start:\n" + log_path.read_text())
            time.sleep(0.3)
    yield url
    app.terminate()
    try:
        app.wait(timeout=10)
    except subprocess.TimeoutExpired:
        app.kill()


@pytest.fixture(autouse=True)
def fresh_data(base_url):
    """Every test starts from the same demo data."""
    seed()


@pytest.fixture
def set_news_seen():
    """
    `set_news_seen("Rosa")` makes Rosa someone who hasn't seen the guide yet;
    `set_news_seen("Rosa", behind=1)` someone who has, but not the newest entry
    of the news that their role reads (see app/onboarding.py). The demo users have seen everything.
    """
    def _set(name: str, behind: int | None = None):
        code = ("import sys; from app import changelog; from app.database import get_db\n"
                "from app.models import User\n"
                "behind = sys.argv[2]\n"
                "with get_db(1) as db:\n"
                "    user = db.query(User).filter(User.name == sys.argv[1]).one()\n"
                "    user.news_seen = (None if behind == 'None' else\n"
                "                      changelog.entries_for(user.role)[int(behind) - 1].id - 1)")
        subprocess.run([sys.executable, "-c", code, name, str(behind)], env=ENV, check=True, cwd=ROOT)
    return _set


@pytest.fixture(scope="session")
def browser():
    with sync_playwright() as playwright:
        options = {}
        if executable := os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE"):
            options["executable_path"] = executable
        browser = playwright.chromium.launch(**options)
        yield browser
        browser.close()


@pytest.fixture
def open_app(browser, base_url, request):
    """
    `open_app("Rosa")` logs in as that person on a new phone-sized browser
    and returns the page. `open_app()` returns a logged-out page. Fails the
    test if any page had a JavaScript error.

    The app runs for the whole session, so what it keeps in memory (like
    the wrong-password counter) carries over between tests: a test that
    locks a login uses its own `from_address`.
    """
    contexts, errors = [], []

    def _open(name: str | None = None, from_address: str | None = None,
              color_scheme: str = "light") -> Page:
        # from_address: pretend to come through a proxy (like Caddy) from that address
        # color_scheme: the phone's light/dark setting
        headers = {"X-Forwarded-For": from_address} if from_address else {}
        context = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2,
                                      is_mobile=True, has_touch=True, locale="es-MX",
                                      # the household's time zone (UTC-6, like LOCAL_TZ),
                                      # so "today" in the browser is the app's today
                                      timezone_id="America/El_Salvador",
                                      extra_http_headers=headers, color_scheme=color_scheme)
        contexts.append(context)
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(base_url + "/login")
        wait_until_connected(page)
        if name:
            log_in(page, name)
        return page

    yield _open

    if getattr(request.node, "failed", False):
        ARTIFACTS.mkdir(exist_ok=True)
        for i, context in enumerate(contexts):
            for j, page in enumerate(context.pages):
                page.screenshot(path=ARTIFACTS / f"{request.node.name}-{i}-{j}.png", full_page=True)
    for context in contexts:
        context.close()
    assert not errors, f"JavaScript errors: {errors}"


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    report = yield
    if report.when == "call" and report.failed:
        item.failed = True
    return report
