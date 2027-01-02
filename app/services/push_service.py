"""
Push notifications — alerts that reach a phone even when the app is closed.

How it fits together:
  - The app has its own key pair (VAPID), made on first start and kept in
    DATA_DIR/vapid_private.pem. Phones get the public half.
  - When someone taps "Activar notificaciones" (avatar menu), their phone
    asks permission and gives us a *subscription*: the address of that
    phone at its push service (Google, Apple, Mozilla) plus keys to
    encrypt for it. We keep one row per phone (PushSubscription).
  - To notify someone we send an encrypted message to each of their
    phones' addresses (pywebpush). The service worker (static/pwa/sw.js)
    shows it, and opens the right page when it's tapped.

Phones that unsubscribed or uninstalled the app answer 404/410: their
row is deleted. On an iPhone, notifications only work in the installed
app (iOS 16.4+).

What is sent, and when:
  - a new proof photo -> managers ("Nueva foto para revisar")
  - a new or edited rating -> housekeepers ("Nueva evaluación")
  - every morning at PUSH_REMINDER_HOUR -> housekeepers, except on days off
  - at each dose time of a treatment, if not taken yet -> its owner, or the
    caregivers of someone who doesn't use the app
    (any role; a private treatment's name isn't shown on the lock screen)
  - a dose still not marked 30 minutes after its time -> its owner's caregivers
    (never about a private treatment)
"""
import json
import logging
import os
import threading
from datetime import datetime
from urllib.parse import urlsplit

from sqlalchemy.orm import Session

from app.database import DATA_DIR, get_db
from app.household_scope import household_id, in_this_household
from app.models import (
    KIND_SUPPLEMENT, ROLE_HOUSEKEEPER, ROLE_MANAGER, AppState, PushSubscription, User,
)

log = logging.getLogger("household.push")

KEY_FILE = DATA_DIR / "vapid_private.pem"
REMINDER_STATE_KEY = "morning_reminder_day"
TTL_SECONDS = 12 * 3600  # a phone that's off for longer doesn't get stale alerts

_vapid = None
_key_lock = threading.Lock()
# Loaded lazily on first send(); tests may monkeypatch this attribute directly.
webpush = None


# --- Keys ---

def _keys():
    """The app's VAPID key pair, made and saved on first use."""
    global _vapid
    with _key_lock:
        if _vapid is None:
            from py_vapid import Vapid

            if KEY_FILE.exists():
                _vapid = Vapid.from_file(str(KEY_FILE))
            else:
                _vapid = Vapid()
                _vapid.generate_keys()
                # Create the key file with 0o600 from the start so it is never readable by others.
                fd = os.open(KEY_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "wb") as f:
                    f.write(_vapid.private_pem())
                log.info("Created the push notification keys in %s", KEY_FILE)
        return _vapid


def public_key() -> str:
    """The public key phones need to subscribe (base64url, uncompressed P-256 point)."""
    from cryptography.hazmat.primitives import serialization
    from py_vapid.utils import b64urlencode

    raw = _keys().public_key.public_bytes(serialization.Encoding.X962,
                                          serialization.PublicFormat.UncompressedPoint)
    return b64urlencode(raw)


def _contact() -> str:
    # Push services may write here if something's wrong with our messages
    return os.environ.get("PUSH_CONTACT") or "mailto:hogar@example.com"


def reminder_hour() -> int:
    """Local hour of the morning reminder (0-23, default 8 a.m.)."""
    return int(os.environ.get("PUSH_REMINDER_HOUR") or 8) % 24


LOW_STOCK_UNTIL_HOUR = 21  # no low-stock notifications from this local hour on


# --- Subscriptions ---

def save_subscription(db: Session, user_id: int, subscription: dict, user_agent: str = "") -> None:
    """Remember this phone for this user (replacing whoever had it before)."""
    try:
        endpoint = str(subscription["endpoint"])
        keys = subscription["keys"]
        p256dh, auth = str(keys["p256dh"]), str(keys["auth"])
    except (KeyError, TypeError) as e:
        raise ValueError("Suscripción inválida") from e
    if not _is_push_service(endpoint):
        raise ValueError("Suscripción inválida")
    row = db.query(PushSubscription).filter(PushSubscription.endpoint == endpoint).first()
    if row is None:
        # The phone may have been someone's of another household
        remove_subscription(db, endpoint)
        row = PushSubscription(endpoint=endpoint)
        db.add(row)
    row.user_id, row.p256dh, row.auth = user_id, p256dh, auth
    row.user_agent = (user_agent or "")[:300]


