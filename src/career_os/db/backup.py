"""SQLite backup helper using Python's built-in backup API."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import sqlite3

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

    target_dir = Path(backup_dir).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)

    if backup_name is None:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        backup_name = f"{source_path.stem}-{stamp}.db"

    target_path = (target_dir / backup_name).resolve()
    if target_path == source_path:
        raise ValueError("Backup destination cannot overwrite the source database.")
    if target_path.exists():
        raise FileExistsError(f"Backup destination already exists: {target_path}")

    with open_connection(source_path, read_only=True, enable_wal=False) as src_conn:
        dest_conn = sqlite3.connect(str(target_path))
        try:
            src_conn.backup(dest_conn)
        finally:
            dest_conn.close()

    return target_path
