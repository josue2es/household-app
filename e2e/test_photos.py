"""Who may open a check's photo by its address (the /photos route in app/main.py)."""
import subprocess
import sys

import pytest

from conftest import ENV, ROOT

GIVE_EVERY_CHECK_A_PHOTO = """
from app.database import PHOTOS_DIR, get_db
from app.models import TaskCheck
PHOTOS_DIR.mkdir(exist_ok=True)
(PHOTOS_DIR / "test.jpg").write_bytes(b"photo")
with get_db(1) as db:
    for check in db.query(TaskCheck).order_by(TaskCheck.id):
        check.photo_path = "test.jpg"
        print(check.id, check.kind)
"""


@pytest.mark.parametrize("name, photo, unrated_inspection", [
    ("Ana", 200, 200), ("Marta", 200, 200), ("Rosa", 200, 404), ("Leo", 404, 404), (None, 401, 401),
])
def test_each_role_opens_only_its_photos(open_app, base_url, name, photo, unrated_inspection):
    out = subprocess.run([sys.executable, "-c", GIVE_EVERY_CHECK_A_PHOTO], env=ENV, check=True,
                         cwd=ROOT, capture_output=True, text=True).stdout
    page = open_app(name)
    expected = {"photo": photo, "inspection": unrated_inspection}
    checks = [line.split() for line in out.splitlines()]
    assert {kind for _, kind in checks} == set(expected)
    for check_id, kind in checks:
        assert page.request.get(f"{base_url}/photos/{check_id}").status == expected[kind]
