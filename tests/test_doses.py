"""
Doses (app/services/health_service.py): dose times, ticking doses off,
the history, and the reminders at each dose time (push_service).
"""
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from app import mcp_server as ms
from app.database import get_db
from app.models import ROLE_HOUSEKEEPER, ROLE_MANAGER, DoseLog, DoseReminder, Treatment, User
from app.services import health_service as hs
from app.services import push_service
from app.services.agent_key_service import create_key
from app.services.task_service import LOCAL_TZ
from factories import local_today


def treatment(owner, times="08:00, 20:00", **fields):
    with get_db() as db:
        return hs.add_treatment(db, owner, **{"name": "Amoxicilina 500 mg", "dose": "1 cápsula",
                                              "dose_times": times, **fields}).id


def today_at(hour, minute=0):
    """A local, timezone-aware moment today (as main.py passes to the reminders)."""
    t = local_today()
    return datetime(t.year, t.month, t.day, hour, minute, tzinfo=LOCAL_TZ)


def times_set(treatment_id, days_ago):
    """As if the dose times had been set that many days ago."""
    with get_db() as db:
        db.get(Treatment, treatment_id).dose_times_since = datetime.utcnow() - timedelta(days=days_ago)


# ---------- Dose times ----------

@pytest.mark.parametrize("value, expected", [
    ("8:00, 20:00", ["08:00", "20:00"]),
    ("20:00 8:00 8:00", ["08:00", "20:00"]),      # sorted, once each
    ("8.30; 14h05", ["08:30", "14:05"]),
    ("24:00", ["00:00"]),
    (["7:15"], ["07:15"]),
    ("", []),
    (None, []),
])
def test_dose_times_are_read_kindly(value, expected):
    assert hs.parse_dose_times(value) == expected


@pytest.mark.parametrize("value", ["25:00", "8", "8:60", "ocho", "a las 8"])
def test_wrong_dose_times_are_refused(value):
    with pytest.raises(ValueError, match="Hora no válida"):
        hs.parse_dose_times(value)


def test_at_most_twelve_doses_a_day():
    with pytest.raises(ValueError, match="Hasta 12"):
        hs.parse_dose_times(", ".join(f"{h}:00" for h in range(13)))


# ---------- Ticking doses off ----------

def test_todays_doses_and_ticking_them_off(users):
    rosa = users[ROLE_HOUSEKEEPER]
    amox = treatment(rosa)
    treatment(rosa, name="Vitamina D", times="")          # no fixed times: no dose to tick
    treatment(rosa, name="Ya terminado", times="09:00", end_date=local_today() - timedelta(days=1),
              start_date=local_today() - timedelta(days=5))

    with get_db() as db:
        doses = hs.doses_for_day(db, rosa)
        assert [(d.name, d.time, d.taken) for d in doses] == [
            ("Amoxicilina 500 mg", "08:00", False), ("Amoxicilina 500 mg", "20:00", False)]

        log = hs.take_dose(db, rosa, amox, "8:00")
        with pytest.raises(ValueError, match="ya está marcada"):
            hs.take_dose(db, rosa, amox, "08:00")
        with pytest.raises(ValueError, match="no tiene una toma a las 09:00"):
            hs.take_dose(db, rosa, amox, "09:00")
        with pytest.raises(ValueError, match="una sola hora"):
            hs.take_dose(db, rosa, amox, "08:00, 20:00")
        hs.take_dose(db, rosa, amox)                        # an extra one
        doses = hs.doses_for_day(db, rosa)
        assert [(d.time, d.taken) for d in doses] == [("08:00", True), ("20:00", False), (None, True)]

        hs.untake_dose(db, rosa, log.id)
        assert [d.taken for d in hs.doses_for_day(db, rosa)] == [False, False, True]


def test_only_the_owner_ticks_or_unticks_their_doses(users):
    rosa, marta = users[ROLE_HOUSEKEEPER], users[ROLE_MANAGER]
    amox = treatment(rosa)
    with get_db() as db:
        log = hs.take_dose(db, rosa, amox, "08:00")
        with pytest.raises(ValueError, match="No se encontró"):
            hs.take_dose(db, marta, amox, "20:00")
        with pytest.raises(ValueError, match="No se encontró"):
            hs.untake_dose(db, marta, log.id)
        assert hs.doses_for_day(db, marta) == []  # nobody else's doses on your list


