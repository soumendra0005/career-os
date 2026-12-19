"""Smoke tests for career_os.config."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from career_os.config import ENV_ROOT_VAR, AppConfig, load_config


def test_config_defaults_point_under_local(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ENV_ROOT_VAR, raising=False)
    config = load_config()
    assert isinstance(config, AppConfig)
    assert config.local_dir == config.project_root / "local"
    assert config.data_dir == config.local_dir / "data"
    assert config.logs_dir == config.local_dir / "logs"
    assert config.db_path == config.data_dir / "career_os.db"


def test_config_is_immutable() -> None:
    config = load_config()
    with pytest.raises(FrozenInstanceError):
        config.project_root = Path(".")  # type: ignore[misc]


def test_config_explicit_root_override(tmp_path: Path) -> None:
    config = load_config(project_root=tmp_path)
    assert config.project_root == tmp_path.resolve()
    assert config.local_dir == tmp_path.resolve() / "local"
    assert not config.data_dir.exists()
    assert not config.logs_dir.exists()

    config.ensure_directories()
    assert config.local_dir.is_dir()
    assert config.data_dir.is_dir()
    assert config.logs_dir.is_dir()


def test_config_env_var_override(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv(ENV_ROOT_VAR, str(tmp_path))
    config = load_config()
    assert config.project_root == tmp_path.resolve()
    assert config.db_path == tmp_path.resolve() / "local" / "data" / "career_os.db"
