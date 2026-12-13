"""
Backups of the database and the photos.

    uv run python -m app.backup          # make one now
    docker compose exec household-app python -m app.backup

The web app also makes one every night (see `backup_if_due` and main.py).
A backup is:

    BACKUP_DIR/household-2026-12-08-0300.db   a consistent copy of the database
    BACKUP_DIR/photos/...                     the photos (new ones are copied;
                                              none are ever removed here)
    BACKUP_DIR/vapid_private.pem              the push notification key (so
                                              phones stay subscribed after a restore)

The newest BACKUP_KEEP database copies are kept (default 14).

BACKUP_DIR defaults to data/backups: on the same disk as the data, so it
protects against mistakes and a damaged database, not against losing the
disk. For that, point BACKUP_DIR to another disk, a NAS, or a folder that
is copied to the cloud (see "Backups" in the README).
"""
import logging
import os
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

from app.database import DATA_DIR, DB_PATH, PHOTOS_DIR
from app.services.task_service import LOCAL_TZ

log = logging.getLogger("household.backup")

DB_PREFIX = "household-"


def backup_dir() -> Path:
    return Path(os.environ.get("BACKUP_DIR") or DATA_DIR / "backups")


def keep_count() -> int:
    return max(1, int(os.environ.get("BACKUP_KEEP") or 14))


def backup_hour() -> int:
    """Local hour of the nightly backup (0-23, default 3 a.m.)."""
    return int(os.environ.get("BACKUP_HOUR") or 3) % 24


def make_backup(now: datetime | None = None) -> Path:
    """Back up the database and the photos now. Returns the database copy's path."""
    now = now or datetime.now(LOCAL_TZ)
    target = backup_dir()
    target.mkdir(parents=True, exist_ok=True)

    db_copy = target / f"{DB_PREFIX}{now:%Y-%m-%d-%H%M}.db"
    partial = db_copy.with_suffix(".db.partial")
    # SQLite's own backup copies a consistent snapshot even while the app is
    # writing (a plain file copy could catch it half-way through a change).
    source = sqlite3.connect(DB_PATH)
    try:
        dest = sqlite3.connect(partial)
        try:
            source.backup(dest)
        finally:
            dest.close()
    finally:
        source.close()
    partial.replace(db_copy)  # only complete copies get the final name

    photos = _copy_new_photos(target / "photos")
    push_key = DATA_DIR / "vapid_private.pem"
    if push_key.exists():
        shutil.copy2(push_key, target / push_key.name)
    removed = _remove_old_copies(target)
    log.info("Backup %s: %d new photo(s); %d old copy(ies) removed", db_copy, photos, removed)
    return db_copy


def _copy_new_photos(target: Path) -> int:
    """Copy photos the backup doesn't have yet. Photos never change, so name and size are enough."""
    if not PHOTOS_DIR.exists():
        return 0
    copied = 0
    for photo in PHOTOS_DIR.rglob("*"):
        if not photo.is_file():
            continue
        dest = target / photo.relative_to(PHOTOS_DIR)
        if dest.exists() and dest.stat().st_size == photo.stat().st_size:
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(photo, dest)
        copied += 1
    return copied


def database_copies(target: Path | None = None) -> list[Path]:
    """The database copies in the backup folder, oldest first (the names sort by date)."""
    target = target or backup_dir()
    return sorted(target.glob(f"{DB_PREFIX}*.db"))


def _remove_old_copies(target: Path) -> int:
    old = database_copies(target)[:-keep_count()]
    for path in old:
        path.unlink()
    return len(old)


def backup_if_due(now: datetime | None = None) -> Path | None:
    """
    The nightly backup: makes one if it's past BACKUP_HOUR and there's none
    from today yet. Called every hour by the web app, so a server that was
    off at that hour catches up when it starts.
    """
    now = now or datetime.now(LOCAL_TZ)
    if now.hour < backup_hour():
        return None
    today = f"{DB_PREFIX}{now:%Y-%m-%d}"
    if any(path.name.startswith(today) for path in database_copies()):
        return None
    return make_backup(now)


def nightly_backup() -> None:
    """backup_if_due for the web app's timer: a failure is logged, never raised."""
    try:
        backup_if_due()
    except Exception:
        log.exception("Backup failed (BACKUP_DIR=%s)", backup_dir())


if __name__ == "__main__":
    logging.basicConfig(format="%(message)s", level=logging.INFO)
    path = make_backup()
    print(f"✓ Backup saved: {path}")