def test_no_doses_on_days_the_treatment_is_not_going(users):
    rosa = users[ROLE_HOUSEKEEPER]
    later = treatment(rosa, start_date=local_today() + timedelta(days=2))
    now = treatment(rosa, name="Ahora")
    with get_db() as db:
        with pytest.raises(ValueError, match="no está en curso"):
            hs.take_dose(db, rosa, later, "08:00")
        with pytest.raises(ValueError, match="no ha llegado"):
            hs.take_dose(db, rosa, now, "08:00", day=local_today() + timedelta(days=1))
        # A dose forgotten yesterday can still be marked
        hs.take_dose(db, rosa, now, "20:00", day=local_today() - timedelta(days=1))


def test_deleting_a_treatment_deletes_its_doses_and_reminders(users):
    rosa = users[ROLE_HOUSEKEEPER]
    amox = treatment(rosa)
    with get_db() as db:
        hs.take_dose(db, rosa, amox, "08:00")
        db.add(DoseReminder(treatment_id=amox, day=local_today(), slot="20:00"))
    with get_db() as db:
        hs.delete_treatment(db, rosa, amox)
    with get_db() as db:
        assert db.query(DoseLog).count() == 0 and db.query(DoseReminder).count() == 0


def test_the_history_counts_taken_and_missed_doses(users, monkeypatch):
    rosa = users[ROLE_HOUSEKEEPER]
    today = local_today()
    amox = treatment(rosa, start_date=today - timedelta(days=2))
    times_set(amox, days_ago=5)
    with get_db() as db:
        hs.take_dose(db, rosa, amox, "08:00", day=today - timedelta(days=2))
        hs.take_dose(db, rosa, amox, "20:00", day=today - timedelta(days=2))
        hs.take_dose(db, rosa, amox, "08:00", day=today - timedelta(days=1))
        hs.take_dose(db, rosa, amox, day=today - timedelta(days=1))  # extra
        history = hs.dose_history(db, rosa, amox, days=7)

    # Only the days it was going: 2 days ago, yesterday, today
    assert [d["day"] for d in history["days"]] == [(today - timedelta(days=n)).isoformat() for n in (2, 1, 0)]
    two_ago, yesterday, _today = history["days"]
    assert two_ago == {"day": two_ago["day"], "taken": ["08:00", "20:00"], "skipped": [], "missed": [], "extra_doses": 0}
    assert yesterday["missed"] == ["20:00"] and yesterday["extra_doses"] == 1
    assert history["taken"] == 3 and history["due"] >= 4


# ---------- Reminders ----------

def due(now):
    with get_db() as db:
        return [(r.name, r.time) for r in hs.due_reminders(db, now)]


def test_a_reminder_goes_at_its_time_once(users):
    treatment(users[ROLE_HOUSEKEEPER])
    assert due(today_at(7, 59)) == []
    assert due(today_at(8, 0)) == [("Amoxicilina 500 mg", "08:00")]
    assert due(today_at(8, 1)) == []          # already sent
    assert due(today_at(20, 29)) == [("Amoxicilina 500 mg", "20:00")]


def test_late_reminders_are_skipped(users):
    # The app was off at 08:00 and starts at 08:31: too late to be useful
    treatment(users[ROLE_HOUSEKEEPER])
    assert due(today_at(8, 31)) == []


def test_no_reminder_when_taken_turned_off_finished_or_deactivated(users):
    rosa, marta = users[ROLE_HOUSEKEEPER], users[ROLE_MANAGER]
    taken = treatment(rosa, name="Tomada")
    treatment(rosa, name="Sin aviso", reminders=False)
    treatment(rosa, name="Terminada", start_date=local_today() - timedelta(days=9),
              end_date=local_today() - timedelta(days=1))
    treatment(marta, name="De Marta")
    with get_db() as db:
        hs.take_dose(db, rosa, taken, "08:00")
        db.get(User, marta).is_active = False
    assert due(today_at(8, 0)) == []


def test_a_private_treatment_is_reminded_without_its_name(users, monkeypatch):
    rosa = users[ROLE_HOUSEKEEPER]
    treatment(rosa, name="Sertralina 50 mg", times="08:00", private=True)
    treatment(rosa, name="Losartán 50 mg", times="08:00", dose="1 tableta")
    sent = []
    monkeypatch.setattr(push_service, "send", lambda ids, title, body, url, tag=None, ttl=None: sent.append(
        (ids, title, body, url)))

    assert push_service.dose_reminders(today_at(8, 0)) == 2
    by_title = {title: (ids, body, url) for ids, title, body, url in sent}
    assert by_title["Hora de tu medicina: Losartán 50 mg"] == (
        [rosa], "1 tableta · toma de las 08:00. Márcala en Salud al tomarla.", "/health")
    private = by_title["Hora de tu medicina"]
    assert "Sertralina" not in private[1] and "08:00" in private[1]
    assert push_service.dose_reminders(today_at(8, 5)) == 0  # once


