"""Deterministic unit tests for read-only dashboard metrics (Phase 3.3)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from career_os.dashboard import format_bytes, get_dashboard_snapshot
from career_os.db import initialize_database, open_connection, transaction
from career_os.db.migrations import TASK_STATUSES, utc_now_iso


def test_empty_database_metrics(tmp_path: Path) -> None:
    db_path = tmp_path / "career_os.db"
    initialize_database(db_path)

    ref = date(2026, 12, 20)
    snap = get_dashboard_snapshot(db_path, reference_date=ref)

    assert snap.active_goals == 0
    assert snap.pending_tasks == 0
    assert snap.completed_tasks == 0
    assert snap.overdue_tasks == 0
    assert snap.task_distribution == {status: 0 for status in TASK_STATUSES}
    assert snap.todays_priorities == ()
    assert snap.upcoming_deadlines == ()


def test_missing_database_is_read_only_and_returns_zeroed_snapshot(tmp_path: Path) -> None:
    db_path = tmp_path / "nonexistent" / "career_os.db"
    snap = get_dashboard_snapshot(db_path, reference_date=date(2026, 12, 20))

    assert not db_path.exists()
    assert snap.active_goals == 0
    assert snap.pending_tasks == 0


def test_mixed_statuses_overdue_today_upcoming_and_ordering(tmp_path: Path) -> None:
    db_path = tmp_path / "career_os.db"
    initialize_database(db_path)
    now = utc_now_iso()
    ref = date(2026, 12, 20)

    with open_connection(db_path) as conn:
        with transaction(conn):
            # Goals: 2 active, 1 paused, 1 completed
            conn.executemany(
                "INSERT INTO goals (title, status, created_at, updated_at) VALUES (?, ?, ?, ?)",
                [
                    ("G1", "active", now, now),
                    ("G2", "active", now, now),
                    ("G3", "paused", now, now),
                    ("G4", "completed", now, now),
                ],
            )
            # Tasks covering overdue, today (priority ordering), upcoming boundaries, done, cancelled
            conn.executemany(
                "INSERT INTO tasks (title, status, priority, due_date, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                [
                    ("Overdue todo", "todo", "high", "2026-12-19", now, now),
                    ("Overdue blocked", "blocked", "low", "2026-12-10", now, now),
                    ("Today low", "todo", "low", "2026-12-20", now, now),
                    ("Today urgent", "in_progress", "urgent", "2026-12-20", now, now),
                    ("Today high", "todo", "high", "2026-12-20", now, now),
                    ("Upcoming day 1", "todo", "medium", "2026-12-21", now, now),
                    ("Upcoming day 7 edge", "todo", "high", "2026-12-27", now, now),
                    ("Beyond window day 8", "todo", "urgent", "2026-12-28", now, now),
                    ("Done past", "done", "high", "2026-12-18", now, now),
                    ("Cancelled past", "cancelled", "urgent", "2026-12-18", now, now),
                ],
            )

    snap = get_dashboard_snapshot(db_path, reference_date=ref)

    assert snap.active_goals == 2
    assert snap.pending_tasks == 8
    assert snap.completed_tasks == 1
    assert snap.overdue_tasks == 2

    # Distribution includes all valid statuses; cancelled excluded from pending
    assert snap.task_distribution == {
        "todo": 6,
        "in_progress": 1,
        "blocked": 1,
        "done": 1,
        "cancelled": 1,
    }

    # Today's priorities ordered deterministically by priority then id
    assert [t.title for t in snap.todays_priorities] == [
        "Today urgent",
        "Today high",
        "Today low",
    ]

    # Upcoming deadlines: exclusive of today, inclusive of today + 7 days
    assert [t.title for t in snap.upcoming_deadlines] == [
        "Upcoming day 1",
        "Upcoming day 7 edge",
    ]


def test_format_bytes_human_readable() -> None:
    assert format_bytes(None) == "N/A"
    assert format_bytes(512) == "512 B"
    assert format_bytes(2048) == "2.0 KB"
    assert format_bytes(2 * 1024 * 1024) == "2.00 MB"
