"""Read-only runtime health and environment status helpers."""

from __future__ import annotations

import platform
import sys
from typing import Any

from career_os import __version__
from career_os.config import AppConfig


def _get_streamlit_version() -> str:
    """Return the installed Streamlit version without failing if unavailable."""
    try:
        import streamlit as st

        return str(getattr(st, "__version__", "unknown"))
    except ImportError:
        return "not installed"


def get_health_status(config: AppConfig) -> dict[str, Any]:
    """Collect factual, read-only runtime health and storage path status."""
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
            "db_path": str(config.db_path),
            "db_exists": config.db_path.exists(),
        },
        "database_initialized": config.db_path.exists(),
    }
