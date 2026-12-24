"""SQLite backup helper using Python's built-in backup API."""

from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from career_os.db.connection import open_connection


def backup_database(
    source_db_path: Path | str,
    backup_dir: Path | str,
    *,
    backup_name: str | None = None,
) -> Path:
    """Create a consistent SQLite backup under the specified local backup directory."""
    source_path = Path(source_db_path).resolve()
    if not source_path.is_file():
        raise FileNotFoundError(f"Source database does not exist: {source_path}")
    with open_connection(source_path, read_only=True) as source:
        return snapshot_connection(source, source_path, backup_dir, backup_name)


def snapshot_connection(source: sqlite3.Connection, source_path: Path,
                        backup_dir: Path | str, backup_name: str | None) -> Path:
    """Reuse an already locked source without opening a competing connection."""
    if source.in_transaction:
        raise ValueError("Finish the source transaction before backup.")

    target_dir = Path(backup_dir).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)

    if backup_name is None:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        backup_name = f"{source_path.stem}-{stamp}.db"

    if not backup_name or Path(backup_name).name != backup_name or ":" in backup_name:
        raise ValueError("Use a plain backup filename within the backup directory.")
    target_path = target_dir / backup_name
    if target_path == source_path:
        raise ValueError("Backup destination cannot overwrite the source database.")
    if target_path.exists():
        raise FileExistsError(f"Backup destination already exists: {target_path}")

    def check_busy(status: int, remaining: int, total: int) -> None:
        # SQLite's backup API otherwise retries a blocked source indefinitely.
        if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise sqlite3.OperationalError("Backup source locked. Close writers and retry.")

    with TemporaryDirectory(dir=target_dir) as staging:
        temporary = Path(staging) / "snapshot.db"
        with open_connection(temporary, enable_wal=False) as destination:
            source.backup(destination, progress=check_busy)
            if destination.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise sqlite3.DatabaseError("Backup integrity check failed.")
        # Publish only a closed, verified copy. Never replace an existing file.
        if os.name == "nt":
            temporary.rename(target_path)
        else:
            os.link(temporary, target_path)

    return target_path
