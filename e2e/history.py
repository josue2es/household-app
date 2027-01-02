"""
Two weeks of history for the stats test, on top of e2e/seed.py: the daily
chores were created 14 days ago and done every day, except "Limpiar baños"
every other day; Marta rated two photos. Run with DATA_DIR set.
"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.database import get_db  # noqa: E402
from app.models import Task, TaskCheck, TaskLog, User  # noqa: E402
from app.services.task_service import LOCAL_TZ  # noqa: E402


def noon(day):
    return datetime(day.year, day.month, day.day, 12, tzinfo=LOCAL_TZ).astimezone(timezone.utc).replace(tzinfo=None)


today = datetime.now(LOCAL_TZ).date()
with get_db(1) as db:
    rosa = db.query(User).filter_by(name="Rosa").one()
    marta = db.query(User).filter_by(name="Marta").one()
    daily = db.query(Task).filter(Task.frequency_type == "daily").all()
    for task in daily:
        task.created_at = datetime.utcnow() - timedelta(days=14)
    for ago in range(1, 15):
        day = today - timedelta(days=ago)
        for task in daily:
            if task.name != "Limpiar baños" or ago % 2 == 0:
                db.add(TaskLog(task_id=task.id, user_id=rosa.id, completed_at=noon(day)))
    for ago, stars in [(3, 4), (8, 5)]:
        db.add(TaskCheck(day=today - timedelta(days=ago), kind="photo", slot=1, task_id=daily[0].id,
                         rating=stars, reviewed_by_user_id=marta.id, reviewed_at=noon(today)))
