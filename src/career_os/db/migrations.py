"""Versioned SQLite schema migrations for Career OS."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import sqlite3

from career_os.db.connection import open_connection, transaction
from career_os.db import automation_schema

GOAL_STATUSES: tuple[str, ...] = ("active", "paused", "completed", "archived")
TASK_STATUSES: tuple[str, ...] = ("todo", "in_progress", "blocked", "done", "cancelled")
TASK_PRIORITIES: tuple[str, ...] = ("low", "medium", "high", "urgent")


class UnsupportedSchemaVersionError(RuntimeError):
    """Raised when the database schema is incompatible with the current operation."""


@dataclass(frozen=True, slots=True)
class Migration:
    """A single versioned, forward-only schema migration."""

    version: int
    description: str
    statements: tuple[str, ...]


_SCHEMA_V1_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS app_settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS goals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL CHECK (length(trim(title)) > 0),
        description TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'active'
            CHECK (status IN ('active', 'paused', 'completed', 'archived')),
        target_date TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        goal_id INTEGER,
        title TEXT NOT NULL CHECK (length(trim(title)) > 0),
        description TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'todo'
            CHECK (status IN ('todo', 'in_progress', 'blocked', 'done', 'cancelled')),
        priority TEXT NOT NULL DEFAULT 'medium'
            CHECK (priority IN ('low', 'medium', 'high', 'urgent')),
        due_date TEXT,
        completed_at TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        FOREIGN KEY (goal_id) REFERENCES goals (id) ON DELETE SET NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_goals_status ON goals (status)",
    "CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks (status)",
    "CREATE INDEX IF NOT EXISTS idx_tasks_priority ON tasks (priority)",
    "CREATE INDEX IF NOT EXISTS idx_tasks_goal_id ON tasks (goal_id)",
)

MIGRATIONS: tuple[Migration, ...] = (
    Migration(
        version=1,
        description="Initial schema: app_settings, goals, tasks",
        statements=_SCHEMA_V1_STATEMENTS,
    ),
    Migration(2, "Automation persistence", automation_schema.STATEMENTS),
)

LATEST_SCHEMA_VERSION: int = MIGRATIONS[-1].version if MIGRATIONS else 0


def utc_now_iso() -> str:
    """Return the current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _ensure_migrations_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            description TEXT NOT NULL,
            applied_at TEXT NOT NULL
        )
        """
    )


def get_schema_version(conn: sqlite3.Connection) -> int:
    """Return the highest applied migration version, or 0 if uninitialized."""
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
    ).fetchone()
    if row is None:
        return 0
    version_row = conn.execute("SELECT MAX(version) AS version FROM schema_migrations").fetchone()
    if version_row is None or version_row["version"] is None:
        return 0
    return int(version_row["version"])


def require_current_schema(conn: sqlite3.Connection) -> None:
    """Check compatibility and required columns without modifying the database."""
    version = get_schema_version(conn)
    if version == 1:
        raise UnsupportedSchemaVersionError(
            "Migration required. Stop Streamlit and workers, then run "
            ".venv/Scripts/python.exe -m career_os.db.migrate --offline from the project root."
        )
    if version != LATEST_SCHEMA_VERSION:
        raise UnsupportedSchemaVersionError(
            f"Database schema version {version} is unsupported. "
            f"Use a compatible Career OS release (expected {LATEST_SCHEMA_VERSION})."
        )
    _validate_base(conn, version)
    definitions = {row[0] for row in conn.execute(
        "SELECT sql FROM sqlite_master WHERE tbl_name LIKE 'automation_%'"
    )}
    if not definitions.issuperset(automation_schema.STATEMENTS):
        raise sqlite3.DatabaseError("Incomplete automation schema.")


def _validate_base(conn: sqlite3.Connection, version: int) -> None:
    if [r[0] for r in conn.execute(
        "SELECT version FROM schema_migrations ORDER BY version"
    )] != list(range(1, version + 1)):
        raise sqlite3.DatabaseError("Invalid migration history.")
    conn.execute("SELECT key, value, updated_at FROM app_settings LIMIT 0")
    conn.execute("SELECT id, title, description, status, target_date, created_at, "
                 "updated_at FROM goals LIMIT 0")
    conn.execute("SELECT id, goal_id, title, description, status, priority, due_date, "
                 "completed_at, created_at, updated_at FROM tasks LIMIT 0")


def _check_foreign_keys(conn: sqlite3.Connection) -> None:
    if conn.execute("PRAGMA foreign_key_check").fetchone():
        raise sqlite3.IntegrityError("Invalid database relationships.")


def _install(conn: sqlite3.Connection, previous: int) -> int:
    """Called inside the fresh or verified offline transaction only."""
    if previous:
        _validate_base(conn, previous)
    else:
        _ensure_migrations_table(conn)
    for migration in MIGRATIONS[previous:]:
        for statement in migration.statements:
            conn.execute(statement)
        conn.execute(
            "INSERT INTO schema_migrations (version, description, applied_at) VALUES (?, ?, ?)",
            (migration.version, migration.description, utc_now_iso()),
        )
    require_current_schema(conn)
    _check_foreign_keys(conn)
    return LATEST_SCHEMA_VERSION


def apply_migrations(conn: sqlite3.Connection) -> int:
    """Initialize empty databases. Existing versions require offline authorization."""
    if get_schema_version(conn):
        require_current_schema(conn)
        return LATEST_SCHEMA_VERSION
    with transaction(conn, immediate=True):
        if get_schema_version(conn):
            require_current_schema(conn)
            return LATEST_SCHEMA_VERSION
        if conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' LIMIT 1"
        ).fetchone():
            raise sqlite3.DatabaseError("Unrecognized database. Check CAREER_OS_ROOT.")
        return _install(conn, 0)


def initialize_database(db_path: Path | str) -> int:
    """Initialize a fresh workspace or validate a current database."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open_connection(path, enable_wal=False) as conn:
        version = apply_migrations(conn)
        conn.execute("PRAGMA journal_mode = WAL")
        return version
