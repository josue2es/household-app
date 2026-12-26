"""The daily checks: draw, photos, reviews, deleting and expiring."""
from datetime import timedelta

import pytest

from app.database import get_db
from app.models import DEFAULT_HOUSEHOLD_ID, CheckDraw, TaskCheck
from app.services import check_service as cs
from app.services import task_service as ts
from app.services.photo_service import photo_file, save_photo
from factories import jpeg_bytes, local_today, make_task


def checks_on(day, kind=None):
    with get_db() as db:
        q = db.query(TaskCheck).filter(TaskCheck.day == day)
        if kind:
            q = q.filter(TaskCheck.kind == kind)
        return q.count()


@pytest.fixture
def six_daily_tasks():
    return [make_task(f"Tarea {i}") for i in range(6)]


def test_draws_two_photo_checks_and_two_inspections_once(six_daily_tasks):
    today = local_today()
    cs.ensure_daily_checks(today)
    assert checks_on(today, cs.KIND_PHOTO) == cs.PHOTO_CHECKS_PER_DAY
    assert checks_on(today, cs.KIND_INSPECTION) == cs.INSPECTIONS_PER_DAY
    cs.ensure_daily_checks(today)  # second visit: nothing new
    assert checks_on(today) == 4
    with get_db() as db:
        assert db.get(CheckDraw, {"household_id": DEFAULT_HOUSEHOLD_ID, "day": today}) is not None


def test_flexible_tasks_are_never_drawn():
    make_task("Refrigerador", "weekly_any")
    cs.ensure_daily_checks(local_today())
    assert checks_on(local_today()) == 0


def test_nothing_to_draw_tries_again_later():
    today = local_today()
    cs.ensure_daily_checks(today)
    with get_db() as db:
        assert db.get(CheckDraw, {"household_id": DEFAULT_HOUSEHOLD_ID, "day": today}) is None  # not recorded: tasks may be added later
    make_task("Barrer")
    cs.ensure_daily_checks(today)
    assert checks_on(today) == 1


def test_completed_task_is_not_drawn_for_a_photo(users):
    done = make_task("Ya hecha")
    with get_db() as db:
        ts.complete_task(db, done, users["housekeeper"])
    cs.ensure_daily_checks(local_today())
    with get_db() as db:
        photo_task_ids = [c.task_id for c in db.query(TaskCheck).filter_by(kind=cs.KIND_PHOTO)]
    assert done not in photo_task_ids


def test_deleting_all_of_todays_checks_does_not_redraw(six_daily_tasks):
    today = local_today()
    cs.ensure_daily_checks(today)
    with get_db() as db:
        ids = [c.id for c in db.query(TaskCheck)]
    for check_id in ids:
        with get_db() as db:
            cs.delete_check(db, check_id)
    cs.ensure_daily_checks(today)
    assert checks_on(today) == 0


def test_day_drawn_before_check_draws_existed_is_recorded_not_redrawn(six_daily_tasks):
    today = local_today()
    with get_db() as db:
        db.add(TaskCheck(day=today, kind=cs.KIND_PHOTO, slot=1, task_id=six_daily_tasks[0]))
    cs.ensure_daily_checks(today)
    assert checks_on(today) == 1
    with get_db() as db:
        assert db.get(CheckDraw, {"household_id": DEFAULT_HOUSEHOLD_ID, "day": today}) is not None


def test_proof_photo_completes_the_task(users):
    today = local_today()
    task_id = make_task("Baño")
    with get_db() as db:
        check = TaskCheck(day=today, kind=cs.KIND_PHOTO, slot=1, task_id=task_id)
        db.add(check)
        db.flush()
        check_id = check.id
    cs.submit_photo(check_id, users["housekeeper"], jpeg_bytes())
    with get_db() as db:
        check = db.get(TaskCheck, check_id)
        assert photo_file(check.photo_path).exists()
        assert ts.get_completion_on(db, task_id, today) is not None
        assert cs.task_needs_photo(db, task_id, today) is False


def test_proof_photo_only_on_its_own_day(users):
    task_id = make_task("Baño")
    with get_db() as db:
        check = TaskCheck(day=local_today() - timedelta(days=1), kind=cs.KIND_PHOTO, slot=1, task_id=task_id)
        db.add(check)
        db.flush()
        check_id = check.id
    with pytest.raises(ValueError, match="mismo día"):
        cs.submit_photo(check_id, users["housekeeper"], jpeg_bytes())


def test_when_a_check_can_be_rated():
    today = local_today()
    yesterday = today - timedelta(days=1)
    photo_today = TaskCheck(day=today, kind=cs.KIND_PHOTO)
    photo_yesterday = TaskCheck(day=yesterday, kind=cs.KIND_PHOTO)
    inspection_without_photo = TaskCheck(day=yesterday, kind=cs.KIND_INSPECTION)
    inspection_with_photo = TaskCheck(day=today, kind=cs.KIND_INSPECTION, photo_path="x.jpg")
    assert cs.can_review(photo_today, today) is False      # wait for the photo
    assert cs.can_review(photo_yesterday, today) is True   # to record it wasn't done
    assert cs.can_review(inspection_without_photo, today) is False
    assert cs.can_review(inspection_with_photo, today) is True


