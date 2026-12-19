"""SQLite persistence layer for Career OS."""

from career_os.db.backup import backup_database
from career_os.db.connection import (
    DEFAULT_BUSY_TIMEOUT_MS,
    connect,
    open_connection,
    transaction,
)
from career_os.db.migrations import (
    GOAL_STATUSES,
    LATEST_SCHEMA_VERSION,
    TASK_PRIORITIES,
    TASK_STATUSES,
    Migration,
    UnsupportedSchemaVersionError,
    get_schema_version,
    initialize_database,
)

__all__ = [
    "DEFAULT_BUSY_TIMEOUT_MS",
    "GOAL_STATUSES",
    "LATEST_SCHEMA_VERSION",
    "TASK_PRIORITIES",
    "TASK_STATUSES",
    "Migration",
    "UnsupportedSchemaVersionError",
    "backup_database",
    "connect",
    "get_schema_version",
    "initialize_database",
    "open_connection",
    "transaction",
]
