"""Configuration and local storage path resolution for Career OS."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path

ENV_ROOT_VAR = "CAREER_OS_ROOT"


def _default_project_root() -> Path:
    """Resolve the repository root from this module location or CAREER_OS_ROOT."""
    override = os.environ.get(ENV_ROOT_VAR)
    if override:
        return Path(override).expanduser().resolve()
    # src/career_os/config.py -> parents[2] is the project root
    return Path(__file__).resolve().parents[2]


@dataclass(frozen=True, slots=True)
class AppConfig:
    """Immutable configuration holding local-first paths for Career OS."""

    project_root: Path
    local_dir: Path
    data_dir: Path
    logs_dir: Path
    backups_dir: Path
    db_path: Path

    def ensure_directories(self) -> None:
        """Create local runtime directories on demand (never called at import time)."""
        self.local_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self.backups_dir.mkdir(parents=True, exist_ok=True)


def load_config(project_root: Path | str | None = None) -> AppConfig:
    """Build an AppConfig for the given root, CAREER_OS_ROOT, or default repo root."""
    if project_root is not None:
        root = Path(project_root).expanduser().resolve()
    else:
        root = _default_project_root()

    local_dir = root / "local"
    data_dir = local_dir / "data"
    logs_dir = local_dir / "logs"
    backups_dir = local_dir / "backups"
    db_path = data_dir / "career_os.db"

    return AppConfig(
        project_root=root,
        local_dir=local_dir,
        data_dir=data_dir,
        logs_dir=logs_dir,
        backups_dir=backups_dir,
        db_path=db_path,
    )