# The push services of the browsers people use (Chrome/Android/Samsung/Edge/
# Opera use Google's; Safari/iPhone Apple's; Firefox Mozilla's; old Edge
# Microsoft's). Only these are accepted, so a subscription can't make the
# server send requests anywhere else.
PUSH_SERVICE_HOSTS = ("fcm.googleapis.com", "android.googleapis.com", "push.apple.com",
                      "push.services.mozilla.com", "notify.windows.com")


def _is_push_service(endpoint: str) -> bool:
    url = urlsplit(endpoint)
    if os.environ.get("PUSH_ALLOW_LOCAL") == "1" and url.hostname == "127.0.0.1":
        return True  # the browser tests' fake push service (e2e/test_push.py)
    host = url.hostname or ""
    return url.scheme == "https" and any(host == h or host.endswith("." + h) for h in PUSH_SERVICE_HOSTS)


def remove_subscription(db: Session, endpoint: str) -> None:
    """Forget this phone, whoever's it is: in any household, since an endpoint is a single phone."""
    (db.query(PushSubscription).execution_options(all_households=True)
     .filter(PushSubscription.endpoint == endpoint).delete())


def is_subscribed(db: Session, user_id: int, endpoint: str) -> bool:
    return db.query(PushSubscription.id).filter(
        PushSubscription.user_id == user_id, PushSubscription.endpoint == endpoint
    ).first() is not None


# --- Sending ---

def send(user_ids: list[int], title: str, body: str, url: str = "/", tag: str | None = None,
         ttl: int = TTL_SECONDS) -> int:
    """
    Send a notification to every phone of these users. Blocking (network):
    use notify() from the app. Returns how many phones it reached.
    A phone that's off gets it when it's back, unless `ttl` seconds passed.
    """
    with get_db() as db:
        targets = [
            (s.endpoint, {"endpoint": s.endpoint, "keys": {"p256dh": s.p256dh, "auth": s.auth}})
            for s in db.query(PushSubscription).filter(PushSubscription.user_id.in_(user_ids))
        ]
    if not targets:
        return 0
    from pywebpush import WebPushException, webpush as _default_webpush

    push_fn = webpush or _default_webpush
    payload = json.dumps({"title": title, "body": body, "url": url, "tag": tag}, ensure_ascii=False)
    sent, gone = 0, []
    for endpoint, info in targets:
        try:
            push_fn(info, payload, vapid_private_key=_keys(), vapid_claims={"sub": _contact()},
                    ttl=ttl, timeout=10)
            sent += 1
        except WebPushException as e:
            status = e.response.status_code if e.response is not None else None
            if status in (404, 410):
                gone.append(endpoint)  # unsubscribed or uninstalled
            else:
                log.warning("Push to %s… failed: %s", endpoint[:40], e)
        except Exception as e:  # network trouble: don't let a notification break anything
            log.warning("Push to %s… failed: %s: %s", endpoint[:40], type(e).__name__, e)
    if gone:
        with get_db() as db:
            for endpoint in gone:
                remove_subscription(db, endpoint)
        log.info("Removed %d phone(s) that no longer accept notifications", len(gone))
    log.info("Push %r sent to %d of %d phone(s)", title, sent, len(targets))
    return sent


def notify(user_ids: list[int], title: str, body: str, url: str = "/", tag: str | None = None) -> None:
    """send() in the background, so the person who caused it never waits."""
    if user_ids:
        threading.Thread(target=in_this_household(send), args=(user_ids, title, body, url, tag), daemon=True).start()


def users_with_role(db: Session, role: str) -> list[int]:
    return [uid for (uid,) in db.query(User.id).filter(User.role == role, User.is_active.is_(True))]


# --- What gets sent ---

def notify_new_photo(task_name: str, by_name: str) -> None:
    """A proof photo arrived: tell the managers."""
    with get_db() as db:
        managers = users_with_role(db, ROLE_MANAGER)
    notify(managers, "Nueva foto para revisar", f"{by_name} terminó «{task_name}»", "/review", tag="review")


def notify_new_rating(task_name: str, rating: int, comment: str) -> None:
    """A check was rated: tell the housekeepers."""
    with get_db() as db:
        housekeepers = users_with_role(db, ROLE_HOUSEKEEPER)
    stars = "★" * rating + "☆" * (5 - rating)
    body = f"«{task_name}»: {comment}" if comment else f"«{task_name}»"
    notify(housekeepers, f"Nueva evaluación {stars}", body, "/feedback", tag="feedback")