def test_a_reminder_expires_when_its_window_ends(users, monkeypatch):
    """A phone that was off must not get "take your medicine" hours later."""
    treatment(users[ROLE_HOUSEKEEPER], times="08:00, 20:00")
    lives = []
    monkeypatch.setattr(push_service, "send", lambda *args, ttl, **kwargs: lives.append(ttl))
    push_service.dose_reminders(today_at(8, 0))
    push_service.dose_reminders(today_at(20, 10))
    assert lives == [30 * 60, 20 * 60]


# ---------- Through the agent ----------

def test_an_agent_sets_dose_times_and_marks_doses(users):
    with get_db() as db:
        key = create_key(db, users[ROLE_HOUSEKEEPER], "Agente")[1]
    ctx = SimpleNamespace(headers={"authorization": f"Bearer {key}"})

    assert "added" in ms.add_treatment("Ibuprofeno 400 mg", dose_times="8:00, 16:00, 24:00", ctx=ctx)
    health = ms.get_my_health(ctx)
    [t] = health["treatments"]
    assert t["dose_times"] == ["00:00", "08:00", "16:00"] and t["reminders"] is True
    assert [d["time"] for d in health["today_doses"]] == ["00:00", "08:00", "16:00"]

    msg = ms.log_dose(t["id"], "08:00", ctx=ctx)
    assert "08:00 dose as taken" in msg
    assert "ya está marcada" in ms.log_dose(t["id"], "8:00", ctx=ctx)
    dose = next(d for d in ms.get_my_health(ctx)["today_doses"] if d["time"] == "08:00")
    assert dose["taken"] is True and dose["taken_at"]

    assert ms.get_dose_history(t["id"], 3, ctx=ctx)["dose_times"] == ["00:00", "08:00", "16:00"]
    assert "unmarked" in ms.undo_dose(dose["dose_id"], ctx=ctx)
    assert "updated" in ms.update_treatment(t["id"], dose_times="", ctx=ctx)
    assert ms.get_my_health(ctx)["today_doses"] == []

    # The household's key gets none of it
    assert ms.log_dose(t["id"], ctx=None) == ms.NEEDS_PERSONAL_KEY
    assert ms.get_dose_history(t["id"], ctx=None) == {"error": ms.NEEDS_PERSONAL_KEY}


# ---------- Medical treatments and supplements ----------

def test_a_treatment_is_medical_unless_it_says_supplement(users):
    rosa = users[ROLE_HOUSEKEEPER]
    treatment(rosa, name="Amoxicilina", times="08:00")
    vitamin = treatment(rosa, name="Vitamina D", times="08:00", kind="supplement")
    with get_db() as db:
        hs.take_dose(db, rosa, vitamin)  # an extra one
        assert [(d.name, d.time, d.kind) for d in hs.doses_for_day(db, rosa)] == [
            ("Amoxicilina", "08:00", "medical"), ("Vitamina D", "08:00", "supplement"),
            ("Vitamina D", None, "supplement")]
        hs.update_treatment(db, rosa, vitamin, kind="medical")  # moved to the other list
        assert {d.kind for d in hs.doses_for_day(db, rosa)} == {"medical"}


@pytest.mark.parametrize("kind", ["", None, "vitamina"])
def test_a_wrong_kind_is_refused(users, kind):
    with pytest.raises(ValueError, match="Tipo no válido"):
        treatment(users[ROLE_HOUSEKEEPER], kind=kind)


def test_a_supplements_reminder_says_so(users, monkeypatch):
    treatment(users[ROLE_HOUSEKEEPER], name="Vitamina D", times="08:00", kind="supplement")
    titles = []
    monkeypatch.setattr(push_service, "send", lambda ids, title, *args, **kwargs: titles.append(title))
    push_service.dose_reminders(today_at(8, 0))
    assert titles == ["Hora de tu suplemento: Vitamina D"]