def test_review_validates_stars(users):
    task_id = make_task("Baño")
    with get_db() as db:
        check = TaskCheck(day=local_today(), kind=cs.KIND_INSPECTION, slot=1, task_id=task_id,
                          photo_path="x.jpg")
        db.add(check)
        db.flush()
        check_id = check.id
    with pytest.raises(ValueError, match="estrellas"):
        with get_db() as db:
            cs.review_check(db, check_id, users["manager"], 6, "")
    with get_db() as db:
        cs.review_check(db, check_id, users["manager"], 4, "  Bien  ")
    with get_db() as db:
        check = db.get(TaskCheck, check_id)
        assert (check.rating, check.comment, check.seen_at) == (4, "Bien", None)


def test_rated_check_cannot_be_deleted(users):
    task_id = make_task("Baño")
    with get_db() as db:
        check = TaskCheck(day=local_today(), kind=cs.KIND_INSPECTION, slot=1, task_id=task_id, rating=3)
        db.add(check)
        db.flush()
        check_id = check.id
    with pytest.raises(ValueError, match="ya fue evaluada"):
        with get_db() as db:
            cs.delete_check(db, check_id)


def test_purge_deletes_only_unrated_checks_past_their_time():
    today = local_today()
    rows = {  # name: (days ago, rated?, with photo?)
        "today": (0, False, False),
        "1 day": (1, False, False),
        "2 days": (2, False, True),
        "3 days": (3, False, True),
        "10 days": (10, False, False),
        "3 days, rated": (3, True, True),
    }
    paths = {}
    task_ids = {name: make_task(name) for name in rows}  # before the session below: SQLite locks
    with get_db() as db:
        for slot, (name, (ago, rated, with_photo)) in enumerate(rows.items(), start=1):
            check = TaskCheck(day=today - timedelta(days=ago), kind=cs.KIND_INSPECTION, slot=slot,
                              task_id=task_ids[name], rating=4 if rated else None)
            db.add(check)
            db.flush()
            if with_photo:
                check.photo_path = paths[name] = save_photo(jpeg_bytes(), check.day, check.id)

    # The pending list already ignores the ones about to go
    with get_db() as db:
        assert all(d >= today - timedelta(days=cs.PENDING_KEEP_DAYS)
                   for d in cs.pending_review_days(db, today))

    assert cs.purge_stale_checks(today) == 2
    with get_db() as db:
        assert sorted((today - c.day).days for c in db.query(TaskCheck)) == [0, 1, 2, 3]
    assert photo_file(paths["3 days"]) is None or not photo_file(paths["3 days"]).exists()
    assert photo_file(paths["2 days"]).exists()
    assert photo_file(paths["3 days, rated"]).exists()
    assert cs.purge_stale_checks(today) == 0


def test_pending_count_for_the_manager(users):
    today = local_today()
    with get_db() as db:
        db.add_all([
            # Today's inspection: still to be done (counts)
            TaskCheck(day=today, kind=cs.KIND_INSPECTION, slot=1, task_id=make_task("a")),
            # Today's photo task without a photo: the housekeeper's turn (doesn't count)
            TaskCheck(day=today, kind=cs.KIND_PHOTO, slot=1, task_id=make_task("b")),
            # Yesterday's photo task without a photo: can be rated as not done (counts)
            TaskCheck(day=today - timedelta(days=1), kind=cs.KIND_PHOTO, slot=1, task_id=make_task("c")),
            # Rated: nothing to do (doesn't count)
            TaskCheck(day=today, kind=cs.KIND_INSPECTION, slot=2, task_id=make_task("d"), rating=5),
        ])
    with get_db() as db:
        assert cs.pending_review_count(db, today) == 2
        assert cs.pending_review_days(db, today) == [today - timedelta(days=1)]


def test_only_housekeeper_or_unassigned_tasks_are_drawn(users):
    anas = [make_task(f"Pagar {i}", assigned_to_user_id=users["admin"]) for i in range(4)]
    martas = [make_task(f"Revisar {i}", assigned_to_user_id=users["manager"]) for i in range(4)]
    rosas = make_task("Planchar", assigned_to_user_id=users["housekeeper"])
    anyones = make_task("Barrer")
    cs.ensure_daily_checks(local_today())
    with get_db() as db:
        drawn = {c.task_id for c in db.query(TaskCheck)}
    assert drawn == {rosas, anyones}
    assert not drawn & set(anas + martas)


def test_deleting_a_task_removes_its_unrated_checks(users):
    today = local_today()
    task_id = make_task("Baño")
    with get_db() as db:
        pending = TaskCheck(day=today, kind=cs.KIND_PHOTO, slot=1, task_id=task_id)
        rated = TaskCheck(day=today - timedelta(days=3), kind=cs.KIND_PHOTO, slot=1, task_id=task_id, rating=5)
        db.add_all([pending, rated])
        db.flush()
        pending.photo_path = save_photo(jpeg_bytes(), today, pending.id)
    with get_db() as db:
        photos = cs.delete_unrated_checks_of_task(db, task_id)
    with get_db() as db:
        assert [c.rating for c in db.query(TaskCheck)] == [5]  # the history stays
    assert len(photos) == 1