def morning_reminder(now: datetime) -> bool:
    """
    The housekeepers' morning reminder, once a day after PUSH_REMINDER_HOUR,
    not on days off. Called every few minutes by the web app; returns
    whether it was sent now.
    """
    from app.services.day_off_service import is_day_off
    from app.services.task_service import get_pending_tasks_today

    if now.hour < reminder_hour():
        return False
    today = now.date().isoformat()
    with get_db() as db:
        state = db.get(AppState, {"household_id": household_id(), "key": REMINDER_STATE_KEY})
        if state is not None and state.value == today:
            return False  # already done today
        if state is None:
            state = AppState(key=REMINDER_STATE_KEY)
            db.add(state)
        state.value = today
        if is_day_off(db, now.date()):
            return False
        pending = {uid: len(get_pending_tasks_today(db, uid)) for uid in users_with_role(db, ROLE_HOUSEKEEPER)}
    for user_id, count in pending.items():
        if count:
            body = f"Hoy tienes {count} tarea{'s' if count != 1 else ''}. ¡Que tengas un buen día!"
            send([user_id], "Buenos días", body, "/tasks", tag="reminder")
    return True


def _health_page(kind: str) -> str:
    """Where a dose of this kind is: Salud opens on the medical treatments."""
    return "/health?view=supplement" if kind == KIND_SUPPLEMENT else "/health"


def dose_reminders(now: datetime) -> int:
    """
    Remind each person of the doses due now and not taken yet (see
    health_service.due_reminders). Called every minute by the web app;
    returns how many reminders it sent.
    """
    from app.services.health_service import due_reminders

    with get_db() as db:
        reminders = due_reminders(db, now)
    for r in reminders:
        to = [r.user_id]
        if r.person:
            to = r.caregiver_ids
            what = "suplemento" if r.kind == KIND_SUPPLEMENT else "medicina"
            title = f"{r.person}: hora de su {what}" + ("" if r.hidden else f" {r.name}")
            body = (f"{r.dose + ' · ' if r.dose and not r.hidden else ''}toma de las {r.time}. "
                    "Márcala en Salud cuando la tome.")
        elif r.private:
            # The notification shows on the lock screen: don't say which medicine
            title, body = "Hora de tu medicina", f"Tienes una toma de las {r.time}. Toca para verla."
        else:
            what = "suplemento" if r.kind == KIND_SUPPLEMENT else "medicina"
            title = f"Hora de tu {what}: {r.name}"
            body = f"{r.dose + ' · ' if r.dose else ''}toma de las {r.time}. Márcala en Salud al tomarla."
        # Too late, a reminder could lead to a dose at the wrong time: a phone
        # that's off must not get it hours later.
        send(to, title, body, _health_page(r.kind), tag=f"dose-{r.treatment_id}-{r.time}", ttl=r.seconds_left)
    return len(reminders)


def missed_dose_alerts(now: datetime) -> int:
    """
    Tell the caregivers about the doses not marked in time (see
    health_service.missed_doses). Called every minute by the web app;
    returns how many doses it told about.
    """
    from app.services.health_service import missed_doses

    with get_db() as db:
        missed = missed_doses(db, now)
    for m in missed:
        # "Not marked" is all the app knows: it may have been taken
        what = f"toma de las {m.time}" if m.hidden else f"{m.name} · toma de las {m.time}"
        send(m.caregiver_ids, f"{m.person}: toma sin marcar", f"{what}. Revisa si ya la tomó y márcala en Salud.",
             _health_page(m.kind), tag=f"missed-{m.treatment_id}-{m.time}", ttl=m.seconds_left)
    return len(missed)


def low_stock_reminders(now: datetime) -> int:
    """
    Tell each person and their caregivers, once, which treatments are running out (see
    health_service.low_stock_alerts), by day only. Called every few minutes
    by the web app; returns how many treatments it told about.
    """
    from app.services.health_service import low_stock_alerts, stock_label

    if not reminder_hour() <= now.hour < LOW_STOCK_UNTIL_HOUR:
        return 0
    with get_db() as db:
        alerts = low_stock_alerts(db)
    for a in alerts:
        what = "suplemento" if a.kind == KIND_SUPPLEMENT else "medicina"
        # As in dose_reminders: a private one isn't named on the lock screen
        title = f"Se acaba tu {what}" + ("" if a.private else f": {a.name}")
        body = ("Toca para ver cuánto queda." if a.private
                else f"{stock_label(a.stock, a.days_left)}. Al comprar más, anótalo en Salud.")
        send([a.user_id], title, body, _health_page(a.kind), tag=f"stock-{a.treatment_id}")
        if a.caregiver_ids:
            send(a.caregiver_ids, f"{a.person}: se acaba su {what}" + ("" if a.hidden else f" {a.name}"),
                 body, _health_page(a.kind), tag=f"stock-{a.treatment_id}")
    return len(alerts)
