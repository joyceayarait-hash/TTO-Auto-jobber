from __future__ import annotations

from datetime import datetime, timedelta

from tiktok_auto import history
from tiktok_auto.models import Assignment


def _record(db, project_name, accepted_at, **kwargs):
    history.record_assignment(
        db,
        Assignment(
            project_name=project_name,
            accepted_at=accepted_at,
            status=kwargs.get("status", "accepted"),
            project_id=kwargs.get("project_id"),
            creator_id=kwargs.get("creator_id"),
            order_id=kwargs.get("order_id"),
        ),
    )


def test_same_name_count_zero_when_db_missing(tmp_path):
    assert history.same_name_count_in_window(tmp_path / "no.sqlite", "x", 7) == 0


def test_same_name_count_zero_when_no_match(tmp_path):
    db = tmp_path / "h.sqlite"
    history.init_db(db)
    _record(db, "other", datetime.now())
    assert history.same_name_count_in_window(db, "missing", 7) == 0


def test_same_name_count_within_window(tmp_path):
    db = tmp_path / "h.sqlite"
    history.init_db(db)
    now = datetime.now()
    _record(db, "X", now - timedelta(days=1))
    _record(db, "X", now - timedelta(days=3))
    _record(db, "X", now - timedelta(days=5))
    assert history.same_name_count_in_window(db, "X", 7, now=now) == 3


def test_same_name_count_excludes_outside_window(tmp_path):
    db = tmp_path / "h.sqlite"
    history.init_db(db)
    now = datetime.now()
    _record(db, "X", now - timedelta(days=3))
    _record(db, "X", now - timedelta(days=10))
    assert history.same_name_count_in_window(db, "X", 7, now=now) == 1


def test_same_name_count_distinct_names(tmp_path):
    db = tmp_path / "h.sqlite"
    history.init_db(db)
    now = datetime.now()
    _record(db, "A", now)
    _record(db, "A", now)
    _record(db, "B", now)
    assert history.same_name_count_in_window(db, "A", 7, now=now) == 2
    assert history.same_name_count_in_window(db, "B", 7, now=now) == 1


def test_record_with_nullable_project_id_and_creator(tmp_path):
    db = tmp_path / "h.sqlite"
    history.init_db(db)
    _record(db, "X", datetime.now())  # no project_id, no creator_id
    assert history.same_name_count_in_window(db, "X", 7) == 1
