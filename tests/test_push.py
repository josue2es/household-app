"""Push notifications, with the push services replaced by a fake (no network)."""
import json
from datetime import datetime
from types import SimpleNamespace

import pytest
from pywebpush import WebPushException

from app.database import get_db
from app.models import PushSubscription
from app.services import push_service as ps
from app.services.day_off_service import set_days_off
from app.services.task_service import LOCAL_TZ
from factories import local_today, make_task


def subscription(n: int) -> dict:
    return {"endpoint": f"https://fcm.googleapis.com/fcm/send/phone-{n}",
            "keys": {"p256dh": f"key-{n}", "auth": f"auth-{n}"}}


@pytest.fixture
def sent(monkeypatch):
    """What would have been sent: [(endpoint, payload dict)]. Endpoints in `.gone` answer 410."""
    class Sent(list):
        gone: set

    log, gone = Sent(), set()

    def fake_webpush(info, data, **kwargs):
        if info["endpoint"] in gone:
            raise WebPushException("gone", response=SimpleNamespace(status_code=410))
        assert kwargs["vapid_claims"]["sub"].startswith("mailto:")
        log.append((info["endpoint"], json.loads(data)))

    monkeypatch.setattr(ps, "webpush", fake_webpush)
    log.gone = gone
    return log


@pytest.fixture
def notified(monkeypatch):
    """Calls to notify() (normally sent in the background): [(user_ids, title, body, url)]."""
    calls = []
    monkeypatch.setattr(ps, "notify", lambda ids, title, body, url="/", tag=None: calls.append(
        (sorted(ids), title, body, url)))
    return calls


def subscribe(user_id, n):
    with get_db() as db:
        ps.save_subscription(db, user_id, subscription(n), "test")


def test_one_row_per_phone(users):
    subscribe(users["housekeeper"], 1)
    subscribe(users["manager"], 1)  # the same phone, now someone else's
    with get_db() as db:
        rows = db.query(PushSubscription).all()
        assert [(r.user_id, r.p256dh) for r in rows] == [(users["manager"], "key-1")]
        assert ps.is_subscribed(db, users["manager"], subscription(1)["endpoint"])
        ps.remove_subscription(db, subscription(1)["endpoint"])
    with get_db() as db:
        assert db.query(PushSubscription).count() == 0


@pytest.mark.parametrize("endpoint", [
    "https://fcm.googleapis.com/fcm/send/x",       # missing keys
    "https://evil.example.com/fcm.googleapis.com",  # not a push service
    "http://fcm.googleapis.com/fcm/send/x",         # not https
    "http://127.0.0.1:8081/sse",                    # the server itself
])
def test_invalid_subscription(users, endpoint):
    keys = {} if endpoint.endswith("/x") and endpoint.startswith("https") else {"p256dh": "k", "auth": "a"}
    with pytest.raises(ValueError):
        with get_db() as db:
            ps.save_subscription(db, users["admin"], {"endpoint": endpoint, **({"keys": keys} if keys else {})}, "")


def test_known_push_services():
    assert ps._is_push_service("https://web.push.apple.com/QGuQ")
    assert ps._is_push_service("https://updates.push.services.mozilla.com/wpush/v2/x")
    assert ps._is_push_service("https://wns2-par02p.notify.windows.com/w/?token=x")


def test_send_to_every_phone_and_forget_gone_ones(users, sent):
    subscribe(users["housekeeper"], 1)
    subscribe(users["housekeeper"], 2)
    sent.gone.add(subscription(2)["endpoint"])  # uninstalled
    assert ps.send([users["housekeeper"]], "Hola", "Prueba", "/tasks") == 1
    assert sent == [(subscription(1)["endpoint"], {"title": "Hola", "body": "Prueba", "url": "/tasks", "tag": None})]
    with get_db() as db:
        assert [r.endpoint for r in db.query(PushSubscription)] == [subscription(1)["endpoint"]]


def test_messages_go_to_the_right_people(users, notified):
    ps.notify_new_photo("Sacar la basura", "Rosa")
    ps.notify_new_rating("Sacar la basura", 4, "Faltó el bote del baño")
    assert notified == [
        ([users["manager"]], "Nueva foto para revisar", "Rosa terminó «Sacar la basura»", "/review"),
        ([users["housekeeper"]], "Nueva evaluación ★★★★☆", "«Sacar la basura»: Faltó el bote del baño", "/feedback"),
    ]


def morning(hour, day=None):
    day = day or local_today()
    return datetime(day.year, day.month, day.day, hour, 0, tzinfo=LOCAL_TZ)


def test_morning_reminder_once_a_day(users, sent, monkeypatch):
    monkeypatch.setenv("PUSH_REMINDER_HOUR", "8")
    make_task("Barrer")
    make_task("Planchar")
    subscribe(users["housekeeper"], 1)
    assert ps.morning_reminder(morning(7)) is False   # too early
    assert ps.morning_reminder(morning(8)) is True
    assert ps.morning_reminder(morning(9)) is False   # already sent today
    assert [p["body"] for _, p in sent] == ["Hoy tienes 2 tareas. ¡Que tengas un buen día!"]


def test_no_reminder_on_a_day_off(users, sent):
    make_task("Barrer")
    subscribe(users["housekeeper"], 1)
    with get_db() as db:
        set_days_off(db, {local_today()}, users["admin"])
    assert ps.morning_reminder(morning(10)) is False
    assert sent == []


def test_keys_are_made_once(tmp_path, monkeypatch):
    import stat

    key_file = tmp_path / "vapid.pem"
    monkeypatch.setattr(ps, "KEY_FILE", key_file)
    monkeypatch.setattr(ps, "_vapid", None)
    key = ps.public_key()
    assert stat.S_IMODE(key_file.stat().st_mode) == 0o600
    monkeypatch.setattr(ps, "_vapid", None)  # as after a restart
    assert ps.public_key() == key
    assert len(key) == 87  # a P-256 public key, base64url


def test_a_message_can_expire_sooner(users, monkeypatch):
    subscribe(users["housekeeper"], 1)
    lives = []
    monkeypatch.setattr(ps, "webpush", lambda info, data, **kwargs: lives.append(kwargs["ttl"]))
    ps.send([users["housekeeper"]], "Hola", "Prueba")
    ps.send([users["housekeeper"]], "Hola", "Prueba", ttl=60)
    assert lives == [ps.TTL_SECONDS, 60]