def test_an_agent_can_note_and_move_a_supplement(users):
    with get_db() as db:
        key = create_key(db, users[ROLE_HOUSEKEEPER], "Agente")[1]
    ctx = SimpleNamespace(headers={"authorization": f"Bearer {key}"})
    ms.add_treatment("Omega 3", dose_times="08:00", kind="supplement", ctx=ctx)
    health = ms.get_my_health(ctx)
    assert (health["treatments"][0]["kind"], health["today_doses"][0]["kind"]) == ("supplement",) * 2
    assert "Not saved" in ms.update_treatment(health["treatments"][0]["id"], kind="otro", ctx=ctx)
    assert "updated" in ms.update_treatment(health["treatments"][0]["id"], kind="medical", ctx=ctx)
    assert ms.get_my_health(ctx)["treatments"][0]["kind"] == "medical"


# ---------- Skipping a dose ----------

def test_a_skipped_dose_is_neither_taken_nor_reminded(users):
    rosa = users[ROLE_HOUSEKEEPER]
    amox = treatment(rosa)
    with get_db() as db:
        log = hs.skip_dose(db, rosa, amox, "8:00")
        first = hs.doses_for_day(db, rosa)[0]
        assert (first.skipped, first.taken, first.log_id) == (True, False, log.id)
        with pytest.raises(ValueError, match="ya está marcada"):
            hs.skip_dose(db, rosa, amox, "08:00")
        with pytest.raises(ValueError, match="qué toma"):
            hs.skip_dose(db, rosa, amox, "")
    assert due(today_at(8, 0)) == []

    with get_db() as db:
        hs.take_dose(db, rosa, amox, "08:00")  # taken after all
        first = hs.doses_for_day(db, rosa)[0]
        assert (first.skipped, first.taken) == (False, True)
        with pytest.raises(ValueError, match="ya está marcada"):
            hs.skip_dose(db, rosa, amox, "08:00")
        hs.untake_dose(db, rosa, first.log_id)
        assert hs.doses_for_day(db, rosa)[0].log_id is None


def test_only_the_owner_skips_their_doses(users):
    amox = treatment(users[ROLE_HOUSEKEEPER])
    with get_db() as db, pytest.raises(ValueError, match="No se encontró"):
        hs.skip_dose(db, users[ROLE_MANAGER], amox, "08:00")


# ---------- The week's summary ----------

def test_the_history_tells_skipped_from_missed(users):
    rosa = users[ROLE_HOUSEKEEPER]
    yesterday = local_today() - timedelta(days=1)
    amox = treatment(rosa, start_date=yesterday, times="00:00, 00:01, 00:02")
    times_set(amox, days_ago=3)
    with get_db() as db:
        hs.take_dose(db, rosa, amox, "00:00", day=yesterday)
        hs.skip_dose(db, rosa, amox, "00:01", day=yesterday)
        history = hs.dose_history(db, rosa, amox)
    assert history["days"][0] == {"day": yesterday.isoformat(), "taken": ["00:00"], "skipped": ["00:01"],
                                  "missed": ["00:02"], "extra_doses": 0}
    assert (history["taken"], history["skipped"]) == (1, 1)


def test_nothing_is_missed_before_the_dose_times_were_set(users):
    """A medicine taken for months, noted today, must not start with a week of missed doses."""
    rosa = users[ROLE_HOUSEKEEPER]
    amox = treatment(rosa, times="00:00", start_date=local_today() - timedelta(days=90))

    def missed_before_today(db):
        # Not today's: just after midnight, a dose noted now is due right away
        return sum(len(d["missed"]) for d in hs.dose_history(db, rosa, amox)["days"][:-1])

    with get_db() as db:
        assert missed_before_today(db) == 0
    times_set(amox, days_ago=30)
    with get_db() as db:
        assert missed_before_today(db) == 6
        assert hs.adherence(db, [db.get(Treatment, amox)])[amox]["due"] == 7
        hs.update_treatment(db, rosa, amox, name="Otro nombre", dose_times="0:00")  # the same times
        assert missed_before_today(db) == 6
        hs.update_treatment(db, rosa, amox, dose_times="0:01")
        assert missed_before_today(db) == 0


# ---------- Stock ----------

def stock_of(treatment_id):
    with get_db() as db:
        return db.get(Treatment, treatment_id).stock


