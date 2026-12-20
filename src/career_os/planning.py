"""Validated, transactional goal and task services for an initialized workspace."""

from datetime import date
from pathlib import Path

from career_os.db import open_connection, transaction
from career_os.db import planning as store
from career_os.db.migrations import (
    GOAL_STATUSES, TASK_PRIORITIES, TASK_STATUSES, utc_now_iso,
)

DEFAULTS = {
    "goals": dict(description="", status="active", target_date=None),
    "tasks": dict(description="", status="todo", priority="medium",
                  due_date=None, goal_id=None),
}


def _check_id(value: int) -> None:
    if type(value) is not int or not 0 < value < 2**63:
        raise ValueError("Record IDs must be positive SQLite integers.")


def _validate(table: str, fields: dict) -> None:
    statuses = GOAL_STATUSES if table == "goals" else TASK_STATUSES
    if "status" in fields and fields["status"] not in statuses:
        raise ValueError("Choose a valid status.")
    if "priority" in fields and fields["priority"] not in TASK_PRIORITIES:
        raise ValueError("Choose a valid priority.")
    if fields.get("goal_id") is not None:
        _check_id(fields["goal_id"])
    for key in ("target_date", "due_date"):
        value = fields.get(key)
        if value is not None:
            try:
                if date.fromisoformat(value).isoformat() != value:
                    raise ValueError
            except (ValueError, TypeError):
                raise ValueError("Enter a valid date in YYYY-MM-DD format.") from None


class Planner:
    def __init__(self, db_path: Path | str):
        self.db_path = db_path

    def _get(self, table: str, record_id: int) -> dict:
        _check_id(record_id)
        with open_connection(self.db_path, read_only=True) as conn:
            return store.fetch(conn, table, record_id)

    def get_goal(self, goal_id: int) -> dict:
        return self._get("goals", goal_id)

    def get_task(self, task_id: int) -> dict:
        return self._get("tasks", task_id)

    def _list(self, table: str, filters: dict) -> list[dict]:
        allowed = {"status"} if table == "goals" else {"status", "priority", "goal_id"}
        if filters.keys() - allowed:
            raise ValueError("Unsupported filter.")
        _validate(table, filters)
        with open_connection(self.db_path, read_only=True) as conn:
            if filters.get("goal_id") is not None:
                store.fetch(conn, "goals", filters["goal_id"])
            return store.find(conn, table, filters)

    def list_goals(self, **filters) -> list[dict]:
        return self._list("goals", filters)

    def list_tasks(self, **filters) -> list[dict]:
        """Omit goal_id for all tasks or pass None for unassigned tasks."""
        return self._list("tasks", filters)

    def create_goal(self, title: str, **fields) -> dict:
        return self._save("goals", None, dict(fields, title=title))

    def create_task(self, title: str, **fields) -> dict:
        return self._save("tasks", None, dict(fields, title=title))

    def update_goal(self, goal_id: int, **changes) -> dict:
        _check_id(goal_id)
        return self._save("goals", goal_id, changes)

    def update_task(self, task_id: int, **changes) -> dict:
        _check_id(task_id)
        return self._save("tasks", task_id, changes)

    def _save(self, table: str, record_id: int | None, changes: dict) -> dict:
        defaults = DEFAULTS[table]
        if not changes or changes.keys() - defaults.keys() - {"title"}:
            raise ValueError("Supply one or more editable fields.")
        with open_connection(self.db_path) as conn, transaction(conn):
            previous = (store.fetch(conn, table, record_id)
                        if record_id is not None else defaults)
            values = previous | changes
            for key in ("title", "description"):
                if not isinstance(values[key], str) or "\x00" in values[key]:
                    raise ValueError(f"{key.capitalize()} must be text without nulls.")
            values["title"] = values["title"].strip()
            if not values["title"]:
                raise ValueError("Enter a title.")
            date_key = "target_date" if table == "goals" else "due_date"
            # Calendar inputs return dates. Keep datetime and noncanonical strings invalid.
            if type(values[date_key]) is date:
                values[date_key] = values[date_key].isoformat()
            _validate(table, values)
            now = utc_now_iso()
            values["updated_at"] = now
            if record_id is None:
                values["created_at"] = now
            if table == "tasks":
                if values["goal_id"] is not None:
                    store.fetch(conn, "goals", values["goal_id"])
                values["completed_at"] = None
                if values["status"] == "done":
                    values["completed_at"] = previous.get("completed_at") or now
            return store.save(conn, table, values, record_id)
