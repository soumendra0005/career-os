"""Read-only runtime health and database status helpers."""

from __future__ import annotations

import platform
import sqlite3
import sys
from typing import Any

from career_os import __version__
from career_os.config import AppConfig
from career_os.db.connection import open_connection
from career_os.db.migrations import (
    LATEST_SCHEMA_VERSION, UnsupportedSchemaVersionError, get_schema_version,
    require_current_schema,
)


def database_error_message(exc: Exception) -> str:
    """Give recovery steps without exposing raw filesystem errors."""
    if isinstance(exc, UnsupportedSchemaVersionError):
        return str(exc)
    if "locked" in str(exc).lower() or "busy" in str(exc).lower():
        return "Database locked. Close other writers and retry."
    if isinstance(exc, OSError) or "unable to open" in str(exc).lower():
        return "Database unavailable. Check CAREER_OS_ROOT and folder permissions."
    return ("Database access failed. Check the path and permissions in System Health. "
            "If damaged, verify a backup in a separate folder.")


def _get_streamlit_version() -> str:
    """Return the installed Streamlit version without failing if unavailable."""
    try:
        import streamlit as st

        return str(getattr(st, "__version__", "unknown"))
    except ImportError:
        return "not installed"


def _inspect_database(config: AppConfig) -> dict[str, Any]:
    """Inspect the local SQLite database strictly read-only."""
    db_path = config.db_path
    info: dict[str, Any] = {
        "exists": False,
        "connected": False,
        "initialized": False,
        "schema_version": 0,
        "expected_schema_version": LATEST_SCHEMA_VERSION,
        "file_size_bytes": None,
        "error": None,
    }
    try:
        if not db_path.is_file():
            if db_path.exists():
                info["error"] = "Expected a database file. Check the path in System Health."
            return info
        info["exists"] = True
        info["file_size_bytes"] = db_path.stat().st_size
        with open_connection(db_path, read_only=True, enable_wal=False) as conn:
            conn.execute("SELECT 1").fetchone()
            version = get_schema_version(conn)
            info["connected"] = True
            info["schema_version"] = version
            require_current_schema(conn)
            info["initialized"] = True
    except (sqlite3.Error, OSError, UnsupportedSchemaVersionError, ValueError) as exc:
        info["error"] = database_error_message(exc)

    return info


def get_health_status(config: AppConfig) -> dict[str, Any]:
    """Collect factual, read-only runtime health and storage path status."""
    db_info = _inspect_database(config)
    return {
        "app_name": "Career OS",
        "app_version": __version__,
        "python_version": sys.version.split()[0],
        "platform": platform.platform(),
        "streamlit_version": _get_streamlit_version(),
        "paths": {
            "project_root": str(config.project_root),
            "local_dir": str(config.local_dir),
            "local_dir_exists": config.local_dir.exists(),
            "data_dir": str(config.data_dir),
            "data_dir_exists": config.data_dir.exists(),
            "logs_dir": str(config.logs_dir),
            "logs_dir_exists": config.logs_dir.exists(),
            "backups_dir": str(config.backups_dir),
            "backups_dir_exists": config.backups_dir.exists(),
            "db_path": str(config.db_path),
            "db_exists": db_info["exists"],
        },
        "database": db_info,
        "database_initialized": db_info["initialized"],
    }
