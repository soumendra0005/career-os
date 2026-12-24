"""Automated tests for the SQLite persistence layer (Phase 3.2)."""

from __future__ import annotations

from pathlib import Path
import sqlite3

import pytest

from career_os.config import load_config
from career_os.db import (
    LATEST_SCHEMA_VERSION,
    UnsupportedSchemaVersionError,
    backup_database,
    get_schema_version,
    initialize_database,
    open_connection,
    transaction,
)
from career_os.db.migrations import utc_now_iso
from career_os.health import get_health_status


def test_initialize_creates_required_tables_and_tracks_version(tmp_path: Path) -> None:
    db_path = tmp_path / "local" / "data" / "career_os.db"
    version = initialize_database(db_path)

    assert db_path.is_file()
    assert version == LATEST_SCHEMA_VERSION

    with open_connection(db_path) as conn:
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {"schema_migrations", "app_settings", "goals", "tasks"}.issubset(tables)
        assert get_schema_version(conn) == LATEST_SCHEMA_VERSION
        fk_enabled = conn.execute("PRAGMA foreign_keys").fetchone()[0]
        assert fk_enabled == 1
        journal_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert journal_mode.lower() == "wal"


def test_repeated_initialization_is_idempotent_and_preserves_data(tmp_path: Path) -> None:
    db_path = tmp_path / "career_os.db"
    initialize_database(db_path)

    now = utc_now_iso()
    with open_connection(db_path) as conn:
        with transaction(conn):
            conn.execute(
                "INSERT INTO app_settings (key, value, updated_at) VALUES (?, ?, ?)",
                ("theme", "default", now),
            )
            conn.execute(
                "INSERT INTO goals (title, created_at, updated_at) VALUES (?, ?, ?)",
                ("Sample test goal", now, now),
            )

    # Re-run initialization
    version = initialize_database(db_path)
    assert version == LATEST_SCHEMA_VERSION

    with open_connection(db_path) as conn:
        migrations_count = conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0]
        settings_count = conn.execute("SELECT COUNT(*) FROM app_settings").fetchone()[0]
        goals_count = conn.execute("SELECT COUNT(*) FROM goals").fetchone()[0]

    assert migrations_count == LATEST_SCHEMA_VERSION
    assert settings_count == 1
    assert goals_count == 1


def test_foreign_key_enforcement_and_on_delete_set_null(tmp_path: Path) -> None:
    db_path = tmp_path / "career_os.db"
    initialize_database(db_path)
    now = utc_now_iso()

    with open_connection(db_path) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            with transaction(conn):
                conn.execute(
                    "INSERT INTO tasks (goal_id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
                    (999, "Orphan goal ref", now, now),
                )

        with transaction(conn):
            cursor = conn.execute(
                "INSERT INTO goals (title, created_at, updated_at) VALUES (?, ?, ?)",
                ("Temp goal", now, now),
            )
            goal_id = cursor.lastrowid
            conn.execute(
                "INSERT INTO tasks (goal_id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (goal_id, "Linked task", now, now),
            )

        with transaction(conn):
            conn.execute("DELETE FROM goals WHERE id = ?", (goal_id,))

        row = conn.execute("SELECT goal_id FROM tasks WHERE title = ?", ("Linked task",)).fetchone()
        assert row is not None
        assert row["goal_id"] is None


def test_schema_check_constraints(tmp_path: Path) -> None:
    db_path = tmp_path / "career_os.db"
    initialize_database(db_path)
    now = utc_now_iso()

    with open_connection(db_path) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO goals (title, status, created_at, updated_at) VALUES (?, ?, ?, ?)",
                ("Invalid status", "unknown", now, now),
            )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO tasks (title, priority, created_at, updated_at) VALUES (?, ?, ?, ?)",
                ("Invalid priority", "critical", now, now),
            )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO tasks (title, created_at, updated_at) VALUES (?, ?, ?)",
                ("   ", now, now),
            )


def test_transaction_rollback_and_connection_cleanup(tmp_path: Path) -> None:
    db_path = tmp_path / "career_os.db"
    initialize_database(db_path)
    now = utc_now_iso()

    with open_connection(db_path) as conn:
        with pytest.raises(RuntimeError, match="boom"):
            with transaction(conn):
                conn.execute(
                    "INSERT INTO app_settings (key, value, updated_at) VALUES (?, ?, ?)",
                    ("rollback_key", "temp", now),
                )
                raise RuntimeError("boom")

        count = conn.execute(
            "SELECT COUNT(*) FROM app_settings WHERE key = ?", ("rollback_key",)
        ).fetchone()[0]
        assert count == 0

    # Connection must be closed after exiting open_connection context
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")


def test_unsupported_newer_schema_version_fails_safely(tmp_path: Path) -> None:
    db_path = tmp_path / "career_os.db"
    initialize_database(db_path)

    with open_connection(db_path) as conn:
        with transaction(conn):
            conn.execute(
                "INSERT INTO schema_migrations (version, description, applied_at) VALUES (?, ?, ?)",
                (LATEST_SCHEMA_VERSION + 10, "Future schema", utc_now_iso()),
            )

    with pytest.raises(UnsupportedSchemaVersionError):
        initialize_database(db_path)


def test_backup_database_creates_consistent_copy(tmp_path: Path) -> None:
    db_path = tmp_path / "local" / "data" / "career_os.db"
    backup_dir = tmp_path / "local" / "backups"
    initialize_database(db_path)

    now = utc_now_iso()
    with open_connection(db_path) as conn:
        with transaction(conn):
            conn.execute(
                "INSERT INTO goals (title, created_at, updated_at) VALUES (?, ?, ?)",
                ("Backup test goal", now, now),
            )

    backup_path = backup_database(db_path, backup_dir, backup_name="test-backup.db")
    assert backup_path.is_file()

    with open_connection(backup_path, read_only=True, enable_wal=False) as backup_conn:
        integrity = backup_conn.execute("PRAGMA integrity_check").fetchone()[0]
        assert integrity == "ok"
        row = backup_conn.execute("SELECT title FROM goals").fetchone()
        assert row is not None
        assert row["title"] == "Backup test goal"

    # Refuse to silently overwrite an existing backup or the source database
    with pytest.raises(FileExistsError):
        backup_database(db_path, backup_dir, backup_name="test-backup.db")
    with pytest.raises(ValueError, match="source database"):
        backup_database(db_path, db_path.parent, backup_name=db_path.name)


def test_health_inspection_is_read_only_and_reports_initialized_db(tmp_path: Path) -> None:
    config = load_config(project_root=tmp_path)

    # Before initialization: must not create DB or directories
    before = get_health_status(config)
    assert before["database"]["exists"] is False
    assert before["database"]["connected"] is False
    assert before["database"]["initialized"] is False
    assert not config.db_path.exists()

    # After initialization: reports factual status
    initialize_database(config.db_path)
    after = get_health_status(config)
    assert after["database"]["exists"] is True
    assert after["database"]["connected"] is True
    assert after["database"]["initialized"] is True
    assert after["database"]["schema_version"] == LATEST_SCHEMA_VERSION
    assert isinstance(after["database"]["file_size_bytes"], int)
    assert after["database"]["file_size_bytes"] > 0
