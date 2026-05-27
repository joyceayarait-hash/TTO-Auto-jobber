from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

import yaml

from tiktok_auto import history
from tiktok_auto.models import Assignment

CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"


def test_all_yaml_configs_load():
    for name in ["runtime.yaml", "categories.yaml", "filters.yaml"]:
        path = CONFIG_DIR / name
        assert path.exists(), f"missing {path}"
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert isinstance(data, dict) and data, f"{name} did not parse to a non-empty dict"


def test_history_init_creates_assignments_table(tmp_path):
    db = tmp_path / "h.sqlite"
    history.init_db(db)
    with sqlite3.connect(str(db)) as conn:
        tables = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()}
    assert "assignments" in tables


def test_history_record_and_dedup_window(tmp_path):
    db = tmp_path / "h.sqlite"
    history.init_db(db)
    history.record_assignment(
        db,
        Assignment(
            project_id="p1",
            creator_id="c1",
            assigned_at=datetime.now(),
            order_id="o1",
            status="sent",
        ),
    )
    assigned = history.creators_assigned_in_window(db, "p1", days=7)
    assert assigned == {"c1"}
