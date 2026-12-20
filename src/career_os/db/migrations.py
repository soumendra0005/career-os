"""Versioned SQLite schema migrations for Career OS."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import sqlite3

from career_os.db.connection import open_connection, transaction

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
    if version != LATEST_SCHEMA_VERSION:
        raise UnsupportedSchemaVersionError(
            f"Database schema version {version} is unsupported. "
            f"Use a compatible Career OS release (expected {LATEST_SCHEMA_VERSION})."
        )
    conn.execute("SELECT key, value, updated_at FROM app_settings LIMIT 0")
    conn.execute("SELECT id, title, description, status, target_date, created_at, "
                 "updated_at FROM goals LIMIT 0")
    conn.execute("SELECT id, goal_id, title, description, status, priority, due_date, "
                 "completed_at, created_at, updated_at FROM tasks LIMIT 0")


def apply_migrations(conn: sqlite3.Connection) -> int:
    """Apply all pending migrations atomically and return the current schema version."""
    current_version = get_schema_version(conn)
    if current_version == 0 and conn.execute(
        "SELECT 1 FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' "
        "AND name != 'schema_migrations' LIMIT 1"
    ).fetchone():
        raise sqlite3.DatabaseError("Unrecognized database. Check CAREER_OS_ROOT.")
    _ensure_migrations_table(conn)

    if current_version > LATEST_SCHEMA_VERSION:
        raise UnsupportedSchemaVersionError(
            f"Database schema version {current_version} is newer than supported "
            f"version {LATEST_SCHEMA_VERSION}. Use a compatible Career OS release."
        )

    applied_versions = {
        int(row["version"])
        for row in conn.execute("SELECT version FROM schema_migrations").fetchall()
    }

    for migration in MIGRATIONS:
        if migration.version in applied_versions:
            continue
        with transaction(conn):
            for statement in migration.statements:
                conn.execute(statement)
            conn.execute(
                "INSERT INTO schema_migrations (version, description, applied_at) VALUES (?, ?, ?)",
                (migration.version, migration.description, utc_now_iso()),
            )
        current_version = migration.version

    require_current_schema(conn)
    return current_version


def initialize_database(db_path: Path | str) -> int:
    """Create parent directory if needed and apply pending migrations safely."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Avoid changing the journal mode of an unrelated or incompatible database.
    with open_connection(path, enable_wal=False) as conn:
        version = apply_migrations(conn)
        conn.execute("PRAGMA journal_mode = WAL")
        return version
