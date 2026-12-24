"""Failure and recovery checks using only pytest-owned workspaces."""

from functools import partial
import sqlite3
from unittest.mock import MagicMock, Mock

import pytest

from career_os import app, dashboard, planning_page
from career_os.config import load_config
from career_os.db import (
    LATEST_SCHEMA_VERSION, backup_database, get_schema_version,
    initialize_database, open_connection, transaction,
)
from career_os.health import get_health_status
from career_os.planning import Planner


def test_restore_to_new_workspace(tmp_path):
    source = tmp_path / "source.db"
    initialize_database(source)
    planner = Planner(source)
    goal = planner.create_goal("Learn")
    linked = planner.create_task("Read", goal_id=goal["id"], status="done")
    other = planner.create_task("Write")
    with open_connection(source) as writer:
        with transaction(writer):
            writer.execute("UPDATE tasks SET title = 'Uncommitted'")
            snapshot = backup_database(source, tmp_path / "backups")

    restored = backup_database(snapshot, tmp_path / "restore", backup_name="restored.db")
    for path in (snapshot, restored):
        with open_connection(path, read_only=True) as conn:
            assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
            assert get_schema_version(conn) == LATEST_SCHEMA_VERSION
            assert conn.execute("SELECT COUNT(*) FROM goals").fetchone()[0] == 1
            assert conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 2
        assert Planner(path).list_goals() == [goal]
        assert Planner(path).list_tasks() == [linked, other]

    Planner(restored).update_task(linked["id"], status="todo")
    assert Planner(snapshot).get_task(linked["id"]) == linked
    assert planner.get_task(linked["id"])["title"] == "Uncommitted"
    with pytest.raises(ValueError):
        backup_database(source, tmp_path / "backups", backup_name="../escape.db")
    assert not (tmp_path / "escape.db").exists()


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("CAREER_OS_ROOT", str(tmp_path))
    config = load_config()
    config.ensure_directories()
    return config


def assert_no_metrics(monkeypatch, ready, error, hint):
    ui = Mock()
    ui.session_state = dict(db_ready=ready, db_error=error)
    monkeypatch.setattr(app, "st", ui)
    app.page_overview()
    ui.error.assert_called_once()
    assert hint in ui.error.call_args.args[0]
    ui.columns.assert_not_called()
    ui.success.assert_not_called()


@pytest.mark.parametrize("failure,hint", [
    ("directory", "permissions"), ("invalid", "backup"), ("unrelated", "System Health"),
    ("future", "compatible"), ("incomplete", "System Health"),
])
def test_unusable_database(workspace, monkeypatch, failure, hint):
    path = workspace.db_path
    if failure == "directory":
        path.mkdir()
    elif failure == "invalid":
        path.write_bytes(b"not SQLite" * 40)
    elif failure == "unrelated":
        with open_connection(path) as conn:
            conn.execute("CREATE TABLE other (id INTEGER)")
    else:
        initialize_database(path)
        with open_connection(path) as conn:
            if failure == "future":
                conn.execute("UPDATE schema_migrations SET version = ? WHERE version = 2",
                             (LATEST_SCHEMA_VERSION + 1,))
            else:
                conn.execute("ALTER TABLE tasks RENAME TO missing_tasks")
    ready, error = app._ensure_database_ready()
    assert not ready and hint in error
    health = get_health_status(workspace)["database"]
    assert not health["initialized"]
    assert_no_metrics(monkeypatch, ready, error, hint)
    if failure == "unrelated":
        with open_connection(path, read_only=True) as conn:
            assert get_schema_version(conn) == 0
            assert conn.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] == 1


def test_locked_after_startup(workspace, monkeypatch):
    path = workspace.db_path
    initialize_database(path)
    monkeypatch.setattr(dashboard, "open_connection",
                        partial(open_connection, busy_timeout_ms=25))
    with open_connection(path) as owner:
        # An ordinary WAL writer permits reads. Use an exclusive lock to block them.
        owner.execute("PRAGMA journal_mode=DELETE")
        owner.execute("BEGIN EXCLUSIVE")
        try:
            assert_no_metrics(monkeypatch, True, None, "locked")
        finally:
            owner.execute("ROLLBACK")
    assert dashboard.get_dashboard_snapshot(path).active_goals == 0


def test_missing_after_startup(workspace, monkeypatch):
    ready, message = app._ensure_database_ready(previously_present=True)
    assert not ready and "missing" in message
    assert_no_metrics(monkeypatch, True, None, "permissions")
    assert not workspace.db_path.exists()


def test_invalid_backup_is_not_published(workspace):
    workspace.db_path.write_bytes(b"invalid" * 100)
    with pytest.raises(sqlite3.DatabaseError):
        backup_database(workspace.db_path, workspace.backups_dir, backup_name="bad.db")
    assert not list(workspace.backups_dir.iterdir())


def test_page_outputs_with_mocked_streamlit(workspace, monkeypatch):
    """Exercise page functions against SQLite without an AppTest event loop."""
    initialize_database(workspace.db_path)
    planner = Planner(workspace.db_path)
    planner.create_goal("Goal")
    ui = MagicMock()
    ui.session_state = {"db_ready": True}
    monkeypatch.setattr(app, "st", ui)
    monkeypatch.setattr(planning_page, "st", ui)
    metrics = []

    def columns(count):
        result = [MagicMock() for _ in range(count)]
        for column in result:
            column.metric.side_effect = lambda label, value: metrics.append((label, value))
            column.selectbox.side_effect = lambda label, options, index=0, **kw: options[index]
        return result

    ui.columns.side_effect = columns
    app.page_overview()
    ui.title.assert_called_with("Career OS")
    assert ("Active Goals", 1) in metrics
    app.page_system_health()
    ui.title.assert_called_with("System Health")
    assert ("Initialization", "Initialized") in metrics
    ui.radio.return_value = "task"
    ui.form_submit_button.return_value = False
    planning_page.page_goals_and_tasks()
    ui.title.assert_called_with("Goals & Tasks")
    ui.form_submit_button.assert_called_with("Create task", type="primary")
    ui.error.assert_not_called()
    assert not planner.list_tasks()
