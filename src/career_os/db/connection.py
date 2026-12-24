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
    existing: bool = False,
) -> sqlite3.Connection:
    """Open a single-threaded SQLite connection with foreign keys enforced.

    Never shares a global connection and never disables SQLite thread-safety checks.
    """
    if read_only or existing:
        path = Path(db_path).resolve()
        uri = f"{path.as_uri()}?mode={'ro' if read_only else 'rw'}"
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
    existing: bool = False,
) -> Iterator[sqlite3.Connection]:
    """Context manager that opens and always closes a SQLite connection."""
    conn = connect(
        db_path,
        busy_timeout_ms=busy_timeout_ms,
        read_only=read_only,
        enable_wal=enable_wal,
        existing=existing,
    )
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def transaction(conn: sqlite3.Connection, *, immediate: bool = False) -> Iterator[sqlite3.Connection]:
    """Execute SQL statements inside an explicit atomic transaction."""
    conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
    try:
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
