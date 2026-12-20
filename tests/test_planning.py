"""Phase 3.4 service integration against isolated SQLite files."""

from datetime import date, datetime, timedelta

import pytest

from career_os.dashboard import get_dashboard_snapshot
from career_os.db import initialize_database
from career_os.planning import Planner
from career_os.planning_page import _calendar_date


@pytest.fixture
def planner(tmp_path):
    path = tmp_path / "test.db"
    initialize_database(path)
    return Planner(path)


@pytest.mark.parametrize("kind,field", [("goal", "target_date"), ("task", "due_date")])
def test_calendar_round_trip(planner, kind, field):
    create = getattr(planner, f"create_{kind}")
    update = getattr(planner, f"update_{kind}")
    get = getattr(planner, f"get_{kind}")
    empty = create("Optional", **{field: None})
    assert empty[field] is None and _calendar_date(empty[field]) is None
    row = create("Calendar", **{field: date(2027, 1, 31)})
    assert get(row["id"])[field] == "2027-01-31"
    for iso in ("2000-02-29", "2027-01-31", "2028-02-29", "2050-12-31"):
        selected = _calendar_date(iso)
        assert selected == date.fromisoformat(iso)
        update(row["id"], **{field: selected})
        assert get(row["id"])[field] == iso
    update(row["id"], **{field: None})
    assert get(row["id"])[field] is None
    update(row["id"], **{field: "2027-01-31"})
    for invalid in ("2027-02-29", "1900-02-29", "2027-04-31", "31/01/2027",
                    "20270131", "", datetime(2027, 1, 31)):
        with pytest.raises(ValueError, match="YYYY-MM-DD"):
            update(row["id"], **{field: invalid})
    assert get(row["id"])[field] == "2027-01-31"


def test_persistence_and_assignment(planner):
    goal = planner.create_goal("  Learn  ", target_date="2028-02-29")
    assert goal["title"] == "Learn"
    assert datetime.fromisoformat(goal["created_at"]).utcoffset() == timedelta(0)
    task = planner.create_task("Read", goal_id=goal["id"])
    assert task["priority"] == "medium" and task["status"] == "todo"
    archived = planner.update_goal(goal["id"], status="archived", description="Later")
    reopened = Planner(planner.db_path)
    assert reopened.get_goal(goal["id"]) == archived
    assert reopened.list_goals(status="archived") == [archived]
    assert reopened.get_task(task["id"]) == task
    changed = reopened.update_task(task["id"], goal_id=None, title="Review")
    assert changed["title"] == "Review"
    assert planner.list_tasks(goal_id=None) == [changed]


def test_clock_and_reopening(planner, monkeypatch):
    times = [f"2026-12-20T00:00:0{i}+00:00" for i in range(6)]
    monkeypatch.setattr("career_os.planning.utc_now_iso", iter(times).__next__)
    task = planner.create_task("First", status="done")
    assert task["completed_at"] == task["created_at"] == times[0]
    edited = planner.update_task(task["id"], priority="urgent")
    assert edited["completed_at"] == edited["created_at"] == times[0]
    assert edited["updated_at"] == times[1]
    for i, status in enumerate(["in_progress", "blocked", "done", "cancelled"], 2):
        updated = planner.update_task(task["id"], status=status)
        assert updated["completed_at"] == (times[i] if status == "done" else None)
        assert planner.get_task(task["id"]) == updated


def test_invalid_changes_are_atomic(planner):
    task = planner.create_task("Keep")
    for changes in [
        {"title": " \t"}, {"title": None}, {"status": "active"},
        {"priority": "critical"}, {"goal_id": True}, {"goal_id": -1},
        {"due_date": "20260201"}, {"due_date": "2026-02-29"},
        {"due_date": 5}, {"created_at": "never"}, {"description": None}, {},
    ]:
        with pytest.raises(ValueError):
            planner.update_task(task["id"], **changes)
    for fields in [{"status": "done"}, {"target_date": "2026-13-01"}]:
        with pytest.raises(ValueError):
            planner.create_goal("Invalid", **fields)
    with pytest.raises(ValueError):
        planner.list_tasks(priority="unknown")
    with pytest.raises(ValueError):
        planner.update_goal(None, title="Invalid")
    assert planner.list_goals() == []
    assert planner.list_tasks() == [task]


def test_missing_records(planner):
    for get in (planner.get_task, planner.get_goal):
        with pytest.raises(LookupError):
            get(42)
    for update in (planner.update_task, planner.update_goal):
        with pytest.raises(LookupError):
            update(42, title="Missing")
    with pytest.raises(LookupError):
        planner.create_task("Missing", goal_id=42)
    task = planner.create_task("Original")
    with pytest.raises(LookupError):
        planner.update_task(task["id"], title="Changed", goal_id=42)
    assert planner.list_tasks() == [task]


def test_order_and_filters(planner):
    later = planner.create_goal("Later")
    first = planner.create_goal("First", target_date="2026-12-21")
    assert planner.list_goals() == [first, later]
    fields = dict(goal_id=first["id"], due_date="2026-12-21")
    none = planner.create_task("Undated")
    low = planner.create_task("Low", priority="low", **fields)
    a = planner.create_task("A", priority="urgent", **fields)
    b = planner.create_task("B", priority="urgent", **fields)
    early = planner.create_task("Earlier", due_date="2026-12-20", status="blocked")
    assert planner.list_tasks() == [early, a, b, low, none]
    assert planner.list_tasks(status="todo", priority="urgent", goal_id=first["id"]) == [a, b]
    assert planner.list_tasks(goal_id=later["id"]) == []


def test_overview_after_commits(planner):
    def snapshot():
        return get_dashboard_snapshot(planner.db_path, reference_date=date(2026, 12, 20))

    goal = planner.create_goal("Active")
    task = planner.create_task("Due", due_date="2026-12-19", goal_id=goal["id"])
    before = snapshot()
    assert before.active_goals == before.pending_tasks == before.overdue_tasks == 1
    planner.update_goal(goal["id"], status="archived")
    planner.update_task(task["id"], status="done")
    done = snapshot()
    assert done.active_goals == done.pending_tasks == done.overdue_tasks == 0
    assert done.completed_tasks == 1
    planner.update_task(task["id"], status="todo", due_date="2026-12-20")
    assert snapshot().todays_priorities[0].id == task["id"]
    planner.update_task(task["id"], status="cancelled")
    final = snapshot()
    assert final.task_distribution["cancelled"] == 1
    assert final.pending_tasks == final.completed_tasks == 0
