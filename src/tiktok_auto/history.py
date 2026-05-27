from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

from .models import Assignment

_SCHEMA = """
CREATE TABLE IF NOT EXISTS assignments (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id    TEXT NOT NULL,
    creator_id    TEXT NOT NULL,
    assigned_at   TEXT NOT NULL,
    order_id      TEXT NOT NULL,
    status        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_assignments_project_creator
    ON assignments (project_id, creator_id);
CREATE INDEX IF NOT EXISTS idx_assignments_creator_time
    ON assignments (creator_id, assigned_at);
"""


@contextmanager
def _connect(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db(path: Path) -> None:
    with _connect(path) as conn:
        conn.executescript(_SCHEMA)


def record_assignment(path: Path, assignment: Assignment) -> None:
    with _connect(path) as conn:
        conn.execute(
            "INSERT INTO assignments (project_id, creator_id, assigned_at, order_id, status) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                assignment.project_id,
                assignment.creator_id,
                assignment.assigned_at.isoformat(),
                assignment.order_id,
                assignment.status,
            ),
        )


def creators_assigned_in_window(
    path: Path, project_id: str, days: int, now: datetime | None = None
) -> set[str]:
    now = now or datetime.now()
    cutoff = (now - timedelta(days=days)).isoformat()
    with _connect(path) as conn:
        rows = conn.execute(
            "SELECT DISTINCT creator_id FROM assignments "
            "WHERE project_id = ? AND assigned_at >= ?",
            (project_id, cutoff),
        ).fetchall()
    return {row[0] for row in rows}


def last_assigned_at(path: Path, creator_ids: list[str]) -> dict[str, datetime | None]:
    if not creator_ids:
        return {}
    placeholders = ",".join("?" for _ in creator_ids)
    with _connect(path) as conn:
        rows = conn.execute(
            f"SELECT creator_id, MAX(assigned_at) FROM assignments "
            f"WHERE creator_id IN ({placeholders}) GROUP BY creator_id",
            creator_ids,
        ).fetchall()
    found = {cid: datetime.fromisoformat(ts) for cid, ts in rows if ts is not None}
    return {cid: found.get(cid) for cid in creator_ids}
