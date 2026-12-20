"""Safe SQLite connection and transaction management for Career OS."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
import sqlite3

DEFAULT_BUSY_TIMEOUT_MS = 5000


def connect(
    db_path: Path | str,
    *,
    busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
    read_only: bool = False,
    enable_wal: bool = True,
) -> sqlite3.Connection:
    """Open a single-threaded SQLite connection with foreign keys enforced.

    Never shares a global connection and never disables SQLite thread-safety checks.
    """
    if read_only:
        path = Path(db_path).resolve()
        uri = f"{path.as_uri()}?mode=ro"
        conn = sqlite3.connect(
            uri,
            uri=True,
            timeout=busy_timeout_ms / 1000.0,
            isolation_level=None,
        )
    else:
        conn = sqlite3.connect(
            str(db_path),
            timeout=busy_timeout_ms / 1000.0,
            isolation_level=None,
        )

    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)};")
        if enable_wal and not read_only and str(db_path) != ":memory:":
            conn.execute("PRAGMA journal_mode = WAL;")
    except BaseException:
        conn.close()
        raise

    return conn


@contextmanager
def open_connection(
    db_path: Path | str,
    *,
    busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
    read_only: bool = False,
    enable_wal: bool = True,
) -> Iterator[sqlite3.Connection]:
    """Context manager that opens and always closes a SQLite connection."""
    conn = connect(
        db_path,
        busy_timeout_ms=busy_timeout_ms,
        read_only=read_only,
        enable_wal=enable_wal,
    )
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Execute SQL statements inside an explicit atomic transaction."""
    conn.execute("BEGIN;")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK;")
        raise
    else:
        conn.execute("COMMIT;")