def test_doses_lower_the_stock_and_undoing_gives_it_back(users):
    rosa = users[ROLE_HOUSEKEEPER]
    amox = treatment(rosa, stock="3,5", units_per_dose=2)
    with get_db() as db:
        hs.skip_dose(db, rosa, amox, "08:00")
    assert stock_of(amox) == 3.5  # a skipped one uses nothing
    with get_db() as db:
        hs.take_dose(db, rosa, amox, "08:00")
        last = hs.take_dose(db, rosa, amox, "20:00").id
    assert stock_of(amox) == 0    # never below zero
    with get_db() as db:
        hs.untake_dose(db, rosa, last)
    assert stock_of(amox) == 1.5  # only what it had used


def test_undoing_a_dose_from_before_a_new_count_leaves_the_count(users):
    rosa = users[ROLE_HOUSEKEEPER]
    amox = treatment(rosa, stock=10)
    with get_db() as db:
        log = hs.take_dose(db, rosa, amox, "08:00").id
        hs.update_treatment(db, rosa, amox, stock=30)
    with get_db() as db:
        hs.untake_dose(db, rosa, log)
    assert stock_of(amox) == 30


@pytest.mark.parametrize("value", ["muchas", -1, "nan", "inf"])
def test_a_wrong_stock_is_refused(users, value):
    with pytest.raises(ValueError, match="Cuántas quedan"):
        treatment(users[ROLE_HOUSEKEEPER], stock=value)


@pytest.mark.parametrize("fields, low", [
    ({"stock": None}, False),
    ({"stock": 14}, False),                                          # 7 days, two a day
    ({"stock": 13}, True),
    ({"stock": 14, "units_per_dose": 2}, True),
    ({"stock": 4, "times": ""}, True),                               # as needed: by doses left
    ({"stock": 5, "times": ""}, False),
    ({"stock": 6, "end_date": local_today() + timedelta(days=2)}, False),  # enough until it ends
    ({"stock": 5, "end_date": local_today() + timedelta(days=2)}, True),
    ({"stock": 0, "end_date": local_today() - timedelta(days=1)}, False),  # finished
])
def test_when_a_treatment_is_running_out(users, fields, low):
    t = treatment(users[ROLE_HOUSEKEEPER], **fields)
    with get_db() as db:
        assert hs.is_low(db.get(Treatment, t)) is low


def test_running_out_is_told_once_until_its_refilled(users, monkeypatch):
    rosa = users[ROLE_HOUSEKEEPER]
    amox = treatment(rosa, stock=4)
    treatment(rosa, name="Sertralina 50 mg", stock=1, private=True)
    treatment(rosa, name="Sin contar")
    sent = []
    monkeypatch.setattr(push_service, "send", lambda ids, title, body, *a, **k: sent.append((ids, title, body)))

    assert push_service.low_stock_reminders(today_at(3)) == 0  # not at night
    assert push_service.low_stock_reminders(today_at(10)) == 2
    assert sent[0] == ([rosa], "Se acaba tu medicina: Amoxicilina 500 mg",
                       "Quedan 4 (2 días). Al comprar más, anótalo en Salud.")
    assert "Sertralina" not in "".join(sent[1][1:])
    assert push_service.low_stock_reminders(today_at(11)) == 0

    with get_db() as db:
        hs.update_treatment(db, rosa, amox, stock=60)
    assert push_service.low_stock_reminders(today_at(12)) == 0
    with get_db() as db:
        hs.update_treatment(db, rosa, amox, stock=2)
    assert push_service.low_stock_reminders(today_at(13)) == 1


def test_an_agent_skips_a_dose_and_counts_the_stock(users):
    with get_db() as db:
        key = create_key(db, users[ROLE_HOUSEKEEPER], "Agente")[1]
    ctx = SimpleNamespace(headers={"authorization": f"Bearer {key}"})
    ms.add_treatment("Losartán 50 mg", dose_times="08:00", stock=5, ctx=ctx)
    [t] = ms.get_my_health(ctx)["treatments"]
    assert (t["stock"], t["days_left"], t["running_out"]) == (5, 5, True)

    assert "08:00 dose as skipped" in ms.skip_dose(t["id"], "8:00", ctx=ctx)
    [dose] = ms.get_my_health(ctx)["today_doses"]
    assert (dose["taken"], dose["skipped"], dose["taken_at"]) == (False, True, None)
    ms.log_dose(t["id"], "8:00", ctx=ctx)
    assert ms.get_my_health(ctx)["treatments"][0]["stock"] == 4
    ms.update_treatment(t["id"], stock=-1, ctx=ctx)
    assert ms.get_my_health(ctx)["treatments"][0]["stock"] is None
    assert ms.skip_dose(t["id"], "8:00", ctx=None) == ms.NEEDS_PERSONAL_KEY
