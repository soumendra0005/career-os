"""Read-only dashboard metrics and task queries backed by SQLite."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
import sqlite3
from typing import Any

from career_os.db.connection import open_connection
from career_os.db.migrations import TASK_STATUSES

PENDING_STATUSES: tuple[str, ...] = ("todo", "in_progress", "blocked")
_PENDING_PLACEHOLDERS = ", ".join("?" for _ in PENDING_STATUSES)
_PRIORITY_ORDER_SQL = (
    "CASE priority "
    "WHEN 'urgent' THEN 0 "
    "WHEN 'high' THEN 1 "
    "WHEN 'medium' THEN 2 "
    "WHEN 'low' THEN 3 "
    "ELSE 4 END"
)


@dataclass(frozen=True, slots=True)
class TaskSummary:
    """Lightweight read-only projection of a task row for the dashboard."""

    id: int
    title: str
    status: str
    priority: str
    due_date: str | None
    goal_id: int | None


@dataclass(frozen=True, slots=True)
class DashboardSnapshot:
    """Snapshot of factual Career OS Overview metrics for a given reference date."""

    reference_date: date
    upcoming_end_date: date
    active_goals: int
    pending_tasks: int
    completed_tasks: int
    overdue_tasks: int
    task_distribution: dict[str, int]
    todays_priorities: tuple[TaskSummary, ...]
    upcoming_deadlines: tuple[TaskSummary, ...]


def empty_snapshot(reference_date: date | None = None) -> DashboardSnapshot:
    """Return a zeroed DashboardSnapshot when the database is unavailable."""
    today = reference_date or date.today()
    return DashboardSnapshot(
        reference_date=today,
        upcoming_end_date=today + timedelta(days=7),
        active_goals=0,
        pending_tasks=0,
        completed_tasks=0,
        overdue_tasks=0,
        task_distribution={status: 0 for status in TASK_STATUSES},
        todays_priorities=(),
        upcoming_deadlines=(),
    )


def _row_to_task_summary(row: sqlite3.Row) -> TaskSummary:
    return TaskSummary(
        id=int(row["id"]),
        title=str(row["title"]),
        status=str(row["status"]),
        priority=str(row["priority"]),
        due_date=str(row["due_date"]) if row["due_date"] is not None else None,
        goal_id=int(row["goal_id"]) if row["goal_id"] is not None else None,
    )


def get_dashboard_snapshot(
    db_path: Path | str,
    *,
    reference_date: date | None = None,
) -> DashboardSnapshot:
    """Query SQLite strictly read-only and compute Overview dashboard metrics.

    Date boundaries (using local calendar date or supplied reference_date):
    - Overdue tasks: pending tasks with due_date < reference_date.
    - Today's priorities: pending tasks with due_date == reference_date,
      ordered by priority (urgent, high, medium, low) then id ASC.
    - Upcoming deadlines: pending tasks with
      reference_date < due_date <= reference_date + 7 calendar days,
      ordered by due_date ASC, priority, id ASC.
    """
    today = reference_date or date.today()
    today_iso = today.isoformat()
    upcoming_end = today + timedelta(days=7)
    upcoming_end_iso = upcoming_end.isoformat()

    path = Path(db_path)
    if not path.is_file():
        return empty_snapshot(reference_date=today)

    with open_connection(path, read_only=True, enable_wal=False) as conn:
        active_goals = int(
            conn.execute(
                "SELECT COUNT(*) FROM goals WHERE status = ?",
                ("active",),
            ).fetchone()[0]
        )

        distribution: dict[str, int] = {status: 0 for status in TASK_STATUSES}
        for row in conn.execute(
            "SELECT status, COUNT(*) AS cnt FROM tasks GROUP BY status"
        ).fetchall():
            status_key = str(row["status"])
            if status_key in distribution:
                distribution[status_key] = int(row["cnt"])

        pending_tasks = sum(distribution[s] for s in PENDING_STATUSES)
        completed_tasks = distribution["done"]

        overdue_tasks = int(
            conn.execute(
                f"SELECT COUNT(*) FROM tasks "
                f"WHERE status IN ({_PENDING_PLACEHOLDERS}) "
                f"AND due_date IS NOT NULL AND due_date < ?",
                (*PENDING_STATUSES, today_iso),
            ).fetchone()[0]
        )

        today_rows = conn.execute(
            f"SELECT id, title, status, priority, due_date, goal_id FROM tasks "
            f"WHERE status IN ({_PENDING_PLACEHOLDERS}) AND due_date = ? "
            f"ORDER BY {_PRIORITY_ORDER_SQL}, id ASC",
            (*PENDING_STATUSES, today_iso),
        ).fetchall()

        upcoming_rows = conn.execute(
            f"SELECT id, title, status, priority, due_date, goal_id FROM tasks "
            f"WHERE status IN ({_PENDING_PLACEHOLDERS}) "
            f"AND due_date IS NOT NULL AND due_date > ? AND due_date <= ? "
            f"ORDER BY due_date ASC, {_PRIORITY_ORDER_SQL}, id ASC",
            (*PENDING_STATUSES, today_iso, upcoming_end_iso),
        ).fetchall()

    return DashboardSnapshot(
        reference_date=today,
        upcoming_end_date=upcoming_end,
        active_goals=active_goals,
        pending_tasks=pending_tasks,
        completed_tasks=completed_tasks,
        overdue_tasks=overdue_tasks,
        task_distribution=distribution,
        todays_priorities=tuple(_row_to_task_summary(r) for r in today_rows),
        upcoming_deadlines=tuple(_row_to_task_summary(r) for r in upcoming_rows),
    )


def format_bytes(size_bytes: int | None) -> str:
    """Format a byte count into a human-readable string."""
    if size_bytes is None:
        return "N/A"
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes / (1024 * 1024):.2f} MB"
