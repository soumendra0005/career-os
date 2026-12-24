"""Explicit, offline v1 to v2 upgrade. Never invoked by Streamlit."""

import argparse
from itertools import zip_longest
from pathlib import Path
import sqlite3
from uuid import uuid4

from career_os.config import load_config
from career_os.db.backup import snapshot_connection
from career_os.db.connection import open_connection, transaction
from career_os.db.migrations import (
    UnsupportedSchemaVersionError, _check_foreign_keys, _install, _validate_base,
    get_schema_version, require_current_schema,
)


def _verify_v1(conn: sqlite3.Connection) -> None:
    _validate_base(conn, 1)
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='trigger' AND tbl_name='schema_migrations' COLLATE NOCASE"
    ).fetchone():
        raise sqlite3.DatabaseError("Unexpected migration ledger trigger.")
    _check_foreign_keys(conn)
    if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise sqlite3.DatabaseError("Invalid source or backup.")


def _compare_legacy(source: sqlite3.Connection, saved: sqlite3.Connection) -> None:
    """Stream comparisons under the exclusive source lock, including original IDs."""
    for query in (
        "SELECT rowid, * FROM app_settings ORDER BY rowid",
        "SELECT * FROM goals ORDER BY id",
        "SELECT * FROM tasks ORDER BY id",
        "SELECT * FROM sqlite_sequence ORDER BY rowid",
        "SELECT * FROM schema_migrations WHERE version=1",
    ):
        if any(a != b for a, b in zip_longest(source.execute(query), saved.execute(query))):
            raise sqlite3.DatabaseError("Legacy data differs from the verified snapshot.")


def migrate_offline(path: Path, backups: Path) -> Path | None:
    """Return the verified snapshot path or None when already current."""
    with open_connection(path, existing=True, enable_wal=False, busy_timeout_ms=0) as conn:
        # Set before first access so WAL also takes an exclusive file lock.
        if conn.execute("PRAGMA locking_mode=EXCLUSIVE").fetchone()[0] != "exclusive":
            raise sqlite3.OperationalError("Exclusive access required.")
        conn.execute("BEGIN EXCLUSIVE")
        conn.commit()  # Exclusive locking mode retains locks between transactions.
        if get_schema_version(conn) != 1:
            require_current_schema(conn)
            return None
        _verify_v1(conn)
        version = conn.execute("PRAGMA data_version").fetchone()[0]
        snapshot = snapshot_connection(conn, path.resolve(), backups, f"pre-v2-{uuid4()}.db")
        with open_connection(snapshot, read_only=True) as saved, transaction(saved):
            _verify_v1(saved)
            with transaction(conn, immediate=True):
                if conn.execute("PRAGMA data_version").fetchone()[0] != version:
                    raise sqlite3.DatabaseError("Database changed during snapshot.")
                _compare_legacy(conn, saved)
                _install(conn, 1)
                _compare_legacy(conn, saved)
        return snapshot


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", required=True,
                        help="Confirm Streamlit and all workers are stopped")
    parser.parse_args()
    config = load_config()
    try:
        backup = migrate_offline(config.db_path, config.backups_dir)
    except (OSError, sqlite3.Error, UnsupportedSchemaVersionError, ValueError):
        parser.exit(1, "Upgrade refused or failed. Check workspace, locks, schema and backups.\n")
    print(f"Schema v2 verified. Backup: {backup.name}" if backup else "Already at schema v2.")


if __name__ == "__main__":
    main()
