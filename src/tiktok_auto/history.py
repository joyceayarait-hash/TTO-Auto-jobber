from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

from .models import Assignment

_SCHEMA = """
CREATE TABLE IF NOT EXISTS assignments (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    project_name  TEXT NOT NULL,
    project_id    TEXT,
    creator_id    TEXT,
    accepted_at   TEXT NOT NULL,
    order_id      TEXT,
    status        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_assignments_name_time
    ON assignments (project_name, accepted_at);
CREATE INDEX IF NOT EXISTS idx_assignments_project_creator
    ON assignments (project_id, creator_id);
CREATE INDEX IF NOT EXISTS idx_assignments_creator_time
    ON assignments (creator_id, accepted_at);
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
            "INSERT INTO assignments "
            "(project_name, project_id, creator_id, accepted_at, order_id, status) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                assignment.project_name,
                assignment.project_id,
                assignment.creator_id,
                assignment.accepted_at.isoformat(),
                assignment.order_id,
                assignment.status,
            ),
        )


def same_name_count_in_window(
    path: Path, project_name: str, days: int, now: datetime | None = None
) -> int:
    if not path.exists():
        return 0
    now = now or datetime.now()
    cutoff = (now - timedelta(days=days)).isoformat()
    with _connect(path) as conn:
        row = conn.execute(
            "SELECT COUNT(*) FROM assignments "
            "WHERE project_name = ? AND accepted_at >= ?",
            (project_name, cutoff),
        ).fetchone()
    return int(row[0]) if row else 0


def creators_assigned_in_window(
    path: Path, project_id: str, days: int, now: datetime | None = None
) -> set[str]:
    if not path.exists():
        return set()
    now = now or datetime.now()
    cutoff = (now - timedelta(days=days)).isoformat()
    with _connect(path) as conn:
        rows = conn.execute(
            "SELECT DISTINCT creator_id FROM assignments "
            "WHERE project_id = ? AND accepted_at >= ? AND creator_id IS NOT NULL",
            (project_id, cutoff),
        ).fetchall()
    return {row[0] for row in rows}


def creators_assigned_to_project(path: Path, project_id: str) -> set[str]:
    """All creator_ids ever assigned to this project (no time window). Empty if db absent."""
    if not path.exists() or not project_id:
        return set()
    with _connect(path) as conn:
        rows = conn.execute(
            "SELECT DISTINCT creator_id FROM assignments "
            "WHERE project_id = ? AND creator_id IS NOT NULL",
            (project_id,),
        ).fetchall()
    return {row[0] for row in rows}


def last_assigned_at(path: Path, creator_ids: list[str]) -> dict[str, datetime | None]:
    if not creator_ids or not path.exists():
        return {cid: None for cid in creator_ids}
    placeholders = ",".join("?" for _ in creator_ids)
    with _connect(path) as conn:
        rows = conn.execute(
            f"SELECT creator_id, MAX(accepted_at) FROM assignments "
            f"WHERE creator_id IN ({placeholders}) "
            f"AND creator_id IS NOT NULL GROUP BY creator_id",
            creator_ids,
        ).fetchall()
    found = {cid: datetime.fromisoformat(ts) for cid, ts in rows if ts is not None}
    return {cid: found.get(cid) for cid in creator_ids}
