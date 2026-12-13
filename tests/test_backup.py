"""Backups of the database and the photos."""
import sqlite3
from datetime import datetime, timedelta

import pytest

from app import backup
from app.database import get_db
from app.models import Task
from app.services.photo_service import photo_file, save_photo
from app.services.task_service import LOCAL_TZ
from factories import jpeg_bytes, make_task

NIGHT = datetime(2026, 12, 8, 3, 0, tzinfo=LOCAL_TZ)


@pytest.fixture(autouse=True)
def backup_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path / "backups"))
    return tmp_path / "backups"


def tasks_in(db_file):
    with sqlite3.connect(db_file) as conn:
        return [row[0] for row in conn.execute("SELECT name FROM tasks")]


def test_backup_has_the_database_and_the_photos(backup_folder):
    make_task("Barrer")
    photo = save_photo(jpeg_bytes(), NIGHT.date(), 1)

    copy = backup.make_backup(NIGHT)

    assert copy == backup_folder / "household-2026-12-08-0300.db"
    assert tasks_in(copy) == ["Barrer"]
    assert (backup_folder / "photos" / photo).read_bytes() == photo_file(photo).read_bytes()
    assert not list(backup_folder.glob("*.partial"))


def test_backup_keeps_the_push_key(backup_folder):
    from app.services import push_service
    push_service.public_key()  # makes the key file
    backup.make_backup(NIGHT)
    assert (backup_folder / "vapid_private.pem").read_bytes() == push_service.KEY_FILE.read_bytes()


def test_later_backups_copy_only_new_photos_and_keep_deleted_ones(backup_folder):
    first = save_photo(jpeg_bytes(), NIGHT.date(), 1)
    backup.make_backup(NIGHT)
    photo_file(first).unlink()  # e.g. an expired review's photo
    second = save_photo(jpeg_bytes(), NIGHT.date(), 2)

    backup.make_backup(NIGHT + timedelta(days=1))

    assert (backup_folder / "photos" / first).exists()
    assert (backup_folder / "photos" / second).exists()


def test_only_the_newest_copies_are_kept(backup_folder, monkeypatch):
    monkeypatch.setenv("BACKUP_KEEP", "3")
    for day in range(5):
        backup.make_backup(NIGHT + timedelta(days=day))
    assert [p.name for p in backup.database_copies()] == [
        "household-2026-12-10-0300.db", "household-2026-12-11-0300.db", "household-2026-12-12-0300.db",
    ]


def test_backup_is_a_snapshot_not_a_live_file(backup_folder):
    make_task("Antes")
    copy = backup.make_backup(NIGHT)
    with get_db() as db:
        db.add(Task(name="Después", frequency_type="daily"))
    assert tasks_in(copy) == ["Antes"]


def test_nightly_backup_once_a_day_after_the_hour(backup_folder, monkeypatch):
    monkeypatch.setenv("BACKUP_HOUR", "3")
    assert backup.backup_if_due(NIGHT.replace(hour=2)) is None          # too early
    assert backup.backup_if_due(NIGHT.replace(hour=3)) is not None      # due
    assert backup.backup_if_due(NIGHT.replace(hour=15)) is None         # done today
    assert backup.backup_if_due(NIGHT + timedelta(days=1)) is not None  # next night


def test_a_failed_backup_is_logged_not_raised(monkeypatch, caplog):
    monkeypatch.setattr(backup, "backup_if_due", lambda: 1 / 0)
    backup.nightly_backup()
    assert "Backup failed" in caplog.text
