"""Helpers that create test data (imported by the test modules)."""
import io
from datetime import datetime, timedelta, timezone

from PIL import Image

from app.database import get_db
from app.models import Task
from app.services.task_service import LOCAL_TZ


def make_task(name: str, frequency_type: str = "daily", config: dict | None = None,
              created_days_ago: int = 30, **fields) -> int:
    """Create a task and return its id. Tasks are 'created' a month ago by default."""
    with get_db() as db:
        task = Task(
            name=name,
            frequency_type=frequency_type,
            frequency_config=config or {},
            is_active=True,
            created_at=datetime.utcnow() - timedelta(days=created_days_ago),
            **fields,
        )
        db.add(task)
        db.flush()
        return task.id


def local_today():
    return datetime.now(LOCAL_TZ).date()


def utc_naive_at_local_noon(day) -> datetime:
    """A UTC-naive timestamp (as stored in the DB) for noon, local time, on `day`."""
    local_noon = datetime(day.year, day.month, day.day, 12, tzinfo=LOCAL_TZ)
    return local_noon.astimezone(timezone.utc).replace(tzinfo=None)


def jpeg_bytes(width: int = 64, height: int = 48) -> bytes:
    """A small, valid JPEG, like a (tiny) phone photo."""
    buf = io.BytesIO()
    Image.new("RGB", (width, height), (120, 160, 200)).save(buf, "JPEG")
    return buf.getvalue()
